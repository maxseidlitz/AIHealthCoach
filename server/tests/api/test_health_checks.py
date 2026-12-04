"""E3 (plan M5, brief §12.1 "Health-Check-Overlay"): the health-check flow.

Contract: ``POST /api/health-checks/{id}/performed`` -> 200 check object, sets ``performed_at``
(now) in ``result_json``, status stays ``open``. Lazy resolution on ``GET /api/overview`` and
``GET /api/health-checks``: the first ``hrv`` sample with ``start >= performed_at`` ->
``status=done``, ``result={hrv_ms, delta_ms}`` (delta to the morning value). HRV samples before
``performed_at`` never count. ``GET /api/health-checks`` -> all, newest first, max 50. Overview
shows open checks plus those done today.

The seed's morning HRV sample lies at 07:00 local and would be "in the future" when the suite
runs before 07:00; ``_drop_future_hrv`` removes such samples so the flow is time-of-day proof.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db.models import HealthCheck, Sample
from tests.api.conftest import utc_now

CHECK_KEYS = {"id", "kind", "due_at", "reason", "status", "performed_at", "result"}


def _iso(ts: str) -> datetime:
    assert ts.endswith("Z"), ts
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def _drop_future_hrv(session: Session) -> None:
    session.execute(delete(Sample).where(Sample.metric == "hrv", Sample.start > utc_now()))
    session.commit()


def _hrv(session: Session, start: datetime, value: float, key: str) -> None:
    session.add(
        Sample(
            metric="hrv",
            start=start,
            end=start,
            value=value,
            unit="ms",
            source="test",
            source_id=key,
        )
    )
    session.commit()


def _check(c: TestClient, check_id: int) -> dict[str, Any]:
    checks = [x for x in c.get("/api/health-checks").json() if x["id"] == check_id]
    assert len(checks) == 1
    found: dict[str, Any] = checks[0]
    return found


def _overview_check(c: TestClient, check_id: int) -> dict[str, Any] | None:
    found = [x for x in c.get("/api/overview").json()["health_checks"] if x["id"] == check_id]
    return found[0] if found else None


def test_list_shape_seeded(api: TestClient) -> None:
    checks = api.get("/api/health-checks").json()
    assert len(checks) == 1
    assert set(checks[0]) == CHECK_KEYS
    assert checks[0]["kind"] == "breathing_1min"
    assert checks[0]["status"] == "open"
    assert checks[0]["performed_at"] is None
    assert checks[0]["result"] is None
    assert isinstance(checks[0]["id"], int)
    assert _iso(checks[0]["due_at"]).tzinfo is not None


def test_list_empty_database(empty_api: TestClient) -> None:
    assert empty_api.get("/api/health-checks").json() == []


def test_full_flow_performed_then_hrv_after(api: TestClient, session: Session) -> None:
    _drop_future_hrv(session)
    check_id = api.get("/api/health-checks").json()[0]["id"]
    morning = api.get("/api/overview").json()["hrv_ms"]
    assert morning == pytest.approx(41.0, abs=0.05)

    # HRV sample BEFORE "performed" must not resolve the check.
    _hrv(session, utc_now() - timedelta(minutes=30), 55.0, "before")
    assert _check(api, check_id)["status"] == "open"

    before = utc_now()
    resp = api.post(f"/api/health-checks/{check_id}/performed")
    after = utc_now()
    assert resp.status_code == 200
    body = resp.json()
    assert set(body) == CHECK_KEYS
    assert body["id"] == check_id
    assert body["status"] == "open"  # waits for Watch data
    assert body["result"] is None
    performed_at = _iso(body["performed_at"])
    assert before - timedelta(seconds=2) <= performed_at <= after + timedelta(seconds=2)

    # Still open although an HRV sample (before performed_at) exists.
    assert _check(api, check_id)["status"] == "open"
    shown = _overview_check(api, check_id)
    assert shown is not None
    assert shown["status"] == "open"
    assert shown["performed_at"] == body["performed_at"]

    # The first HRV sample after performed_at is the result; later ones are ignored.
    _hrv(session, utc_now() + timedelta(minutes=5), 62.0, "after-1")
    _hrv(session, utc_now() + timedelta(minutes=30), 99.0, "after-2")
    overview = _overview_check(api, check_id)
    assert overview is not None
    assert overview["status"] == "done"
    assert overview["result"] == {
        "hrv_ms": pytest.approx(62.0, abs=0.05),
        "delta_ms": pytest.approx(62.0 - morning, abs=0.06),
    }
    assert overview["performed_at"] == body["performed_at"]

    listed = _check(api, check_id)
    assert listed["status"] == "done"
    assert listed["result"]["hrv_ms"] == pytest.approx(62.0, abs=0.05)

    # Persisted (lazy resolution writes result_json).
    session.expire_all()
    row = session.get(HealthCheck, check_id)
    assert row is not None
    assert row.status == "done"
    result: dict[str, Any] = row.result_json or {}
    assert result["hrv_ms"] == pytest.approx(62.0, abs=0.05)
    assert result["delta_ms"] == pytest.approx(62.0 - morning, abs=0.06)
    assert "performed_at" in result


def test_hrv_only_before_performed_stays_open(api: TestClient, session: Session) -> None:
    _drop_future_hrv(session)
    check_id = api.get("/api/health-checks").json()[0]["id"]
    _hrv(session, utc_now() - timedelta(minutes=1), 70.0, "just-before")
    assert api.post(f"/api/health-checks/{check_id}/performed").status_code == 200
    assert _check(api, check_id)["status"] == "open"
    assert _check(api, check_id)["result"] is None


def test_hrv_exactly_at_performed_at_counts(api: TestClient, session: Session) -> None:
    _drop_future_hrv(session)
    check_id = api.get("/api/health-checks").json()[0]["id"]
    assert api.post(f"/api/health-checks/{check_id}/performed").status_code == 200
    session.expire_all()
    row = session.get(HealthCheck, check_id)
    assert row is not None
    result: dict[str, Any] = row.result_json or {}
    performed = datetime.fromisoformat(str(result["performed_at"]).replace("Z", "+00:00"))
    if performed.tzinfo is None:
        performed = performed.replace(tzinfo=UTC)
    _hrv(session, performed, 58.0, "boundary")  # start == performed_at (>= is inclusive)
    assert _check(api, check_id)["status"] == "done"


def test_hrv_without_performed_never_resolves(api: TestClient, session: Session) -> None:
    _drop_future_hrv(session)
    check_id = api.get("/api/health-checks").json()[0]["id"]
    _hrv(session, utc_now() + timedelta(minutes=5), 60.0, "unprompted")
    assert _check(api, check_id)["status"] == "open"
    assert _check(api, check_id)["performed_at"] is None


def test_non_hrv_sample_does_not_resolve(api: TestClient, session: Session) -> None:
    _drop_future_hrv(session)
    check_id = api.get("/api/health-checks").json()[0]["id"]
    api.post(f"/api/health-checks/{check_id}/performed")
    start = utc_now() + timedelta(minutes=5)
    session.add(
        Sample(
            metric="resting_hr",
            start=start,
            end=start,
            value=50.0,
            unit="count/min",
            source="test",
            source_id="rhr",
        )
    )
    session.commit()
    assert _check(api, check_id)["status"] == "open"


def test_performed_unknown_id_404(api: TestClient) -> None:
    resp = api.post("/api/health-checks/99999/performed")
    assert resp.status_code == 404
    assert isinstance(resp.json()["detail"], str)


def test_performed_invalid_id_422(api: TestClient) -> None:
    assert api.post("/api/health-checks/abc/performed").status_code == 422


def test_list_newest_first_max_50(empty_api: TestClient, session: Session) -> None:
    base = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    for n in range(55):
        session.add(
            HealthCheck(
                kind="breathing_1min",
                requested_at=base + timedelta(hours=n),
                due_at=base + timedelta(hours=n),
                reason=f"r{n}",
                status="open",
            )
        )
    session.commit()
    checks = empty_api.get("/api/health-checks").json()
    assert len(checks) == 50
    assert checks[0]["reason"] == "r54"
    assert checks[-1]["reason"] == "r5"
    dues = [c["due_at"] for c in checks]
    assert dues == sorted(dues, reverse=True)


def test_overview_shows_open_and_checks_done_today_only(
    empty_api: TestClient, session: Session
) -> None:
    now = utc_now()
    yesterday = now - timedelta(days=2)

    def add(reason: str, status: str, performed: datetime | None, hrv: float | None) -> None:
        result: dict[str, Any] | None = None
        if performed is not None:
            result = {"performed_at": performed.isoformat().replace("+00:00", "Z")}
            if hrv is not None:
                result |= {"hrv_ms": hrv, "delta_ms": 1.0}
        session.add(
            HealthCheck(
                kind="breathing_1min",
                requested_at=yesterday,
                due_at=now,
                reason=reason,
                status=status,
                result_json=result,
            )
        )

    add("offen", "open", None, None)
    add("heute erledigt", "done", now - timedelta(minutes=5), 50.0)
    add("vorgestern erledigt", "done", yesterday, 50.0)
    add("abgelaufen", "expired", None, None)
    session.commit()
    reasons = {c["reason"] for c in empty_api.get("/api/overview").json()["health_checks"]}
    assert reasons == {"offen", "heute erledigt"}
    all_reasons = {c["reason"] for c in empty_api.get("/api/health-checks").json()}
    assert all_reasons == {"offen", "heute erledigt", "vorgestern erledigt", "abgelaufen"}


def test_expired_check_keeps_status_in_list(empty_api: TestClient, session: Session) -> None:
    session.add(
        HealthCheck(
            kind="checkin",
            requested_at=utc_now() - timedelta(days=3),
            due_at=utc_now() - timedelta(days=3),
            reason="alt",
            status="expired",
        )
    )
    session.commit()
    checks = empty_api.get("/api/health-checks").json()
    assert [c["status"] for c in checks] == ["expired"]
    assert checks[0]["result"] is None
    assert checks[0]["performed_at"] is None


def test_health_checks_not_blocked_by_share_daily_data_false(
    api: TestClient, session: Session
) -> None:
    from app.db.models import Setting

    session.add(Setting(key="share_daily_data", value=False))
    session.commit()
    assert len(api.get("/api/health-checks").json()) == 1
    assert len(api.get("/api/overview").json()["health_checks"]) == 1


def test_performed_does_not_leak_into_other_checks(api: TestClient, session: Session) -> None:
    session.add(
        HealthCheck(
            kind="checkin",
            requested_at=utc_now(),
            due_at=utc_now() + timedelta(hours=2),
            reason="zweiter",
            status="open",
        )
    )
    session.commit()
    checks = api.get("/api/health-checks").json()
    first = next(c for c in checks if c["reason"] != "zweiter")
    other = next(c for c in checks if c["reason"] == "zweiter")
    api.post(f"/api/health-checks/{first['id']}/performed")
    assert _check(api, other["id"])["performed_at"] is None
    rows = session.scalars(select(HealthCheck)).all()
    assert len(rows) == 2


# --- expiry of stale checks ----------------------------------------------------------------


def _local_midnight_utc() -> datetime:
    from zoneinfo import ZoneInfo

    local = datetime.now(ZoneInfo("Europe/Berlin")).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    return local.astimezone(UTC)


def _add_check(session: Session, due: datetime, performed: bool = False) -> int:
    check = HealthCheck(
        kind="breathing_1min",
        reason="synthetic",
        due_at=due,
        requested_at=due,
        status="open",
        result_json={"performed_at": due.strftime("%Y-%m-%dT%H:%M:%SZ")} if performed else None,
    )
    session.add(check)
    session.commit()
    return check.id


def test_stale_open_check_expires_on_overview_and_is_hidden(
    empty_api: TestClient, session: Session
) -> None:
    stale = _add_check(session, _local_midnight_utc() - timedelta(minutes=1))
    fresh = _add_check(session, _local_midnight_utc() + timedelta(minutes=1))
    assert _overview_check(empty_api, stale) is None
    assert _overview_check(empty_api, fresh) is not None
    session.expire_all()
    assert session.get(HealthCheck, stale).status == "expired"  # type: ignore[union-attr]
    assert session.get(HealthCheck, fresh).status == "open"  # type: ignore[union-attr]


def test_stale_open_check_expires_on_list(empty_api: TestClient, session: Session) -> None:
    stale = _add_check(session, utc_now() - timedelta(days=3))
    listed = {c["id"]: c for c in empty_api.get("/api/health-checks").json()}
    assert listed[stale]["status"] == "expired"
    assert listed[stale]["result"] is None


def test_performed_stale_check_does_not_expire(empty_api: TestClient, session: Session) -> None:
    performed = _add_check(session, utc_now() - timedelta(days=2), performed=True)
    assert _check(empty_api, performed)["status"] == "open"  # still waits for Watch data
