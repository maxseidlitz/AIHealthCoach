"""get_calendar (brief §9): events from today, days <= 14, local HH:MM (UTC stored).

ASSUMPTION (output keys): ``events`` = list of {date, title, all_day, start, end}; all-day
events carry no start/end times.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy.orm import Session

from app.tools.registry import ToolError
from tests.tools.conftest import BERLIN, TODAY, ToolCaller, add_event


def test_today_events_with_local_times(seeded: Session, call: ToolCaller) -> None:
    """Seed agenda today starts 08:30 Berlin (= 07:30 UTC in December)."""
    out = call("get_calendar", {"days": 1})
    events = out["events"]
    assert len(events) == 7
    first = events[0]
    assert first["title"] == "Vorlesung"
    assert first["start"] == "08:30"
    assert first["end"] == "10:00"
    assert events[-1]["start"] == "16:45"
    assert events[-1]["end"] == "17:15"
    assert all(e["date"] == TODAY.isoformat() for e in events)


def test_days_limit_14(seeded: Session, call: ToolCaller) -> None:
    with pytest.raises(ToolError):
        call("get_calendar", {"days": 15})
    with pytest.raises(ToolError):
        call("get_calendar", {"days": 0})
    out = call("get_calendar", {"days": 14})
    last = TODAY + timedelta(days=13)
    assert all(TODAY.isoformat() <= e["date"] <= last.isoformat() for e in out["events"])


def test_window_excludes_past_and_beyond(seeded: Session, call: ToolCaller) -> None:
    out = call("get_calendar", {"days": 3})
    dates = {e["date"] for e in out["events"]}
    assert min(dates) >= TODAY.isoformat()
    assert max(dates) <= (TODAY + timedelta(days=2)).isoformat()


def test_today_is_local_day_not_utc_day(seeded: Session, call: ToolCaller) -> None:
    """00:30 Berlin on 12-04 is still 12-03 in UTC; the window must start at 12-04 local."""
    now = datetime(2026, 12, 4, 0, 30, tzinfo=BERLIN)
    out = call("get_calendar", {"days": 1}, now=now)
    assert out["events"]
    assert {e["date"] for e in out["events"]} == {"2026-12-04"}


@pytest.mark.parametrize(
    ("day", "hh", "expected"),
    [
        (date(2026, 7, 6), 10, "10:00"),  # CEST, UTC+2 -> stored 08:00 UTC
        (date(2026, 12, 7), 10, "10:00"),  # CET, UTC+1 -> stored 09:00 UTC
        (date(2026, 3, 29), 10, "10:00"),  # day of the spring-forward change (02:00 -> 03:00)
        (date(2026, 10, 25), 10, "10:00"),  # day of the fall-back change
    ],
)
def test_dst_local_times(
    session: Session, call: ToolCaller, day: date, hh: int, expected: str
) -> None:
    add_event(session, day, (hh, 0), (hh + 1, 0), "Termin")
    now = datetime.combine(day, datetime.min.time(), tzinfo=BERLIN)
    event = call("get_calendar", {"days": 1}, now=now)["events"][0]
    assert event["start"] == expected
    assert event["end"] == "11:00"
    assert event["date"] == day.isoformat()


def test_event_stored_as_utc_is_shown_local(session: Session, call: ToolCaller) -> None:
    from app.db.models import CalendarEvent

    day = date(2026, 12, 7)
    session.add(
        CalendarEvent(
            uid="utc-1",
            recurrence_id="",
            calendar="Test",
            title="UTC-Termin",
            start=datetime(2026, 12, 7, 9, 0, tzinfo=UTC),
            end=datetime(2026, 12, 7, 10, 0, tzinfo=UTC),
            all_day=False,
            updated_at=datetime(2026, 12, 1, tzinfo=UTC),
        )
    )
    session.flush()
    now = datetime.combine(day, datetime.min.time(), tzinfo=BERLIN)
    event = call("get_calendar", {"days": 1}, now=now)["events"][0]
    assert (event["start"], event["end"]) == ("10:00", "11:00")


def test_all_day_event_has_no_clock_times(session: Session, call: ToolCaller) -> None:
    day = date(2026, 12, 7)
    add_event(session, day, (0, 0), (0, 0), "Feiertag", all_day=True)
    add_event(session, day, (9, 0), (10, 0), "Meeting")
    now = datetime.combine(day, datetime.min.time(), tzinfo=BERLIN)
    events = call("get_calendar", {"days": 1}, now=now)["events"]
    by_title = {e["title"]: e for e in events}
    assert by_title["Meeting"]["start"] == "09:00"
    assert not re.search(r"\d\d:\d\d", str(by_title["Feiertag"]))


def test_empty_calendar(call: ToolCaller) -> None:
    assert call("get_calendar", {"days": 7})["events"] == []
