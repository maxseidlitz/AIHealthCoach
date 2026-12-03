"""CalDAV sync against a local Radicale server (plan M2 C4, C6; brief §7.3, §15 M2).

Expected values are derived by hand from docs/loop/m2-plan.md ("CalDAV"):
window = today -60 … +14 days, recurring events expanded, one row per
(uid, recurrence_id), recurrence_id = RECURRENCE-ID / instance start as UTC ISO,
all-day → ``all_day=True``, floating time = Europe/Berlin, events of calendars not in
``CALDAV_CALENDARS`` ignored, events no longer on the server deleted inside the window,
``daily_summary`` recomputed (cal_h/meetings per plan M1 "Tageswerte").

All calendar data is synthetic.
"""

from __future__ import annotations

import logging
import subprocess
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from caldav.davclient import DAVClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models import CalendarEvent, DailySummary
from app.ingest.caldav_sync import sync_calendars
from tests.ingest.helpers import utc
from tests.ingest.radicale_server import (
    DAV_PASSWORD,
    DAV_USER,
    RadicaleServer,
    start_radicale,
    vcalendar,
    vevent,
)

# "today" for the sync: Wednesday 2025-01-15 (CET, UTC+1).
# Window: 2024-11-16 … 2025-01-29 (local days).
NOW = utc(2025, 1, 15, 10)

ClientFactory = Callable[[], DAVClient]


@pytest.fixture
def radicale(tmp_path: Path) -> Iterator[RadicaleServer]:
    proc, server = start_radicale(tmp_path / "radicale")
    try:
        yield server
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


@pytest.fixture
def client_factory(radicale: RadicaleServer) -> ClientFactory:
    def factory() -> DAVClient:
        return DAVClient(url=f"{radicale.base_url}/", username=DAV_USER, password=DAV_PASSWORD)

    return factory


def _set_calendars(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("CALDAV_CALENDARS", value)
    get_settings.cache_clear()


PLAIN = vevent(
    "plain-1",
    "Planning",
    "DTSTART;TZID=Europe/Berlin:20250114T090000",
    "DTEND;TZID=Europe/Berlin:20250114T103000",
)
FLOATING = vevent("floating-1", "Lunch", "DTSTART:20250114T120000", "DTEND:20250114T130000")
UTC_EVENT = vevent("utc-1", "Call", "DTSTART:20250114T150000Z", "DTEND:20250114T160000Z")
ALL_DAY = vevent("allday-1", "Holiday", "DTSTART;VALUE=DATE:20250113", "DTEND;VALUE=DATE:20250114")
WEEKLY = vevent(
    "weekly-1",
    "Weekly sync",
    "DTSTART;TZID=Europe/Berlin:20250106T140000",
    "DTEND;TZID=Europe/Berlin:20250106T150000",
    "RRULE:FREQ=WEEKLY;COUNT=4",
)
WEEKLY_OVERRIDE = vevent(
    "weekly-1",
    "Weekly sync (moved)",
    "RECURRENCE-ID;TZID=Europe/Berlin:20250113T140000",
    "DTSTART;TZID=Europe/Berlin:20250113T160000",
    "DTEND;TZID=Europe/Berlin:20250113T173000",
)
FUTURE = vevent(
    "far-future-1",
    "Too far ahead",
    "DTSTART;TZID=Europe/Berlin:20250210T090000",
    "DTEND;TZID=Europe/Berlin:20250210T100000",
)
PAST = vevent(
    "far-past-1",
    "Too far back",
    "DTSTART;TZID=Europe/Berlin:20241110T090000",
    "DTEND;TZID=Europe/Berlin:20241110T100000",
)
IGNORED = vevent(
    "ignored-1",
    "Other calendar",
    "DTSTART;TZID=Europe/Berlin:20250114T180000",
    "DTEND;TZID=Europe/Berlin:20250114T200000",
)


def _populate(server: RadicaleServer) -> None:
    server.make_calendar("arbeit", "Arbeit")
    server.make_calendar("privat", "Privat")
    server.make_calendar("ignoriert", "Ignoriert")
    server.put_event("arbeit", "plain-1", vcalendar(PLAIN))
    server.put_event("arbeit", "floating-1", vcalendar(FLOATING, with_tz=False))
    server.put_event("arbeit", "utc-1", vcalendar(UTC_EVENT, with_tz=False))
    server.put_event("privat", "allday-1", vcalendar(ALL_DAY, with_tz=False))
    server.put_event("arbeit", "weekly-1", vcalendar(WEEKLY, WEEKLY_OVERRIDE))
    server.put_event("arbeit", "far-future-1", vcalendar(FUTURE))
    server.put_event("arbeit", "far-past-1", vcalendar(PAST))
    server.put_event("ignoriert", "ignored-1", vcalendar(IGNORED))


def _rows(session: Session) -> list[CalendarEvent]:
    session.expire_all()
    return list(
        session.scalars(select(CalendarEvent).order_by(CalendarEvent.uid, CalendarEvent.start))
    )


def _by_uid(session: Session, uid: str) -> list[CalendarEvent]:
    return [r for r in _rows(session) if r.uid == uid]


def _summary(session: Session, day: date) -> DailySummary:
    session.expire_all()
    row = session.get(DailySummary, day)
    assert row is not None, f"daily_summary for {day} missing"
    return row


def _rid(value: str) -> datetime:
    """Parse a stored recurrence_id (UTC ISO-8601, ``Z`` or ``+00:00``)."""
    parsed = datetime.fromisoformat(value)
    assert parsed.utcoffset() is not None, "recurrence_id must carry a UTC offset"
    return parsed.astimezone(UTC)


@pytest.fixture
def populated(radicale: RadicaleServer, monkeypatch: pytest.MonkeyPatch) -> RadicaleServer:
    _populate(radicale)
    _set_calendars(monkeypatch, "Arbeit,Privat")
    return radicale


# --- C4: upsert, filters, window -------------------------------------------------


def test_sync_stores_events_of_configured_calendars_in_window(
    session: Session, populated: RadicaleServer, client_factory: ClientFactory
) -> None:
    sync_calendars(session, client_factory, NOW)

    uids = {r.uid for r in _rows(session)}
    assert uids == {"plain-1", "floating-1", "utc-1", "allday-1", "weekly-1"}


def test_plain_event_with_tzid_stored_as_utc(
    session: Session, populated: RadicaleServer, client_factory: ClientFactory
) -> None:
    sync_calendars(session, client_factory, NOW)

    [row] = _by_uid(session, "plain-1")
    assert row.recurrence_id == ""
    assert row.title == "Planning"
    assert row.calendar == "Arbeit"
    assert row.all_day is False
    # 09:00-10:30 CET = 08:00-09:30 UTC
    assert row.start == utc(2025, 1, 14, 8, 0)
    assert row.end == utc(2025, 1, 14, 9, 30)


def test_floating_time_is_interpreted_as_europe_berlin(
    session: Session, populated: RadicaleServer, client_factory: ClientFactory
) -> None:
    sync_calendars(session, client_factory, NOW)

    [row] = _by_uid(session, "floating-1")
    assert row.start == utc(2025, 1, 14, 11, 0)
    assert row.end == utc(2025, 1, 14, 12, 0)


def test_utc_event_kept_in_utc(
    session: Session, populated: RadicaleServer, client_factory: ClientFactory
) -> None:
    sync_calendars(session, client_factory, NOW)

    [row] = _by_uid(session, "utc-1")
    assert row.start == utc(2025, 1, 14, 15, 0)
    assert row.end == utc(2025, 1, 14, 16, 0)


def test_all_day_event_flagged(
    session: Session, populated: RadicaleServer, client_factory: ClientFactory
) -> None:
    sync_calendars(session, client_factory, NOW)

    [row] = _by_uid(session, "allday-1")
    assert row.all_day is True
    assert row.calendar == "Privat"
    assert row.title == "Holiday"


def test_recurring_event_expanded_one_row_per_instance(
    session: Session, populated: RadicaleServer, client_factory: ClientFactory
) -> None:
    sync_calendars(session, client_factory, NOW)

    rows = _by_uid(session, "weekly-1")
    # COUNT=4: Jan 6, 13 (overridden), 20, 27 — all inside the window, no extra master row.
    assert len(rows) == 4
    rids = sorted(_rid(r.recurrence_id) for r in rows)
    assert rids == [
        utc(2025, 1, 6, 13),
        utc(2025, 1, 13, 13),
        utc(2025, 1, 20, 13),
        utc(2025, 1, 27, 13),
    ]
    regular = [r for r in rows if _rid(r.recurrence_id) != utc(2025, 1, 13, 13)]
    for r in regular:
        assert r.title == "Weekly sync"
        assert r.start == _rid(r.recurrence_id)
        assert (r.end - r.start).total_seconds() == 3600


def test_overridden_instance_uses_override_values(
    session: Session, populated: RadicaleServer, client_factory: ClientFactory
) -> None:
    sync_calendars(session, client_factory, NOW)

    [moved] = [
        r for r in _by_uid(session, "weekly-1") if _rid(r.recurrence_id) == utc(2025, 1, 13, 13)
    ]
    assert moved.title == "Weekly sync (moved)"
    # 16:00-17:30 CET = 15:00-16:30 UTC; RECURRENCE-ID stays the original 14:00 CET start.
    assert moved.start == utc(2025, 1, 13, 15, 0)
    assert moved.end == utc(2025, 1, 13, 16, 30)


def test_events_outside_window_not_stored(
    session: Session, populated: RadicaleServer, client_factory: ClientFactory
) -> None:
    sync_calendars(session, client_factory, NOW)

    uids = {r.uid for r in _rows(session)}
    assert "far-future-1" not in uids  # 2025-02-10 > today + 14
    assert "far-past-1" not in uids  # 2024-11-10 < today - 60


def test_calendar_not_in_caldav_calendars_ignored(
    session: Session, populated: RadicaleServer, client_factory: ClientFactory
) -> None:
    sync_calendars(session, client_factory, NOW)

    assert _by_uid(session, "ignored-1") == []
    assert all(r.calendar != "Ignoriert" for r in _rows(session))


def test_empty_caldav_calendars_means_all_calendars(
    session: Session,
    populated: RadicaleServer,
    client_factory: ClientFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_calendars(monkeypatch, "")
    sync_calendars(session, client_factory, NOW)

    [row] = _by_uid(session, "ignored-1")
    assert row.calendar == "Ignoriert"


def test_resync_is_idempotent(
    session: Session, populated: RadicaleServer, client_factory: ClientFactory
) -> None:
    sync_calendars(session, client_factory, NOW)
    first = {(r.uid, r.recurrence_id): (r.id, r.title, r.start, r.end) for r in _rows(session)}

    sync_calendars(session, client_factory, NOW)
    second = {(r.uid, r.recurrence_id): (r.id, r.title, r.start, r.end) for r in _rows(session)}

    assert second == first
    assert len(first) == 8  # plain, floating, utc, all-day, 4 weekly instances


def test_changed_event_is_updated_in_place(
    session: Session, populated: RadicaleServer, client_factory: ClientFactory
) -> None:
    sync_calendars(session, client_factory, NOW)
    [before] = _by_uid(session, "plain-1")
    row_id = before.id

    populated.put_event(
        "arbeit",
        "plain-1",
        vcalendar(
            vevent(
                "plain-1",
                "Planning v2",
                "DTSTART;TZID=Europe/Berlin:20250114T100000",
                "DTEND;TZID=Europe/Berlin:20250114T120000",
            )
        ),
    )
    sync_calendars(session, client_factory, NOW)

    [after] = _by_uid(session, "plain-1")
    assert after.id == row_id
    assert after.title == "Planning v2"
    assert after.start == utc(2025, 1, 14, 9, 0)
    assert after.end == utc(2025, 1, 14, 11, 0)


def test_deleted_event_removed(
    session: Session, populated: RadicaleServer, client_factory: ClientFactory
) -> None:
    sync_calendars(session, client_factory, NOW)
    assert len(_by_uid(session, "plain-1")) == 1

    populated.delete_event("arbeit", "plain-1")
    sync_calendars(session, client_factory, NOW)

    assert _by_uid(session, "plain-1") == []
    # The other events of the same calendar stay.
    assert len(_by_uid(session, "weekly-1")) == 4
    assert len(_by_uid(session, "floating-1")) == 1


def test_stale_row_in_window_deleted_but_rows_outside_window_kept(
    session: Session, populated: RadicaleServer, client_factory: ClientFactory
) -> None:
    session.add_all(
        [
            # In the window, same calendar, no longer on the server → deleted.
            CalendarEvent(
                uid="gone-1",
                recurrence_id="",
                calendar="Arbeit",
                title="Gone",
                start=utc(2025, 1, 10, 8),
                end=utc(2025, 1, 10, 9),
                all_day=False,
            ),
            # Outside the window (history) → must be kept.
            CalendarEvent(
                uid="old-1",
                recurrence_id="",
                calendar="Arbeit",
                title="Old",
                start=utc(2024, 6, 3, 8),
                end=utc(2024, 6, 3, 9),
                all_day=False,
            ),
        ]
    )
    session.commit()

    sync_calendars(session, client_factory, NOW)

    uids = {r.uid for r in _rows(session)}
    assert "gone-1" not in uids
    assert "old-1" in uids


def test_dst_change_inside_recurrence(
    session: Session,
    radicale: RadicaleServer,
    client_factory: ClientFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Weekly 09:00 Europe/Berlin across the switch to CEST on 2025-03-30.
    radicale.make_calendar("arbeit", "Arbeit")
    radicale.put_event(
        "arbeit",
        "dst-1",
        vcalendar(
            vevent(
                "dst-1",
                "Standup",
                "DTSTART;TZID=Europe/Berlin:20250324T090000",
                "DTEND;TZID=Europe/Berlin:20250324T091500",
                "RRULE:FREQ=WEEKLY;COUNT=2",
            )
        ),
    )
    _set_calendars(monkeypatch, "Arbeit")

    sync_calendars(session, client_factory, utc(2025, 3, 26, 10))

    starts = sorted(r.start for r in _by_uid(session, "dst-1"))
    assert starts == [utc(2025, 3, 24, 8, 0), utc(2025, 3, 31, 7, 0)]


# --- C6: daily_summary recomputed ---------------------------------------------------


def test_sync_recomputes_cal_h_and_meetings(
    session: Session, populated: RadicaleServer, client_factory: ClientFactory
) -> None:
    sync_calendars(session, client_factory, NOW)

    day14 = _summary(session, date(2025, 1, 14))
    # 09:00-10:30 + 12:00-13:00 + 16:00-17:00 local = 3.5 h; ignored calendar not counted.
    assert day14.cal_h == pytest.approx(3.5)
    assert day14.meetings == 3

    day13 = _summary(session, date(2025, 1, 13))
    # Moved weekly instance 16:00-17:30 = 1.5 h; the all-day event does not count.
    assert day13.cal_h == pytest.approx(1.5)
    assert day13.meetings == 1


def test_sync_recomputes_after_change_and_delete(
    session: Session, populated: RadicaleServer, client_factory: ClientFactory
) -> None:
    sync_calendars(session, client_factory, NOW)

    # Move "Planning" to 10:00-12:00 local: union with Lunch 12:00-13:00 = 3 h, + Call 1 h.
    populated.put_event(
        "arbeit",
        "plain-1",
        vcalendar(
            vevent(
                "plain-1",
                "Planning",
                "DTSTART;TZID=Europe/Berlin:20250114T100000",
                "DTEND;TZID=Europe/Berlin:20250114T120000",
            )
        ),
    )
    sync_calendars(session, client_factory, NOW)
    assert _summary(session, date(2025, 1, 14)).cal_h == pytest.approx(4.0)

    populated.delete_event("arbeit", "plain-1")
    sync_calendars(session, client_factory, NOW)
    day14 = _summary(session, date(2025, 1, 14))
    assert day14.cal_h == pytest.approx(2.0)
    assert day14.meetings == 2


# --- review round 1: guards and warnings (mocked client) ------------------------------------


class _FakeResource:
    def __init__(self, component: Any) -> None:
        self._component = component

    def get_icalendar_component(self) -> Any:
        return self._component


class _FakeClient:
    def __init__(self, calendars: dict[str, list[Any]]) -> None:
        self._calendars = calendars

    def __enter__(self) -> _FakeClient:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def get_calendars(self) -> list[Any]:
        return [
            SimpleNamespace(url=f"http://x/{n}/", get_display_name=lambda n=n: n)
            for n in self._calendars
        ]

    def search_calendar(self, calendar: Any, **_: Any) -> list[_FakeResource]:
        return [_FakeResource(c) for c in self._calendars[calendar.get_display_name()]]


def _component(uid: str, *extra: str) -> Any:
    from icalendar import Event as ICalEvent

    lines = [
        "BEGIN:VEVENT",
        f"UID:{uid}",
        "DTSTART:20250114T150000Z",
        "DTEND:20250114T160000Z",
        *extra,
        "END:VEVENT",
    ]
    return ICalEvent.from_ical("\r\n".join(lines))


def _fake_factory(calendars: dict[str, list[Any]]) -> ClientFactory:
    return lambda: cast("DAVClient", _FakeClient(calendars))


def _seed(session: Session, n: int, calendar: str = "Arbeit") -> None:
    session.add_all(
        CalendarEvent(
            uid=f"seed-{i}",
            recurrence_id="",
            calendar=calendar,
            title="t",
            start=utc(2025, 1, 10, 8 + i % 8),
            end=utc(2025, 1, 10, 9 + i % 8),
            all_day=False,
        )
        for i in range(n)
    )
    session.commit()


def test_empty_server_answer_does_not_wipe_calendar(
    session: Session, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _set_calendars(monkeypatch, "Arbeit")
    _seed(session, 5)

    with caplog.at_level(logging.WARNING):
        result = sync_calendars(session, _fake_factory({"Arbeit": []}), NOW)

    assert result.deleted == 0
    assert len(_rows(session)) == 5
    assert "deletion skipped" in caplog.text


def test_empty_server_answer_with_few_rows_deletes(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set_calendars(monkeypatch, "Arbeit")
    _seed(session, 4)

    result = sync_calendars(session, _fake_factory({"Arbeit": []}), NOW)

    assert result.deleted == 4


def test_unexpanded_master_logs_warning_with_counts_only(
    session: Session, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _set_calendars(monkeypatch, "Arbeit")
    master = _component("series-1", "SUMMARY:Secret title", "RRULE:FREQ=WEEKLY")

    with caplog.at_level(logging.WARNING):
        sync_calendars(session, _fake_factory({"Arbeit": [master]}), NOW)

    assert "1 unexpanded recurring master" in caplog.text
    assert "Secret title" not in caplog.text


@pytest.mark.parametrize(
    ("url", "warns"),
    [
        ("http://cal.example.com/dav", True),
        ("https://cal.example.com/dav", False),
        ("http://localhost:5232/", False),
        ("http://127.0.0.1:5232/", False),
        ("http://box.tail1234.ts.net/dav", False),
    ],
)
def test_plain_http_url_warning(
    url: str, warns: bool, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from app.ingest.caldav_sync import default_client_factory

    monkeypatch.setenv("CALDAV_URL", url)
    monkeypatch.setenv("CALDAV_USER", "user")
    monkeypatch.setenv("CALDAV_PASSWORD", "pw-not-a-secret")
    get_settings.cache_clear()

    with caplog.at_level(logging.WARNING):
        default_client_factory()

    assert ("does not use https" in caplog.text) is warns
    assert "pw-not-a-secret" not in caplog.text
