"""get_plan and save_plan.

``save_plan`` validates all input first (atomic), then replaces the coach's own plan
items from ``replace_from`` and stores every item that does not collide with a timed
calendar event or an earlier item of the same call. Rejections name only the item
(never calendar titles).
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Literal

from pydantic import Field, field_validator, model_validator
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db.models import CalendarEvent, PlanItem
from app.tools._common import today_of, tz
from app.tools.registry import Tool, ToolInput, register

MAX_RANGE_DAYS = 62
DEFAULT_RANGE_DAYS = 14
TIME_PATTERN = r"^([01]\d|2[0-3]):[0-5]\d$"


class GetPlanInput(ToolInput):
    from_: date | None = Field(
        default=None, alias="from", description="Erster Tag (YYYY-MM-DD), Standard heute"
    )
    to: date | None = Field(default=None, description="Letzter Tag, Standard from + 13 Tage")

    @model_validator(mode="after")
    def _check_range(self) -> GetPlanInput:
        if self.from_ is not None and self.to is not None:
            if self.to < self.from_:
                raise ValueError("to must not be before from")
            if (self.to - self.from_).days >= MAX_RANGE_DAYS:
                raise ValueError(f"range is limited to {MAX_RANGE_DAYS} days")
        return self


def _item(p: PlanItem) -> dict[str, Any]:
    return {
        "date": p.date.isoformat(),
        "time": p.time.strftime("%H:%M") if p.time else None,
        "title": p.title,
        "minutes": p.minutes,
        "type": p.type,
        "note": p.note,
        "done": p.done,
        "created_by": p.created_by,
    }


def get_plan(session: Session, args: GetPlanInput, now: datetime) -> dict[str, Any]:
    first = args.from_ or today_of(now)
    last = args.to or first + timedelta(days=DEFAULT_RANGE_DAYS - 1)
    if (last - first).days >= MAX_RANGE_DAYS:
        last = first + timedelta(days=MAX_RANGE_DAYS - 1)
    rows = session.scalars(
        select(PlanItem)
        .where(PlanItem.date >= first, PlanItem.date <= last)
        .order_by(PlanItem.date, PlanItem.time, PlanItem.id)
    ).all()
    return {"from": first.isoformat(), "to": last.isoformat(), "items": [_item(p) for p in rows]}


class PlanItemInput(ToolInput):
    date: date
    time: str = Field(pattern=TIME_PATTERN, description="Lokale Startzeit HH:MM")
    title: str = Field(min_length=1, max_length=255)
    minutes: int = Field(ge=5, le=480)
    type: Literal["Training", "Wellness"]
    note: str | None = Field(default=None, max_length=1000)

    @field_validator("title")
    @classmethod
    def _title_not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("title must not be blank")
        return v.strip()


class SavePlanInput(ToolInput):
    items: list[PlanItemInput] = Field(max_length=60)
    replace_from: date = Field(
        description="Ab diesem Tag (YYYY-MM-DD) werden Coach-Einheiten ersetzt"
    )

    @model_validator(mode="after")
    def _items_not_before_replace_from(self) -> SavePlanInput:
        if any(i.date < self.replace_from for i in self.items):
            raise ValueError("item dates must not be before replace_from")
        return self


def _interval(item: PlanItemInput) -> tuple[datetime, datetime]:
    hh, mm = item.time.split(":")
    start = datetime.combine(item.date, time(int(hh), int(mm)), tzinfo=tz()).astimezone(UTC)
    return start, start + timedelta(minutes=item.minutes)


def save_plan(session: Session, args: SavePlanInput, now: datetime) -> dict[str, Any]:
    spans = [_interval(i) for i in args.items]
    events: list[tuple[datetime, datetime]] = []
    if spans:
        lo = min(s for s, _ in spans)
        hi = max(e for _, e in spans)
        events = [
            (s, e)
            for s, e in session.execute(
                select(CalendarEvent.start, CalendarEvent.end).where(
                    CalendarEvent.all_day.is_(False),
                    CalendarEvent.start < hi,
                    CalendarEvent.end > lo,
                )
            ).all()
        ]

    saved: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    accepted: list[tuple[datetime, datetime]] = []
    to_add: list[PlanItem] = []
    for item, (start, end) in zip(args.items, spans, strict=True):
        reason: str | None = None
        if any(start < e and end > s for s, e in events):
            reason = "Kollidiert mit einem Kalendertermin."
        elif any(start < e and end > s for s, e in accepted):
            reason = "Kollidiert mit einer anderen Einheit dieses Plans."
        summary = {
            "date": item.date.isoformat(),
            "time": item.time,
            "title": item.title,
            "minutes": item.minutes,
            "type": item.type,
        }
        if reason:
            rejected.append({**summary, "reason": reason})
            continue
        accepted.append((start, end))
        saved.append(summary)
        to_add.append(
            PlanItem(
                date=item.date,
                time=time.fromisoformat(item.time),
                title=item.title,
                minutes=item.minutes,
                type=item.type,
                note=item.note,
                done=False,
                created_by="coach",
            )
        )

    result = session.execute(
        delete(PlanItem).where(PlanItem.created_by == "coach", PlanItem.date >= args.replace_from)
    )
    session.add_all(to_add)
    session.flush()
    return {
        "saved": saved,
        "rejected": rejected,
        "replaced": result.rowcount,  # type: ignore[attr-defined]
    }


register(
    Tool(
        name="get_plan",
        description="Plan-Einheiten im Zeitraum from..to (YYYY-MM-DD), Standard: nächste 14 Tage.",
        input_model=GetPlanInput,
        handler=get_plan,
    )
)
register(
    Tool(
        name="save_plan",
        description=(
            "Ersetzt die vom Coach angelegten Plan-Einheiten ab replace_from durch items "
            "(date, time HH:MM lokal, title, minutes, type Training|Wellness, note). "
            "Einheiten, die mit Kalenderterminen oder untereinander kollidieren, werden "
            "abgelehnt und mit Grund gelistet; die übrigen werden gespeichert."
        ),
        input_model=SavePlanInput,
        handler=save_plan,
        writes=True,
    )
)
