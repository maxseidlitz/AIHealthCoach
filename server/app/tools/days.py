"""get_days: daily values from ``daily_summary``."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from pydantic import Field
from sqlalchemy.orm import Session

from app.db.models import DailySummary
from app.tools._common import require_daily_data, rnd, summaries, today_of
from app.tools.registry import Tool, ToolInput, register


class DaysInput(ToolInput):
    days: int = Field(default=7, ge=1, le=30, description="Anzahl Tage bis heute (max. 30)")


def day_row(r: DailySummary) -> dict[str, Any]:
    return {
        "date": r.date.isoformat(),
        "sleep_h": rnd(r.sleep_h, 2),
        "hrv_ms": rnd(r.hrv_ms, 1),
        "rhr": rnd(r.rhr, 1),
        "steps": r.steps,
        "cal_h": rnd(r.cal_h, 2),
        "meetings": r.meetings,
        "work_h": rnd(r.work_h, 2),
        "workout_min": rnd(r.workout_min, 0),
        "stress": rnd(r.stress, 1),
        "energy": rnd(r.energy, 1),
        "readiness": r.readiness,
    }


def get_days(session: Session, args: DaysInput, now: datetime) -> dict[str, Any]:
    require_daily_data(session)
    today = today_of(now)
    rows = summaries(session, today - timedelta(days=args.days - 1), today)
    return {"days": [day_row(rows[d]) for d in sorted(rows)]}


register(
    Tool(
        name="get_days",
        description=(
            "Tageswerte (Schlaf, HRV, Ruhepuls, Schritte, Termin-Stunden, Check-in-Mittel, "
            "Readiness) der letzten Tage, höchstens 30. Gesperrt, wenn der Nutzer die "
            "Tageswerte nicht freigegeben hat."
        ),
        input_model=DaysInput,
        handler=get_days,
    )
)
