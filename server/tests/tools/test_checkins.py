"""get_checkins (brief §9): check-ins of the last days (<= 30), local times.

ASSUMPTION (output keys): ``checkins`` = list of {date, time, stress, energy, mood, note}.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Checkin
from app.tools.registry import ToolError
from tests.tools.conftest import BERLIN, NOW, TODAY, ToolCaller, berlin


def test_checkins_within_window_match_db(seeded: Session, call: ToolCaller) -> None:
    out = call("get_checkins", {"days": 30})["checkins"]
    first_day = TODAY - timedelta(days=29)
    expected = [
        c
        for c in seeded.scalars(select(Checkin).order_by(Checkin.at))
        if first_day <= c.at.astimezone(BERLIN).date() <= TODAY
    ]
    assert len(expected) > 10  # seed: ~70 % of days have a check-in
    assert len(out) == len(expected)
    assert [(c["stress"], c["energy"]) for c in out] == [(c.stress, c.energy) for c in expected]


def test_local_time_and_date(seeded: Session, call: ToolCaller) -> None:
    """Seed check-ins are at 20:00 Berlin (stored 19:00 UTC in winter)."""
    out = call("get_checkins", {"days": 30})["checkins"]
    assert {c["time"] for c in out} == {"20:00"}


def test_boundary_checkin_just_inside_and_outside(session: Session, call: ToolCaller) -> None:
    """days=2 covers the local days 12-02 and 12-03. 23:59 on 12-01 is outside, 00:01 on
    12-02 inside (local midnight, not UTC midnight)."""
    session.add(Checkin(at=berlin(TODAY - timedelta(days=2), 23, 59), stress=1, energy=1))
    session.add(Checkin(at=berlin(TODAY - timedelta(days=1), 0, 1), stress=2, energy=2))
    session.flush()
    out = call("get_checkins", {"days": 2}, now=NOW)["checkins"]
    assert [(c["stress"], c["energy"]) for c in out] == [(2, 2)]


@pytest.mark.parametrize("days", [31, 0])
def test_days_limit(seeded: Session, call: ToolCaller, days: int) -> None:
    with pytest.raises(ToolError):
        call("get_checkins", {"days": days})


def test_empty_db(call: ToolCaller) -> None:
    assert call("get_checkins", {"days": 7})["checkins"] == []
