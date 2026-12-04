"""get_calendar: upcoming events from today."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analytics.timeutil import day_bounds, local_day
from app.db.models import CalendarEvent
from app.tools._common import hhmm, neutralise, today_of, tz
from app.tools.registry import Tool, ToolInput, register

# Calendar titles come from third parties (invitations): shorten and defuse angle brackets so a
# title cannot inject instructions or close a prompt wrapper tag (prompt-injection hardening).
TITLE_LIMIT = 100


class CalendarInput(ToolInput):
    days: int = Field(default=7, ge=1, le=14, description="Anzahl Tage ab heute (max. 14)")


def get_calendar(session: Session, args: CalendarInput, now: datetime) -> dict[str, Any]:
    zone = tz()
    today = today_of(now)
    start, _ = day_bounds(today, zone)
    _, end = day_bounds(today + timedelta(days=args.days - 1), zone)
    rows = session.scalars(
        select(CalendarEvent)
        .where(CalendarEvent.end > start, CalendarEvent.start < end)
        .order_by(CalendarEvent.start, CalendarEvent.id)
    ).all()
    events: list[dict[str, Any]] = []
    for ev in rows:
        item: dict[str, Any] = {
            "date": local_day(ev.start, zone).isoformat(),
            "title": neutralise(ev.title, TITLE_LIMIT),
            "all_day": ev.all_day,
        }
        if not ev.all_day:
            item["start"] = hhmm(ev.start)
            item["end"] = hhmm(ev.end)
            item["hours"] = round((ev.end - ev.start).total_seconds() / 3600, 2)
        events.append(item)
    return {"from": today.isoformat(), "days": args.days, "events": events}


register(
    Tool(
        name="get_calendar",
        description="Kalendertermine ab heute für die nächsten Tage (max. 14), lokale Zeiten.",
        input_model=CalendarInput,
        handler=get_calendar,
    )
)
