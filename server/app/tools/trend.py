"""get_trend: one metric over time with mean/min/max and baseline."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Literal

from pydantic import Field
from sqlalchemy.orm import Session

from app.analytics.baselines import BASELINE_WINDOW_DAYS, baseline
from app.db.models import DailySummary
from app.tools._common import require_daily_data, rnd, summaries, today_of
from app.tools.registry import Tool, ToolInput, register

Metric = Literal["hrv", "rhr", "sleep_h", "steps", "cal_h", "readiness", "stress", "energy"]
COLUMN: dict[str, str] = {
    "hrv": "hrv_ms",
    "rhr": "rhr",
    "sleep_h": "sleep_h",
    "steps": "steps",
    "cal_h": "cal_h",
    "readiness": "readiness",
    "stress": "stress",
    "energy": "energy",
}
DIGITS: dict[str, int] = {
    "hrv": 1,
    "rhr": 1,
    "sleep_h": 2,
    "steps": 0,
    "cal_h": 2,
    "readiness": 0,
    "stress": 1,
    "energy": 1,
}


class TrendInput(ToolInput):
    metric: Metric
    days: int = Field(default=30, ge=1, le=90, description="Anzahl Tage bis heute (max. 90)")


def _value(row: DailySummary, metric: str) -> float | None:
    v = getattr(row, COLUMN[metric])
    return None if v is None else float(v)


def get_trend(session: Session, args: TrendInput, now: datetime) -> dict[str, Any]:
    require_daily_data(session)
    today = today_of(now)
    first = today - timedelta(days=args.days - 1)
    rows = summaries(session, first - timedelta(days=BASELINE_WINDOW_DAYS), today)
    all_values: dict[date, float | None] = {d: _value(r, args.metric) for d, r in rows.items()}
    digits = DIGITS[args.metric]
    series = [
        {"date": d.isoformat(), "value": rnd(v, digits)}
        for d, v in sorted(all_values.items())
        if d >= first and v is not None
    ]
    values = [v for d, v in all_values.items() if d >= first and v is not None]
    return {
        "metric": args.metric,
        "days": args.days,
        "series": series,
        "mean": rnd(sum(values) / len(values), digits) if values else None,
        "min": rnd(min(values), digits) if values else None,
        "max": rnd(max(values), digits) if values else None,
        "baseline": rnd(baseline(all_values, today), digits),
    }


register(
    Tool(
        name="get_trend",
        description=(
            "Zeitreihe einer Kennzahl (hrv, rhr, sleep_h, steps, cal_h, readiness, stress, "
            "energy) der letzten Tage (max. 90) mit Mittel, Min, Max und persönlicher "
            "Baseline (30 Tage ohne heute). Gesperrt ohne Freigabe der Tageswerte."
        ),
        input_model=TrendInput,
        handler=get_trend,
    )
)
