"""get_days (brief §9) and the share_daily_data lock (D3), plan "Festlegungen"."""

from __future__ import annotations

import re
from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import DailySummary
from app.tools.registry import ToolError
from app.tools.settings import set_setting
from tests.tools.conftest import TODAY, ToolCaller, assert_rounded

LOCK_MESSAGE = "Tageswerte sind vom Nutzer gesperrt (share_daily_data=false)."


def test_default_returns_recent_days(seeded: Session, call: ToolCaller) -> None:
    out = call("get_days", {"days": 7})
    dates = [d["date"] for d in out["days"]]
    assert dates == sorted(dates)
    assert dates[-1] == TODAY.isoformat()
    assert len(dates) == 7


def test_thirty_days_is_the_maximum(seeded: Session, call: ToolCaller) -> None:
    out = call("get_days", {"days": 30})
    assert len(out["days"]) == 30
    assert out["days"][0]["date"] == (TODAY - timedelta(days=29)).isoformat()


@pytest.mark.parametrize("days", [31, 90, 0, -1])
def test_out_of_range_days_rejected(seeded: Session, call: ToolCaller, days: int) -> None:
    with pytest.raises(ToolError):
        call("get_days", {"days": days})


def test_values_match_daily_summary_and_are_rounded(seeded: Session, call: ToolCaller) -> None:
    out = call("get_days", {"days": 30})
    rows = {r.date.isoformat(): r for r in seeded.scalars(select(DailySummary))}
    for entry in out["days"]:
        row = rows[entry["date"]]
        assert abs(entry["hrv_ms"] - row.hrv_ms) <= 0.051
        assert abs(entry["sleep_h"] - row.sleep_h) <= 0.0051
        assert entry["steps"] == row.steps
        assert entry["readiness"] == row.readiness
    # hrv/rhr 0-1 decimals, hours 1-2 decimals (plan "Ausgaben")
    for entry in out["days"]:
        assert round(entry["hrv_ms"], 1) == entry["hrv_ms"]
        assert round(entry["rhr"], 1) == entry["rhr"]
    assert_rounded(out, 2)


def test_today_values_from_seed(seeded: Session, call: ToolCaller) -> None:
    """Seed (brief §14): today HRV 41 ms, sleep 6.2 h, 6.5 calendar hours."""
    today = call("get_days", {"days": 1})["days"][0]
    assert today["hrv_ms"] == 41
    assert abs(today["sleep_h"] - 6.2) <= 0.051
    assert abs(today["cal_h"] - 6.5) <= 0.001


def test_output_is_aggregated_no_raw_samples(seeded: Session, call: ToolCaller) -> None:
    out = call("get_days", {"days": 30})
    assert len(str(out)) < 15000  # a raw sample dump of 30 days would be far larger
    for entry in out["days"]:
        assert not any(isinstance(v, list) for v in entry.values())


def test_missing_days_do_not_break_output(session: Session, call: ToolCaller) -> None:
    """Empty DB: no rows, no error (brief §8: missing values stay missing)."""
    assert call("get_days", {"days": 30})["days"] == []


def test_locked_when_share_daily_data_false(seeded: Session, call: ToolCaller) -> None:
    set_setting(seeded, "share_daily_data", False)
    with pytest.raises(ToolError) as exc:
        call("get_days", {"days": 7})
    assert str(exc.value) == LOCK_MESSAGE
    assert not re.search(r"\d", str(exc.value).replace("share_daily_data=false", ""))


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("get_days", {"days": 7}),
        ("get_trend", {"metric": "hrv", "days": 7}),
        ("get_checkins", {"days": 7}),
    ],
)
def test_lock_covers_daily_tools(
    seeded: Session, call: ToolCaller, name: str, args: dict[str, object]
) -> None:
    set_setting(seeded, "share_daily_data", False)
    with pytest.raises(ToolError) as exc:
        call(name, args)
    assert str(exc.value) == LOCK_MESSAGE


@pytest.mark.parametrize("name", ["get_overview", "get_patterns", "get_calendar", "get_plan"])
def test_aggregate_tools_stay_available_when_locked(
    seeded: Session, call: ToolCaller, name: str
) -> None:
    set_setting(seeded, "share_daily_data", False)
    assert isinstance(call(name), dict)


def test_lock_can_be_lifted(seeded: Session, call: ToolCaller) -> None:
    set_setting(seeded, "share_daily_data", False)
    set_setting(seeded, "share_daily_data", True)
    assert call("get_days", {"days": 3})["days"]


@pytest.mark.parametrize("stored", [0, "true", None, "yes", [1]])
def test_non_boolean_stored_value_locks(seeded: Session, call: ToolCaller, stored: object) -> None:
    """Fail closed: only a stored True (or no row) shares the data."""
    set_setting(seeded, "share_daily_data", stored)
    with pytest.raises(ToolError) as exc:
        call("get_days", {"days": 3})
    assert str(exc.value) == LOCK_MESSAGE
