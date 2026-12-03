"""get_patterns (brief §8/§9): Termin-Effekt (>= 8 days per group) + streak + sleep debt.

ASSUMPTION (output keys): ``load_effect`` {available, diff_ms, ...}, ``hrv_streak_days``,
``sleep_debt_h``.
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import DailySummary
from scripts.seed_testdata import seed
from tests.tools.conftest import TODAY, ToolCaller, assert_rounded, has_number


def _expected_effect(session: Session) -> tuple[float, float, int, int]:
    rows = {
        r.date: r
        for r in session.scalars(
            select(DailySummary).where(
                DailySummary.date >= TODAY - timedelta(days=91), DailySummary.date <= TODAY
            )
        )
    }
    high: list[float] = []
    normal: list[float] = []
    for k in range(1, 91):
        d = TODAY - timedelta(days=k)
        cur, nxt = rows.get(d), rows.get(d + timedelta(days=1))
        if cur is None or nxt is None or cur.cal_h is None or nxt.hrv_ms is None:
            continue
        (high if cur.cal_h > 5 else normal).append(nxt.hrv_ms)
    return sum(high) / len(high), sum(normal) / len(normal), len(high), len(normal)


def test_load_effect_by_hand(seeded: Session, call: ToolCaller) -> None:
    """Mean HRV the day after cal_h > 5 vs <= 5 (brief §8), computed from daily_summary."""
    m_high, m_normal, n_high, n_normal = _expected_effect(seeded)
    assert n_high >= 8
    assert n_normal >= 8
    effect = call("get_patterns")["load_effect"]
    assert effect["available"] is True
    assert abs(effect["hrv_after_high_load_ms"] - m_high) <= 0.051
    assert abs(effect["hrv_after_normal_load_ms"] - m_normal) <= 0.051
    assert abs(effect["diff_ms"] - (m_normal - m_high)) <= 0.11
    assert effect["days_high"] == n_high
    assert effect["days_normal"] == n_normal


def test_streak_and_sleep_debt(seeded: Session, call: ToolCaller) -> None:
    out = call("get_patterns")
    assert out["hrv_streak_days"] == 3
    rows = seeded.scalars(
        select(DailySummary).where(
            DailySummary.date > TODAY - timedelta(days=7), DailySummary.date <= TODAY
        )
    ).all()
    expected = sum(max(0.0, 7.5 - r.sleep_h) for r in rows if r.sleep_h is not None)
    assert has_number(out, expected, tol=0.101)


def test_effect_withheld_with_too_few_days(session: Session, call: ToolCaller) -> None:
    """Brief §8: only output with >= 8 days per group; 12 seeded days cannot satisfy that."""
    seed(session, days=12, seed=7, today=TODAY)
    session.commit()
    effect = call("get_patterns")["load_effect"]
    assert effect["available"] is False
    assert "diff_ms" not in effect


def test_empty_db(call: ToolCaller) -> None:
    out = call("get_patterns")
    assert out["load_effect"]["available"] is False
    assert out["hrv_streak_days"] == 0
    assert out["sleep_debt_h"] == 0


def test_compact_and_rounded(seeded: Session, call: ToolCaller) -> None:
    out = call("get_patterns")
    assert_rounded(out, 2)
    assert len(str(out)) < 2000
