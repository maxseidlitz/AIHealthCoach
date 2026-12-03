"""get_patterns: computed relationships (calendar load effect, streak, sleep debt).

Aggregates only (group means over >= 16 days, a streak length, a 7-day debt); no per-day
value is ever returned, so the tool stays available when ``share_daily_data`` is locked.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from app.analytics.patterns import LOAD_EFFECT_DAYS, hrv_streak, load_effect, sleep_debt
from app.tools._common import BASELINE_LOOKBACK_DAYS, lookback, rnd, summaries, today_of
from app.tools.registry import Tool, ToolInput, register


class PatternsInput(ToolInput):
    pass


def get_patterns(session: Session, args: PatternsInput, now: datetime) -> dict[str, Any]:
    today = today_of(now)
    rows = summaries(session, lookback(today, LOAD_EFFECT_DAYS + BASELINE_LOOKBACK_DAYS), today)
    hrv = {d: r.hrv_ms for d, r in rows.items()}
    cal = {d: r.cal_h for d, r in rows.items()}
    sleep = {d: r.sleep_h for d, r in rows.items()}
    effect = load_effect(cal, hrv, today)
    return {
        "load_effect": (
            {
                "available": True,
                "hrv_after_high_load_ms": rnd(effect.mean_hrv_high, 1),
                "hrv_after_normal_load_ms": rnd(effect.mean_hrv_normal, 1),
                "diff_ms": rnd(effect.diff, 1),
                "days_high": effect.n_high,
                "days_normal": effect.n_normal,
                "note": "High load = more than 5 calendar hours; HRV of the following day.",
            }
            if effect
            else {"available": False, "reason": "Zu wenig Daten (je Gruppe mind. 8 Tage)."}
        ),
        "hrv_streak_days": hrv_streak(hrv, today, max_days=BASELINE_LOOKBACK_DAYS),
        "sleep_debt_h": sleep_debt(sleep, today),
    }


register(
    Tool(
        name="get_patterns",
        description=(
            "Berechnete Zusammenhänge: Termin-Effekt auf die HRV am Folgetag (Tage mit "
            ">5 Kalenderstunden vs. übrige), HRV-Streak unter Baseline und Schlafdefizit. "
            "Nur Aggregate."
        ),
        input_model=PatternsInput,
        handler=get_patterns,
    )
)
