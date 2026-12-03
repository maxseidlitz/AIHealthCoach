"""get_checkins: recent check-ins."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analytics.timeutil import day_bounds, local_day
from app.db.models import Checkin
from app.tools._common import hhmm, require_daily_data, today_of, tz
from app.tools.registry import Tool, ToolInput, register


class CheckinsInput(ToolInput):
    days: int = Field(default=7, ge=1, le=30, description="Anzahl Tage bis heute (max. 30)")


def get_checkins(session: Session, args: CheckinsInput, now: datetime) -> dict[str, Any]:
    require_daily_data(session)
    zone = tz()
    today = today_of(now)
    start, _ = day_bounds(today - timedelta(days=args.days - 1), zone)
    rows = session.scalars(select(Checkin).where(Checkin.at >= start).order_by(Checkin.at)).all()
    return {
        "checkins": [
            {
                "date": local_day(c.at, zone).isoformat(),
                "time": hhmm(c.at),
                "stress": c.stress,
                "energy": c.energy,
                "mood": c.mood,
                "note": c.note,
            }
            for c in rows
        ]
    }


register(
    Tool(
        name="get_checkins",
        description=(
            "Check-ins (Stress, Energie, Stimmung 1-5, Notiz) der letzten Tage, max. 30. "
            "Gesperrt ohne Freigabe der Tageswerte."
        ),
        input_model=CheckinsInput,
        handler=get_checkins,
    )
)
