"""Health-check flow for the PWA (brief §12.1): performed -> waiting for watch data -> result.

``performed`` stores ``performed_at`` in ``result_json`` (status stays ``open``). Resolution is
lazy: the first ``hrv`` sample starting at or after ``performed_at`` completes the check, its
value is the result and ``delta_ms`` is the difference to the morning HRV of that local day.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analytics.timeutil import day_bounds, local_day
from app.api.common import iso_z
from app.db.models import DailySummary, HealthCheck, Sample
from app.tools._common import today_of, tz

LIST_LIMIT = 50


def _performed_at(check: HealthCheck) -> datetime | None:
    data = check.result_json
    if not isinstance(data, dict):
        return None
    raw = data.get("performed_at")
    if not isinstance(raw, str):
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def mark_performed(session: Session, check: HealthCheck, now: datetime) -> None:
    """Set ``performed_at`` (idempotent: an existing value is kept). Flushes."""
    if _performed_at(check) is None:
        check.result_json = {"performed_at": iso_z(now)}
        session.flush()


def expire_checks(session: Session, day_start: datetime) -> None:
    """Set open, never performed checks that were due before ``day_start`` to ``expired``. Commits."""
    open_checks = session.scalars(select(HealthCheck).where(HealthCheck.status == "open")).all()
    changed = False
    for check in open_checks:
        due = check.due_at if check.due_at.tzinfo else check.due_at.replace(tzinfo=UTC)
        if due < day_start and _performed_at(check) is None:
            check.status = "expired"
            changed = True
    if changed:
        session.commit()


def resolve_checks(session: Session) -> None:
    """Complete every open, performed check for which a later HRV sample exists. Commits."""
    open_checks = session.scalars(select(HealthCheck).where(HealthCheck.status == "open")).all()
    changed = False
    zone = tz()
    for check in open_checks:
        performed = _performed_at(check)
        if performed is None:
            continue
        sample = session.scalars(
            select(Sample)
            .where(Sample.metric == "hrv", Sample.start >= performed)
            .order_by(Sample.start)
            .limit(1)
        ).first()
        if sample is None:
            continue
        morning = session.get(DailySummary, local_day(performed, zone))
        base = morning.hrv_ms if morning is not None else None
        check.status = "done"
        check.result_json = {
            "hrv_ms": round(sample.value, 1),
            "delta_ms": round(sample.value - base, 1) if base is not None else None,
            "performed_at": iso_z(performed),
        }
        changed = True
    if changed:
        session.commit()


def check_out(check: HealthCheck) -> dict[str, Any]:
    data = check.result_json if isinstance(check.result_json, dict) else {}
    performed = _performed_at(check)
    result = (
        {"hrv_ms": data.get("hrv_ms"), "delta_ms": data.get("delta_ms")}
        if check.status == "done"
        else None
    )
    return {
        "id": check.id,
        "kind": check.kind,
        "due_at": iso_z(check.due_at),
        "reason": check.reason,
        "status": check.status,
        "performed_at": iso_z(performed) if performed else None,
        "result": result,
    }


def list_checks(session: Session, now: datetime | None = None) -> list[dict[str, Any]]:
    day_start, _ = day_bounds(today_of(now or datetime.now(UTC)), tz())
    expire_checks(session, day_start)
    resolve_checks(session)
    rows = session.scalars(
        select(HealthCheck).order_by(HealthCheck.requested_at.desc(), HealthCheck.id.desc())
    ).all()[:LIST_LIMIT]
    return [check_out(c) for c in rows]


def overview_checks(
    session: Session, day_start: datetime, day_end: datetime
) -> list[dict[str, Any]]:
    """Open checks plus checks completed today (performed within ``[day_start, day_end)``).

    Stale open checks (due before today, never performed) are expired first and not shown.
    """
    expire_checks(session, day_start)
    resolve_checks(session)
    out: list[dict[str, Any]] = []
    rows = session.scalars(
        select(HealthCheck)
        .where(HealthCheck.status.in_(("open", "done")))
        .order_by(HealthCheck.due_at, HealthCheck.id)
    ).all()
    for check in rows:
        if check.status == "done":
            performed = _performed_at(check)
            if performed is None or not day_start <= performed < day_end:
                continue
        out.append(check_out(check))
    return out
