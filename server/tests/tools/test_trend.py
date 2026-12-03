"""get_trend (brief §9): series + mean/min/max + baseline; metric whitelist, days <= 90.

ASSUMPTION (output keys): ``series`` = list of {date, value}; ``mean``, ``min``, ``max``,
``baseline`` at top level.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import DailySummary
from app.tools.registry import ToolError
from tests.tools.conftest import TODAY, ToolCaller, assert_rounded

METRICS = ["hrv", "rhr", "sleep_h", "steps", "cal_h", "readiness", "stress", "energy"]


@pytest.mark.parametrize("metric", METRICS)
def test_every_whitelisted_metric_works(seeded: Session, call: ToolCaller, metric: str) -> None:
    out = call("get_trend", {"metric": metric, "days": 30})
    assert out["series"]
    assert len(out["series"]) <= 30
    values = [p["value"] for p in out["series"]]
    assert out["min"] == min(values)
    assert out["max"] == max(values)
    assert out["min"] <= out["mean"] <= out["max"]


@pytest.mark.parametrize("metric", ["weight", "hrv_ms", "", "HRV", "steps; drop table"])
def test_metric_outside_whitelist_rejected(seeded: Session, call: ToolCaller, metric: str) -> None:
    with pytest.raises(ToolError):
        call("get_trend", {"metric": metric, "days": 7})


@pytest.mark.parametrize("days", [91, 0, 1000])
def test_days_limit(seeded: Session, call: ToolCaller, days: int) -> None:
    with pytest.raises(ToolError):
        call("get_trend", {"metric": "hrv", "days": days})


def test_ninety_days_allowed(seeded: Session, call: ToolCaller) -> None:
    out = call("get_trend", {"metric": "hrv", "days": 90})
    assert len(out["series"]) == 60  # seed only has 60 days, no padding with fake values


def test_hrv_series_stats_by_hand(seeded: Session, call: ToolCaller) -> None:
    out = call("get_trend", {"metric": "hrv", "days": 30})
    rows = seeded.scalars(
        select(DailySummary).where(
            DailySummary.date > TODAY - timedelta(days=30), DailySummary.date <= TODAY
        )
    ).all()
    expected = [r.hrv_ms for r in rows if r.hrv_ms is not None]
    assert len(out["series"]) == len(expected)
    assert abs(out["mean"] - sum(expected) / len(expected)) <= 0.051
    assert abs(out["min"] - min(expected)) <= 0.051
    assert abs(out["max"] - max(expected)) <= 0.051
    assert out["series"][-1]["date"] == TODAY.isoformat()
    assert out["series"][-1]["value"] == 41  # seed: today's HRV


def test_baseline_is_30_days_without_today(seeded: Session, call: ToolCaller) -> None:
    """Brief §8: mean of the last 30 days excluding today."""
    out = call("get_trend", {"metric": "hrv", "days": 7})
    rows = seeded.scalars(
        select(DailySummary).where(
            DailySummary.date >= TODAY - timedelta(days=30), DailySummary.date < TODAY
        )
    ).all()
    vals = [r.hrv_ms for r in rows if r.hrv_ms is not None]
    assert abs(out["baseline"] - sum(vals) / len(vals)) <= 0.051


def test_output_rounded_and_compact(seeded: Session, call: ToolCaller) -> None:
    out = call("get_trend", {"metric": "sleep_h", "days": 90})
    assert_rounded(out, 2)
    assert len(str(out)) < 12000


def test_empty_db_gives_empty_series(call: ToolCaller) -> None:
    out = call("get_trend", {"metric": "hrv", "days": 30})
    assert out["series"] == []
    assert out["baseline"] is None
