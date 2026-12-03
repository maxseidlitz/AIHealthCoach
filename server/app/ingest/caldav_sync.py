"""CalDAV calendar sync: load events of the window, upsert, delete vanished ones, recompute.

Spec: docs/AGENT_BRIEF.md §7.3, docs/loop/m2-plan.md ("CalDAV"), ADR 0002 (identity).

Sources:
- caldav 3.7 client API (``DAVClient.get_calendars``, ``DAVClient.search_calendar``,
  ``Calendar.search(..., expand=True, server_expand=True)``,
  ``CalendarObjectResource.get_icalendar_component``):
  https://caldav.readthedocs.io/stable/ and
  https://github.com/python-caldav/caldav/blob/v3.7.0/caldav/collection.py (``Calendar.search``)
- icalendar 7 ``Event.start``/``Event.end`` (DTEND, else DTSTART+DURATION, else
  RFC 5545 defaults): https://icalendar.readthedocs.io/en/stable/
- RFC 4791 §9.6.5 (CALDAV:expand, instances returned with RECURRENCE-ID in UTC):
  https://www.rfc-editor.org/rfc/rfc4791#section-9.6.5
- RFC 5545 §3.3.5 (floating times = local time of the attendee, here ``TIMEZONE``):
  https://www.rfc-editor.org/rfc/rfc5545#section-3.3.5
- RFC 5545 §3.6.1 (all-day events: DTSTART as DATE, DTEND exclusive, default 1 day):
  https://www.rfc-editor.org/rfc/rfc5545#section-3.6.1
- RFC 5545 §3.8.4.4 / §3.8.4.7 (RECURRENCE-ID, UID):
  https://www.rfc-editor.org/rfc/rfc5545#section-3.8.4.4

Event titles can be private: logs contain counts only, never titles or times.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import cast
from urllib.parse import unquote, urlparse
from zoneinfo import ZoneInfo

from caldav.collection import Calendar
from caldav.davclient import DAVClient
from icalendar import Event as ICalEvent
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analytics.summary import recompute_days
from app.analytics.timeutil import day_bounds, local_day
from app.config import get_settings, parse_csv
from app.db.models import CalendarEvent

logger = logging.getLogger(__name__)

DAYS_BACK = 60
DAYS_AHEAD = 14
# Column lengths of calendar_events (app/db/models.py).
_UID_MAX = 255
_CALENDAR_MAX = 128
# Do not wipe a calendar's window when the server returns nothing but we hold this many rows.
_EMPTY_GUARD_MIN_ROWS = 5
_PLAIN_HTTP_OK_HOSTS = ("localhost", "127.0.0.1")


class CalDAVNotConfiguredError(RuntimeError):
    """CALDAV_URL, CALDAV_USER or CALDAV_PASSWORD is missing."""


@dataclass
class SyncResult:
    """Counts of one sync run (no titles/times, safe to log)."""

    calendars: int = 0
    fetched: int = 0
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0
    deleted: int = 0
    skipped: int = 0
    recomputed_days: int = 0


@dataclass(frozen=True)
class _ParsedEvent:
    uid: str
    recurrence_id: str
    calendar: str
    title: str
    start: datetime
    end: datetime
    all_day: bool

    @property
    def key(self) -> tuple[str, str]:
        return (self.uid, self.recurrence_id)


def _warn_if_insecure(url: str) -> None:
    """Warn (host only, never credentials) if the URL is not https and not local/Tailscale."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme == "https" or host in _PLAIN_HTTP_OK_HOSTS or host.endswith(".ts.net"):
        return
    logger.warning("caldav: CALDAV_URL for host %s does not use https", host or "?")


def default_client_factory() -> DAVClient:
    """Build a ``DAVClient`` from ``CALDAV_URL``/``CALDAV_USER``/``CALDAV_PASSWORD``."""
    settings = get_settings()
    if not settings.caldav_url or not settings.caldav_user or settings.caldav_password is None:
        raise CalDAVNotConfiguredError("CalDAV is not configured")
    _warn_if_insecure(settings.caldav_url)
    return DAVClient(
        url=settings.caldav_url,
        username=settings.caldav_user,
        password=settings.caldav_password.get_secret_value(),
    )


def window(now: datetime, tz: ZoneInfo) -> tuple[datetime, datetime]:
    """UTC interval ``[start of today-60, end of today+14)`` in local days of ``tz``."""
    today = local_day(now, tz)
    start, _ = day_bounds(today - timedelta(days=DAYS_BACK), tz)
    _, end = day_bounds(today + timedelta(days=DAYS_AHEAD), tz)
    return start, end


def _to_utc(value: date | datetime, tz: ZoneInfo) -> datetime:
    """DATE → local midnight; floating DATE-TIME → ``tz``; aware → converted. Result in UTC."""
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            value = value.replace(tzinfo=tz)
        return value.astimezone(UTC)
    return datetime.combine(value, time.min, tzinfo=tz).astimezone(UTC)


def _calendar_name(calendar: Calendar) -> str:
    name = cast(str | None, calendar.get_display_name())
    if not name:
        # No DAV:displayname → last path segment of the collection URL.
        name = unquote(str(calendar.url).rstrip("/").rsplit("/", 1)[-1])
    return name[:_CALENDAR_MAX]


def _parse(component: object, calendar: str, tz: ZoneInfo) -> _ParsedEvent | None:
    """One expanded VEVENT → ``_ParsedEvent``; ``None`` if unusable or cancelled."""
    if not isinstance(component, ICalEvent):
        return None
    uid = str(component.get("UID", "")).strip()
    if not uid or len(uid) > _UID_MAX:
        return None
    # RFC 5545 §3.8.1.11: a cancelled instance does not take place.
    if str(component.get("STATUS", "")).upper() == "CANCELLED":
        return None
    try:
        raw_start = component.start
        raw_end = component.end
    except (ValueError, KeyError):  # icalendar's InvalidCalendar/IncompleteComponent
        return None
    all_day = not isinstance(raw_start, datetime)
    start = _to_utc(raw_start, tz)
    end = max(_to_utc(raw_end, tz), start)

    rid_value = component.RECURRENCE_ID
    if rid_value is not None:
        recurrence_id = _to_utc(rid_value, tz).isoformat()
    elif component.get("RRULE") is not None:
        # Unexpanded master (server ignored the expansion): use the instance start.
        recurrence_id = start.isoformat()
    else:
        recurrence_id = ""
    title = str(component.get("SUMMARY", ""))
    return _ParsedEvent(uid, recurrence_id, calendar, title, start, end, all_day)


def _fetch(
    client: DAVClient, wanted: list[str], start: datetime, end: datetime, tz: ZoneInfo
) -> tuple[list[str], dict[tuple[str, str], _ParsedEvent], int, int]:
    """Read all selected calendars. Returns (calendar names, events by key, fetched, skipped)."""
    calendars = client.get_calendars()
    by_name = [(_calendar_name(c), c) for c in calendars]
    if wanted:
        selected = [(n, c) for n, c in by_name if n in wanted]
        missing = len(set(wanted) - {n for n, _ in selected})
        if missing:
            logger.warning("caldav: %d configured calendar(s) not found", missing)
    else:
        selected = by_name

    events: dict[tuple[str, str], _ParsedEvent] = {}
    fetched = skipped = unexpanded = 0
    local_start, local_end = start.astimezone(tz), end.astimezone(tz)
    for name, calendar in selected:
        # expand=True + server_expand=True: CALDAV:expand on the server (RFC 4791 §9.6.5);
        # caldav additionally splits/filters client-side, so every result holds one instance.
        results = client.search_calendar(
            calendar,
            event=True,
            start=local_start,
            end=local_end,
            expand=True,
            server_expand=True,
        )
        for resource in results:
            fetched += 1
            component = resource.get_icalendar_component()
            if component.get("RRULE") is not None and component.get("RECURRENCE-ID") is None:
                unexpanded += 1
            parsed = _parse(component, name, tz)
            if parsed is None or not (parsed.start < end and parsed.end > start):
                skipped += 1
                continue
            events[parsed.key] = parsed
    if unexpanded:
        logger.warning(
            "caldav: %d unexpanded recurring master(s) received (server ignored expand); "
            "only their first instance is synced",
            unexpanded,
        )
    return [n for n, _ in selected], events, fetched, skipped


def _days(rows: Iterable[tuple[datetime, datetime]], tz: ZoneInfo) -> set[date]:
    # Multi-day events are attributed to their start day only, consistent with
    # app.analytics.summary (events bucketed by start).
    return {local_day(s, tz) for s, _ in rows}


def sync_calendars(
    session: Session, client_factory: Callable[[], DAVClient], now: datetime
) -> SyncResult:
    """Sync events of today-60 .. today+14 (local days) from ``CALDAV_CALENDARS`` (empty = all).

    Upsert over (uid, recurrence_id) (ADR 0002); events of the synced calendars that
    overlap the window but were not returned anymore are deleted. Afterwards
    ``recompute_days`` runs for the touched days. All calendars are fetched before
    the database is changed, so a failing server leaves the table untouched.
    Flushes, does not commit.
    """
    settings = get_settings()
    tz = ZoneInfo(settings.timezone)
    start, end = window(now, tz)
    wanted = parse_csv(settings.caldav_calendars)

    with client_factory() as client:
        names, events, fetched, skipped = _fetch(client, wanted, start, end, tz)

    result = SyncResult(calendars=len(names), fetched=fetched, skipped=skipped)
    touched: set[date] = set()

    existing: dict[tuple[str, str], CalendarEvent] = {}
    uids = sorted({uid for uid, _ in events})
    for i in range(0, len(uids), 500):
        for row in session.scalars(
            select(CalendarEvent).where(CalendarEvent.uid.in_(uids[i : i + 500]))
        ):
            existing[(row.uid, row.recurrence_id)] = row

    for key, ev in events.items():
        found = existing.get(key)
        if found is None:
            session.add(
                CalendarEvent(
                    uid=ev.uid,
                    recurrence_id=ev.recurrence_id,
                    calendar=ev.calendar,
                    title=ev.title,
                    start=ev.start,
                    end=ev.end,
                    all_day=ev.all_day,
                )
            )
            result.inserted += 1
            touched |= _days([(ev.start, ev.end)], tz)
            continue
        row = found
        new = (ev.calendar, ev.title, ev.start, ev.end, ev.all_day)
        if (row.calendar, row.title, row.start, row.end, row.all_day) == new:
            result.unchanged += 1
            continue
        touched |= _days([(row.start, row.end), (ev.start, ev.end)], tz)
        row.calendar, row.title, row.start, row.end, row.all_day = new
        result.updated += 1

    if names:
        stale = session.scalars(
            select(CalendarEvent).where(
                CalendarEvent.calendar.in_(names),
                CalendarEvent.start < end,
                CalendarEvent.end > start,
            )
        ).all()
        returned = {ev.calendar for ev in events.values()}
        in_db: dict[str, int] = {}
        for row in stale:
            in_db[row.calendar] = in_db.get(row.calendar, 0) + 1
        guarded = {c for c, n in in_db.items() if c not in returned and n >= _EMPTY_GUARD_MIN_ROWS}
        if guarded:
            logger.warning(
                "caldav: server returned 0 events for %d calendar(s) holding >= %d stored "
                "events in the window; deletion skipped",
                len(guarded),
                _EMPTY_GUARD_MIN_ROWS,
            )
        for row in stale:
            if (row.uid, row.recurrence_id) in events or row.calendar in guarded:
                continue
            touched |= _days([(row.start, row.end)], tz)
            session.delete(row)
            result.deleted += 1

    session.flush()
    if touched:
        result.recomputed_days = recompute_days(session, touched, now)
    logger.info(
        "caldav sync: calendars=%d fetched=%d inserted=%d updated=%d deleted=%d skipped=%d",
        result.calendars,
        result.fetched,
        result.inserted,
        result.updated,
        result.deleted,
        result.skipped,
    )
    return result
