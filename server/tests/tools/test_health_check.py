"""request_health_check (brief §9; plan "Festlegungen").

kind in {breathing_1min, outdoor_run_vo2, checkin}; due_at tz-aware, not more than 1 h in
the past (exactly 1 h is allowed); a ``health_checks`` row is created; no network call.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import HealthCheck
from app.tools.registry import ToolError
from tests.tools.conftest import NOW, ToolCaller


def args(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "kind": "breathing_1min",
        "due_at": "2026-12-04T07:30:00+01:00",
        "reason": "Frische HRV nach dem Lauf",
    }
    base.update(over)
    return base


def checks(session: Session) -> list[HealthCheck]:
    return list(session.scalars(select(HealthCheck).order_by(HealthCheck.id)))


@pytest.mark.parametrize("kind", ["breathing_1min", "outdoor_run_vo2", "checkin"])
def test_row_created_for_each_kind(session: Session, call: ToolCaller, kind: str) -> None:
    call("request_health_check", args(kind=kind))
    (row,) = checks(session)
    assert row.kind == kind
    assert row.status == "open"
    assert row.reason == "Frische HRV nach dem Lauf"
    assert row.result_json is None


def test_due_at_is_stored_as_utc_instant(session: Session, call: ToolCaller) -> None:
    call("request_health_check", args(due_at="2026-12-04T07:30:00+01:00"))
    (row,) = checks(session)
    assert row.due_at.utcoffset() == timedelta(0)
    assert (row.due_at.year, row.due_at.month, row.due_at.day) == (2026, 12, 4)
    assert (row.due_at.hour, row.due_at.minute) == (6, 30)


def test_due_at_with_dst_offset(session: Session, call: ToolCaller) -> None:
    """Offset +02:00: 08:00+02:00 is 06:00 UTC (due_at must be within 30 days of NOW)."""
    call("request_health_check", args(due_at="2026-12-04T08:00:00+02:00"))
    (row,) = checks(session)
    assert (row.due_at.day, row.due_at.hour) == (4, 6)


def test_requested_at_is_now(session: Session, call: ToolCaller) -> None:
    call("request_health_check", args())
    (row,) = checks(session)
    assert row.requested_at == NOW


@pytest.mark.parametrize("kind", ["breathing", "BREATHING_1MIN", "", "vo2", "sprint"])
def test_invalid_kind_rejected(session: Session, call: ToolCaller, kind: str) -> None:
    with pytest.raises(ToolError):
        call("request_health_check", args(kind=kind))
    assert checks(session) == []


@pytest.mark.parametrize("due", ["2026-12-04T07:30:00", "2026-12-04", "morgen früh", ""])
def test_due_at_must_be_tz_aware_iso(session: Session, call: ToolCaller, due: Any) -> None:
    with pytest.raises(ToolError):
        call("request_health_check", args(due_at=due))
    assert checks(session) == []


def test_past_tolerance_boundary(session: Session, call: ToolCaller) -> None:
    """Plan: 'nicht in der Vergangenheit > 1 h': exactly 1 h ago is accepted, 1 h + 1 min not."""
    ok = (NOW - timedelta(hours=1)).isoformat()
    call("request_health_check", args(due_at=ok))
    assert len(checks(session)) == 1
    too_old = (NOW - timedelta(hours=1, minutes=1)).isoformat()
    with pytest.raises(ToolError):
        call("request_health_check", args(due_at=too_old))
    assert len(checks(session)) == 1


def test_future_far_ahead_is_fine(session: Session, call: ToolCaller) -> None:
    call("request_health_check", args(due_at=(NOW + timedelta(days=3)).isoformat()))
    assert len(checks(session)) == 1


def test_reason_required(session: Session, call: ToolCaller) -> None:
    bad = args()
    del bad["reason"]
    with pytest.raises(ToolError):
        call("request_health_check", bad)


def test_adds_to_existing_seed_check(seeded: Session, call: ToolCaller) -> None:
    """Seed already has one open check; a new one is added, nothing replaced."""
    before = len(checks(seeded))
    assert before == 1
    call("request_health_check", args())
    assert len(checks(seeded)) == before + 1


def test_result_is_compact(session: Session, call: ToolCaller) -> None:
    out = call("request_health_check", args())
    assert len(str(out)) < 500


# ---------------------------------------------------------------- limits (fix round 1)


def test_due_at_more_than_30_days_ahead_rejected(session: Session, call: ToolCaller) -> None:
    ok = (NOW + timedelta(days=30)).isoformat()
    call("request_health_check", args(due_at=ok))
    too_far = (NOW + timedelta(days=30, minutes=1)).isoformat()
    with pytest.raises(ToolError):
        call("request_health_check", args(kind="checkin", due_at=too_far))
    assert len(checks(session)) == 1


def test_duplicate_open_check_rejected(session: Session, call: ToolCaller) -> None:
    call("request_health_check", args(due_at="2026-12-04T07:30:00+01:00"))
    with pytest.raises(ToolError):  # same instant, written with another offset
        call("request_health_check", args(due_at="2026-12-04T06:30:00+00:00"))
    assert len(checks(session)) == 1
    # other kind or other due_at is fine
    call("request_health_check", args(kind="checkin", due_at="2026-12-04T07:30:00+01:00"))
    call("request_health_check", args(due_at="2026-12-04T08:30:00+01:00"))
    assert len(checks(session)) == 3


def test_duplicate_allowed_once_previous_is_done(session: Session, call: ToolCaller) -> None:
    call("request_health_check", args())
    (row,) = checks(session)
    row.status = "done"
    session.flush()
    call("request_health_check", args())
    assert len(checks(session)) == 2


def test_at_most_20_open_checks(session: Session, call: ToolCaller) -> None:
    base = datetime(2026, 12, 4, 6, 0, tzinfo=UTC)
    for i in range(20):
        call("request_health_check", args(due_at=(base + timedelta(minutes=i)).isoformat()))
    with pytest.raises(ToolError):
        call("request_health_check", args(due_at=(base + timedelta(hours=5)).isoformat()))
    assert len(checks(session)) == 20
    checks(session)[0].status = "expired"  # closed checks do not count
    session.flush()
    call("request_health_check", args(due_at=(base + timedelta(hours=5)).isoformat()))
    assert len(checks(session)) == 21
