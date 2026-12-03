"""get_overview (brief §9, plan "Festlegungen"; D2) against the seed (today 2026-12-03).

Seed facts (brief §14 / plan M0): last four days HRV 47/45/43/41 ms, today's agenda has
7 events / 6.5 h, 60 days of history, goal comes from ``coach_memory['goal']``.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import CalendarEvent, Checkin, CoachMemory, DailySummary
from app.tools.settings import set_setting
from scripts.seed_testdata import seed
from tests.tools.conftest import NOW, TODAY, ToolCaller, assert_rounded, berlin, has_number


def test_readiness_is_an_int_in_range(seeded: Session, call: ToolCaller) -> None:
    out = call("get_overview")
    assert isinstance(out["readiness"], int)
    assert 5 <= out["readiness"] <= 99


def test_readiness_equals_daily_summary(seeded: Session, call: ToolCaller) -> None:
    """Analytics logic is called, not duplicated: same number as daily_summary (brief §8)."""
    row = seeded.get(DailySummary, TODAY)
    assert row is not None
    assert call("get_overview")["readiness"] == row.readiness


def test_streak_is_three(seeded: Session, call: ToolCaller) -> None:
    """HRV 41/43/45 are below baseline-3, 47 is not (brief §8, seed)."""
    assert call("get_overview")["hrv_streak_days"] == 3


def test_baselines_present_and_plausible(seeded: Session, call: ToolCaller) -> None:
    """Baseline = mean of the 30 days before today (brief §8); computed by hand here."""
    rows = {
        r.date: r
        for r in seeded.scalars(
            select(DailySummary).where(
                DailySummary.date >= TODAY - timedelta(days=30), DailySummary.date < TODAY
            )
        )
    }
    hrv = [r.hrv_ms for r in rows.values() if r.hrv_ms is not None]
    assert len(hrv) >= 10
    out = call("get_overview")
    base = out["baselines"]
    assert abs(base["hrv_ms"] - sum(hrv) / len(hrv)) <= 0.051
    assert base["rhr"] is not None
    assert base["sleep_h"] is not None


def test_sleep_debt_by_hand(seeded: Session, call: ToolCaller) -> None:
    """Σ max(0, 7.5 - sleep_h) over the last 7 days (brief §8)."""
    rows = seeded.scalars(
        select(DailySummary).where(
            DailySummary.date > TODAY - timedelta(days=7), DailySummary.date <= TODAY
        )
    ).all()
    expected = sum(max(0.0, 7.5 - r.sleep_h) for r in rows if r.sleep_h is not None)
    assert has_number(call("get_overview"), expected, tol=0.101)


def test_today_load_and_preview(seeded: Session, call: ToolCaller) -> None:
    """Today: 6.5 h / 7 events (seed). Preview: next 5 local days (brief §8 Vorschau-Last)."""
    out = call("get_overview")
    assert has_number(out, 6.5, tol=0.001)
    assert has_number(out, 7, tol=0.001)
    first = berlin(TODAY + timedelta(days=1), 0)
    last = berlin(TODAY + timedelta(days=6), 0)
    evs = seeded.scalars(
        select(CalendarEvent).where(
            CalendarEvent.start >= first,
            CalendarEvent.start < last,
            CalendarEvent.all_day.is_(False),
        )
    ).all()
    assert len(evs) > 0
    hours = sum((e.end - e.start).total_seconds() / 3600 for e in evs)
    # The seed's events do not overlap, so merged duration == sum of durations.
    assert has_number(out, hours, tol=0.011)
    assert has_number(out, len(evs), tol=0.001)


def test_checkin_today_and_goal(seeded: Session, call: ToolCaller) -> None:
    seeded.add(Checkin(at=berlin(TODAY, 19, 0), stress=4, energy=2, mood=None))
    seeded.add(CoachMemory(key="goal", value="Halbmarathon unter 2 Stunden"))
    seeded.flush()
    out = call("get_overview")
    assert "Halbmarathon unter 2 Stunden" in str(out)
    assert out["checkin_today"]["stress"] == 4
    assert out["checkin_today"]["energy"] == 2
    assert "19:00" in str(out["checkin_today"])


def test_no_checkin_no_goal_is_none(seeded: Session, call: ToolCaller) -> None:
    """The seed has no check-in for today (brief §14: evening check-in still missing)."""
    out = call("get_overview")
    assert out["checkin_today"] is None
    assert out["goal"] is None


def test_output_is_compact_and_rounded(seeded: Session, call: ToolCaller) -> None:
    out = call("get_overview")
    assert len(str(out)) < 3000
    assert_rounded(out, 2)


def test_empty_db(call: ToolCaller) -> None:
    out = call("get_overview")
    assert out["readiness"] is None
    assert out["hrv_streak_days"] == 0
    assert out["goal"] is None


def test_fewer_than_ten_data_days_has_no_baseline(session: Session, call: ToolCaller) -> None:
    """Brief §8: baseline needs >= 10 data days; with 6 seeded days (5 before today)
    baseline and readiness are None."""
    seed(session, days=6, seed=7, today=TODAY)
    session.commit()
    out = call("get_overview")
    assert out["baselines"]["hrv_ms"] is None
    assert out["baselines"]["rhr"] is None
    assert out["readiness"] is None


def test_today_is_the_local_day(seeded: Session, call: ToolCaller) -> None:
    """23:30 UTC on 12-03 is already 12-04 in Berlin (UTC+1): 'today' is the local day.
    ASSUMPTION: the output carries the local day as ``date`` (ISO)."""
    late_utc = datetime(2026, 12, 3, 23, 30, tzinfo=UTC)
    assert call("get_overview", now=late_utc)["date"] == "2026-12-04"
    assert call("get_overview", now=NOW)["date"] == "2026-12-03"


# ---------------------------------------------------------------- share_daily_data lock

RAW_KEYS = {"today", "baselines", "checkin_today"}
KEPT_KEYS = {"date", "readiness", "hrv_streak_days", "sleep_debt_h", "load", "goal", "locked"}


@pytest.mark.parametrize("stored", [False, 0, 1, "true", "false", None, [], {}, "yes"])
def test_locked_overview_omits_raw_values(
    seeded: Session, call: ToolCaller, stored: object
) -> None:
    """Fail closed: every stored value except exactly True locks (non-boolean included)."""
    seeded.add(Checkin(at=berlin(TODAY, 19, 0), stress=4, energy=2, mood=3))
    seeded.add(CoachMemory(key="goal", value="Halbmarathon"))
    set_setting(seeded, "share_daily_data", stored)
    out = call("get_overview")
    assert out["locked"] is True
    assert set(out) == KEPT_KEYS
    assert out["readiness"] is not None
    assert out["load"]["today_cal_h"] is not None  # calendar load stays
    assert out["goal"] == "Halbmarathon"


def test_unlocked_overview_has_raw_values_and_flag(seeded: Session, call: ToolCaller) -> None:
    out = call("get_overview")  # no settings row -> default True
    assert out["locked"] is False
    assert set(out) >= RAW_KEYS
    set_setting(seeded, "share_daily_data", True)
    assert call("get_overview")["locked"] is False


def test_get_patterns_has_no_per_day_values(seeded: Session, call: ToolCaller) -> None:
    """get_patterns stays available when locked: only aggregates, no date-keyed values."""
    set_setting(seeded, "share_daily_data", False)
    out = call("get_patterns")
    assert set(out) == {"load_effect", "hrv_streak_days", "sleep_debt_h"}
    assert "series" not in out
