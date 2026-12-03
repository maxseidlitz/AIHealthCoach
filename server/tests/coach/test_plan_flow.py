"""D1 (brief §15 M4, §10): chat -> ``save_plan`` -> 7 plan items without calendar collision.

Mock client only. Dates: today = 2026-12-03 (Thursday), plan for 2026-12-04 .. 2026-12-10.
Seed calendar events start at 08:30 (scripts.seed_testdata), so 06:00-06:45 is free; extra
events are added explicitly where a collision is needed.
Contract points taken from the tool registry (M3): a collision in ``save_plan`` is returned
in the tool result (``rejected`` with reason "Kollidiert ..."), invalid input raises
``ToolError`` and arrives as ``tool_result`` with ``is_error=true`` (plan M4 "Tool-Loop").
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.coach.service import run_chat
from app.db.models import CalendarEvent, ChatMessage, PlanItem
from tests.coach.helpers import (
    BERLIN,
    MODEL,
    NOW,
    FakeAnthropic,
    as_client,
    deltas,
    result_text,
    text_msg,
    tool_msg,
    tool_results,
)

FIRST = date(2026, 12, 4)
DAYS = [FIRST + timedelta(days=i) for i in range(7)]


def _items(hhmm: str = "06:00", overrides: dict[date, str] | None = None) -> list[dict[str, Any]]:
    overrides = overrides or {}
    return [
        {
            "date": d.isoformat(),
            "time": overrides.get(d, hhmm),
            "title": f"Einheit {i + 1}",
            "minutes": 45,
            "type": "Training",
        }
        for i, d in enumerate(DAYS)
    ]


def _save(items: list[dict[str, Any]]) -> tuple[str, dict[str, Any]]:
    return ("save_plan", {"items": items, "replace_from": FIRST.isoformat()})


def _chat(
    factory: sessionmaker[Session], fake: FakeAnthropic, message: str = "Erstelle einen Plan"
) -> list[dict[str, Any]]:
    return list(run_chat(factory, as_client(fake), message, NOW, MODEL))


def _span(day: date, hhmm: str, minutes: int) -> tuple[datetime, datetime]:
    hh, mm = hhmm.split(":")
    start = datetime.combine(day, time(int(hh), int(mm)), tzinfo=BERLIN).astimezone(UTC)
    return start, start + timedelta(minutes=minutes)


def _coach_plan(session: Session) -> list[PlanItem]:
    session.expire_all()
    return list(
        session.scalars(
            select(PlanItem)
            .where(PlanItem.created_by == "coach", PlanItem.date >= FIRST)
            .order_by(PlanItem.date, PlanItem.time)
        )
    )


def _assert_no_calendar_collision(session: Session) -> None:
    events = session.execute(
        select(CalendarEvent.start, CalendarEvent.end).where(CalendarEvent.all_day.is_(False))
    ).all()
    for item in _coach_plan(session):
        assert item.time is not None
        start, end = _span(item.date, item.time.strftime("%H:%M"), item.minutes)
        for ev_start, ev_end in events:
            ev_start = ev_start.replace(tzinfo=UTC) if ev_start.tzinfo is None else ev_start
            ev_end = ev_end.replace(tzinfo=UTC) if ev_end.tzinfo is None else ev_end
            assert not (start < ev_end and end > ev_start), f"{item.date} {item.time} collides"


def test_chat_creates_seven_day_plan_without_collision(
    seeded: Session, session_factory: sessionmaker[Session], fake: FakeAnthropic
) -> None:
    fake.script = [
        tool_msg(("get_calendar", {"days": 7})),
        tool_msg(_save(_items())),
        text_msg("Dein 7-Tage-Plan steht."),
    ]
    events = _chat(session_factory, fake)

    plan = _coach_plan(seeded)
    assert [p.date for p in plan] == DAYS
    assert all(p.time == time(6, 0) and p.minutes == 45 for p in plan)
    assert all(p.type == "Training" and p.done is False for p in plan)
    _assert_no_calendar_collision(seeded)

    assert [e["name"] for e in events if e["type"] == "tool"] == ["get_calendar", "save_plan"]
    assert events[-1] == {"type": "done"}
    assert deltas(events) == "Dein 7-Tage-Plan steht."
    # save_plan result was handed back to the model
    saved = result_text(tool_results(fake.calls[2])[0])
    assert "rejected" in saved and "Einheit 7" in saved


def test_collision_is_reported_and_model_corrects(
    seeded: Session, session_factory: sessionmaker[Session], fake: FakeAnthropic
) -> None:
    # Sunday 2026-12-06 06:15-07:15 blocks the 06:00-06:45 slot.
    start, end = _span(date(2026, 12, 6), "06:15", 60)
    seeded.add(
        CalendarEvent(
            uid="m4-collision",
            recurrence_id="",
            calendar="Test",
            title="Frühtermin",
            start=start,
            end=end,
            all_day=False,
            updated_at=start,
        )
    )
    seeded.commit()

    fake.script = [
        tool_msg(_save(_items())),  # 06:00 on every day -> Sunday collides
        tool_msg(_save(_items(overrides={date(2026, 12, 6): "05:00"}))),  # corrected
        text_msg("Ich habe den Sonntag auf 05:00 verschoben."),
    ]
    events = _chat(session_factory, fake)

    first_result = result_text(tool_results(fake.calls[1])[0])
    assert "Kollidiert" in first_result and "2026-12-06" in first_result
    assert "Frühtermin" not in first_result  # no calendar titles leak into results

    plan = _coach_plan(seeded)
    assert [p.date for p in plan] == DAYS
    sunday = next(p for p in plan if p.date == date(2026, 12, 6))
    assert sunday.time == time(5, 0)
    _assert_no_calendar_collision(seeded)
    assert events[-1] == {"type": "done"}
    assert len(fake.calls) == 3


def test_tool_error_is_returned_as_error_result_and_model_corrects(
    seeded: Session, session_factory: sessionmaker[Session], fake: FakeAnthropic
) -> None:
    fake.script = [
        tool_msg(_save(_items(overrides={date(2026, 12, 5): "25:99"}))),  # invalid time
        tool_msg(_save(_items())),
        text_msg("Korrigiert."),
    ]
    events = _chat(session_factory, fake)

    (block,) = tool_results(fake.calls[1])
    assert block["tool_use_id"] == "toolu_1"
    assert block["is_error"] is True
    assert result_text(block)  # a readable message, not empty
    assert "Traceback" not in result_text(block)

    assert [p.date for p in _coach_plan(seeded)] == DAYS
    assert events[-1] == {"type": "done"}
    # a failed round writes nothing: only the corrected call produced plan rows
    assert len(_coach_plan(seeded)) == 7


def test_plan_survives_in_new_session_and_chat_is_stored(
    seeded: Session, session_factory: sessionmaker[Session], fake: FakeAnthropic
) -> None:
    """Write tools run inside run_chat's own session: results must be committed."""
    fake.script = [tool_msg(_save(_items())), text_msg("Fertig.")]
    _chat(session_factory, fake, "Plane meine Woche")

    with session_factory() as other:
        rows = other.scalars(select(ChatMessage).order_by(ChatMessage.id)).all()
        assert [(r.role, r.content) for r in rows] == [
            ("user", "Plane meine Woche"),
            ("assistant", "Fertig."),
        ]
        assert rows[1].tool_calls_json is not None
        assert [c["name"] for c in rows[1].tool_calls_json] == ["save_plan"]
        assert len(_coach_plan(other)) == 7
