"""Check-ins: ``create_checkin`` service and ``POST /ingest/checkin`` (plan M2 C5, C6; brief §7).

Contract from docs/loop/m2-plan.md: Bearer ``INGEST_TOKEN`` (same auth as /ingest/hae),
Pydantic validation stress/energy 1-5, mood optional 1-5, note ≤ 500 characters,
``at`` optional (default now), 201 on success; afterwards ``daily_summary`` of the
local day is recomputed. All values are synthetic.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models import Checkin, DailySummary
from app.ingest.checkin import create_checkin
from tests.ingest.helpers import TEST_TOKEN, utc

URL = "/ingest/checkin"
AUTH = {"Authorization": f"Bearer {TEST_TOKEN}"}
BERLIN = ZoneInfo("Europe/Berlin")
NOW = utc(2025, 1, 16, 12)


@pytest.fixture
def token(monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv("INGEST_TOKEN", TEST_TOKEN)
    get_settings.cache_clear()
    return TEST_TOKEN


def _checkins(session: Session) -> list[Checkin]:
    session.expire_all()
    return list(session.scalars(select(Checkin).order_by(Checkin.at)))


def _count(session: Session) -> int:
    session.expire_all()
    return int(session.execute(select(func.count()).select_from(Checkin)).scalar_one())


def _summary(session: Session, day: date) -> DailySummary:
    session.expire_all()
    row = session.get(DailySummary, day)
    assert row is not None, f"daily_summary for {day} missing"
    return row


# --- service ---------------------------------------------------------------------------


def test_create_checkin_stores_row(session: Session) -> None:
    create_checkin(
        session, stress=2, energy=4, mood=3, note="synthetic note", at=utc(2025, 1, 14, 7), now=NOW
    )

    [c] = _checkins(session)
    assert (c.stress, c.energy, c.mood, c.note) == (2, 4, 3, "synthetic note")
    assert c.at == utc(2025, 1, 14, 7)


def test_create_checkin_defaults_at_to_now(session: Session) -> None:
    create_checkin(session, stress=3, energy=3, now=NOW)

    [c] = _checkins(session)
    assert c.at == NOW
    assert c.mood is None
    assert c.note is None


def test_create_checkin_converts_offset_to_utc(session: Session) -> None:
    at = datetime(2025, 1, 14, 8, 0, tzinfo=BERLIN)  # 07:00 UTC

    create_checkin(session, stress=3, energy=3, at=at, now=NOW)

    assert _checkins(session)[0].at == utc(2025, 1, 14, 7)


def test_create_checkin_recomputes_daily_summary(session: Session) -> None:
    create_checkin(session, stress=2, energy=4, at=utc(2025, 1, 14, 7), now=NOW)
    create_checkin(session, stress=5, energy=1, at=utc(2025, 1, 14, 18), now=NOW)

    s = _summary(session, date(2025, 1, 14))
    assert s.stress == pytest.approx(3.5)
    assert s.energy == pytest.approx(2.5)


def test_create_checkin_late_evening_counts_for_local_day(session: Session) -> None:
    # 2025-01-14 23:30 UTC = 2025-01-15 00:30 Europe/Berlin
    create_checkin(session, stress=4, energy=2, at=utc(2025, 1, 14, 23, 30), now=NOW)

    assert _summary(session, date(2025, 1, 15)).stress == pytest.approx(4.0)
    row14 = session.get(DailySummary, date(2025, 1, 14))
    assert row14 is None or row14.stress is None


# --- endpoint: auth --------------------------------------------------------------------


def test_endpoint_503_without_configured_token(client: TestClient, session: Session) -> None:
    r = client.post(URL, json={"stress": 3, "energy": 3}, headers=AUTH)

    assert r.status_code == 503
    assert _count(session) == 0


@pytest.mark.parametrize(
    "headers",
    [{}, {"Authorization": "Bearer wrong"}, {"Authorization": f"Bearer {TEST_TOKEN}x"}],
)
def test_endpoint_401_on_wrong_token(
    client: TestClient, session: Session, token: str, headers: dict[str, str]
) -> None:
    r = client.post(URL, json={"stress": 3, "energy": 3}, headers=headers)

    assert r.status_code == 401
    assert _count(session) == 0


# --- endpoint: success -------------------------------------------------------------------


def test_endpoint_201_minimal_defaults_at_now(
    client: TestClient, session: Session, token: str
) -> None:
    before = datetime.now(UTC)
    r = client.post(URL, json={"stress": 3, "energy": 4}, headers=AUTH)
    after = datetime.now(UTC)

    assert r.status_code == 201
    [c] = _checkins(session)
    assert (c.stress, c.energy, c.mood, c.note) == (3, 4, None, None)
    assert before - timedelta(seconds=1) <= c.at <= after + timedelta(seconds=1)


def test_endpoint_201_full_with_offset(client: TestClient, session: Session, token: str) -> None:
    at = (datetime.now(UTC) - timedelta(hours=2)).replace(microsecond=0)
    payload = {
        "stress": 2,
        "energy": 5,
        "mood": 4,
        "note": "synthetic",
        "at": at.astimezone(BERLIN).isoformat(),
    }

    r = client.post(URL, json=payload, headers=AUTH)

    assert r.status_code == 201
    [c] = _checkins(session)
    assert (c.stress, c.energy, c.mood, c.note) == (2, 5, 4, "synthetic")
    assert c.at == at


def test_endpoint_recomputes_daily_summary(
    client: TestClient, session: Session, token: str
) -> None:
    at = (datetime.now(UTC) - timedelta(hours=1)).replace(microsecond=0)

    r = client.post(URL, json={"stress": 4, "energy": 2, "at": at.isoformat()}, headers=AUTH)

    assert r.status_code == 201
    s = _summary(session, at.astimezone(BERLIN).date())
    assert s.stress == pytest.approx(4.0)
    assert s.energy == pytest.approx(2.0)


@pytest.mark.parametrize(
    "payload",
    [
        {"stress": 1, "energy": 1},
        {"stress": 5, "energy": 5, "mood": 5},
        {"stress": 3, "energy": 3, "mood": 1},
        {"stress": 3, "energy": 3, "note": "x" * 500},
        {"stress": 3, "energy": 3, "mood": None, "note": None},
    ],
)
def test_endpoint_accepts_boundary_values(
    client: TestClient, session: Session, token: str, payload: dict[str, Any]
) -> None:
    r = client.post(URL, json=payload, headers=AUTH)

    assert r.status_code == 201
    assert _count(session) == 1


# --- endpoint: validation ---------------------------------------------------------------


@pytest.mark.parametrize(
    "payload",
    [
        {"stress": 6, "energy": 3},
        {"stress": 0, "energy": 3},
        {"stress": 3, "energy": 6},
        {"stress": 3, "energy": 0},
        {"stress": 3, "energy": 3, "mood": 6},
        {"stress": 3, "energy": 3, "mood": 0},
        {"stress": 3, "energy": 3, "note": "x" * 501},
        {"stress": 3},
        {"energy": 3},
        {},
        {"stress": "high", "energy": 3},
        {"stress": 3, "energy": 3, "at": "not a date"},
    ],
)
def test_endpoint_422_on_invalid_input(
    client: TestClient, session: Session, token: str, payload: dict[str, Any]
) -> None:
    r = client.post(URL, json=payload, headers=AUTH)

    assert r.status_code == 422
    assert _count(session) == 0


# --- auth before body parsing / size limit ----------------------------------------------


@pytest.mark.parametrize("configured", [True, False])
def test_invalid_json_without_token_is_never_422(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, configured: bool
) -> None:
    if configured:
        monkeypatch.setenv("INGEST_TOKEN", TEST_TOKEN)
        get_settings.cache_clear()

    r = client.post(URL, content=b"{not json", headers={"Content-Type": "application/json"})

    assert r.status_code == (401 if configured else 503)


def test_oversized_body_without_token_is_401_not_413(client: TestClient, token: str) -> None:
    r = client.post(URL, content=b"x" * 5000, headers={"Content-Type": "application/json"})

    assert r.status_code == 401


def test_oversized_body_with_token_is_413(client: TestClient, session: Session, token: str) -> None:
    body = b'{"stress": 3, "energy": 3, "note": "' + b"a" * 5000 + b'"}'

    r = client.post(URL, content=body, headers={**AUTH, "Content-Type": "application/json"})

    assert r.status_code == 413
    assert _count(session) == 0


def test_invalid_json_with_token_is_422(client: TestClient, token: str) -> None:
    r = client.post(URL, content=b"{not json", headers={**AUTH, "Content-Type": "application/json"})

    assert r.status_code == 422


@pytest.mark.parametrize(
    "at",
    ["0001-01-01T00:00:00+05:00", "9999-12-31T23:59:59-05:00", "1970-01-01T00:00:00Z"],
)
def test_checkin_at_outside_plausible_window_is_422(
    client: TestClient, token: str, at: str
) -> None:
    response = client.post(
        "/ingest/checkin",
        json={"stress": 3, "energy": 3, "at": at},
        headers=AUTH,
    )
    assert response.status_code == 422
