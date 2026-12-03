"""Database layer of the analytics: raw rows → daily values → ``daily_summary`` upsert.

Definitions of every daily value: docs/loop/m1-plan.md ("Tageswerte"). All day
boundaries are local days in ``settings.timezone``; rows are loaded once per
date range and grouped in Python instead of issuing one query per day.
"""

from __future__ import annotations

import statistics
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.analytics.baselines import BASELINE_WINDOW_DAYS, baseline
from app.analytics.readiness import readiness
from app.analytics.timeutil import day_bounds, local_day, merged_hours
from app.config import get_settings, parse_csv
from app.db.models import (
    CalendarEvent,
    Checkin,
    DailySummary,
    Sample,
    SleepSession,
    Workout,
)

HRV_MORNING_END = time(10, 0)
# Hard bound for recompute ranges: an ancient timestamp (e.g. a bogus 1970 sample)
# must not trigger a recompute over decades.
MAX_RECOMPUTE_DAYS = 730
# Sample metrics the analytics read; filtering on them lets queries use
# ix_samples_metric_start.
ANALYTICS_METRICS: tuple[str, ...] = ("hrv", "resting_hr", "steps")

# Columns written by ``compute_day`` (``readiness`` is derived afterwards).
VALUE_FIELDS: tuple[str, ...] = (
    "sleep_h",
    "hrv_ms",
    "rhr",
    "steps",
    "cal_h",
    "meetings",
    "work_h",
    "workout_min",
    "stress",
    "energy",
)


@dataclass
class _RangeData:
    """Rows of one UTC range, grouped by local day."""

    hrv: dict[date, list[tuple[datetime, float]]] = field(default_factory=lambda: defaultdict(list))
    rhr: dict[date, list[float]] = field(default_factory=lambda: defaultdict(list))
    steps: dict[date, list[float]] = field(default_factory=lambda: defaultdict(list))
    sleep: dict[date, list[tuple[datetime, float]]] = field(
        default_factory=lambda: defaultdict(list)
    )
    workouts: dict[date, list[float]] = field(default_factory=lambda: defaultdict(list))
    checkins: dict[date, list[tuple[int, int]]] = field(default_factory=lambda: defaultdict(list))
    # Non-all-day events per touched local day: (start, end, calendar). An event
    # spanning midnight is listed under every day it overlaps.
    events: dict[date, list[tuple[datetime, datetime, str]]] = field(
        default_factory=lambda: defaultdict(list)
    )


def _load(session: Session, first: date, last: date, tz: ZoneInfo) -> _RangeData:
    start, _ = day_bounds(first, tz)
    _, end = day_bounds(last, tz)
    data = _RangeData()

    sample_rows = session.execute(
        select(Sample.metric, Sample.start, Sample.value).where(
            Sample.metric.in_(ANALYTICS_METRICS),
            Sample.start >= start,
            Sample.start < end,
        )
    ).all()
    for metric, ts, value in sample_rows:
        d = local_day(ts, tz)
        if metric == "hrv":
            data.hrv[d].append((ts, value))
        elif metric == "resting_hr":
            data.rhr[d].append(value)
        else:
            data.steps[d].append(value)

    for ts, asleep in session.execute(
        select(SleepSession.end, SleepSession.asleep_min).where(
            SleepSession.end >= start, SleepSession.end < end
        )
    ).all():
        data.sleep[local_day(ts, tz)].append((ts, asleep))

    for ts, minutes in session.execute(
        select(Workout.start, Workout.duration_min).where(
            Workout.start >= start, Workout.start < end
        )
    ).all():
        data.workouts[local_day(ts, tz)].append(minutes)

    for ts, stress, energy in session.execute(
        select(Checkin.at, Checkin.stress, Checkin.energy).where(
            Checkin.at >= start, Checkin.at < end
        )
    ).all():
        data.checkins[local_day(ts, tz)].append((stress, energy))

    for s, e, cal in session.execute(
        select(CalendarEvent.start, CalendarEvent.end, CalendarEvent.calendar).where(
            CalendarEvent.all_day.is_(False),
            CalendarEvent.start < end,
            CalendarEvent.end > start,
        )
    ).all():
        _bucket_event(data, (s, e, cal), first, last, tz)
    return data


def _bucket_event(
    data: _RangeData,
    event: tuple[datetime, datetime, str],
    first: date,
    last: date,
    tz: ZoneInfo,
) -> None:
    """Add ``event`` to every local day in ``[first, last]`` it overlaps."""
    s, e, _ = event
    day = max(first, local_day(s, tz))
    # ``e`` is exclusive: an event ending exactly at midnight does not touch the next day.
    until = min(last, local_day(e - timedelta(microseconds=1), tz))
    while day <= until:
        day_start, day_end = day_bounds(day, tz)
        if s < day_end and e > day_start:
            data.events[day].append(event)
        day += timedelta(days=1)


def _hrv_for_day(data: _RangeData, day: date, tz: ZoneInfo) -> float | None:
    samples = data.hrv.get(day, [])
    day_start, _ = day_bounds(day, tz)
    morning_end = datetime.combine(day, HRV_MORNING_END, tzinfo=tz)
    morning = [v for ts, v in samples if day_start <= ts < morning_end]
    if morning:
        return round(statistics.median(morning), 1)
    sleeps = data.sleep.get(day, [])
    if not sleeps:
        return None
    # Main sleep = longest session (asleep minutes) ending on ``day``; an afternoon
    # nap must not shift the wake-up time. Ties → the later end.
    wake, _ = max(sleeps, key=lambda s: (s[1], s[0]))
    after = sorted((ts, v) for ts, v in samples if ts >= wake)
    return round(after[0][1], 1) if after else None


def _day_values(
    data: _RangeData, day: date, tz: ZoneInfo, work_calendars: Sequence[str]
) -> dict[str, Any]:
    start, end = day_bounds(day, tz)
    sleep = data.sleep.get(day, [])
    rhr = data.rhr.get(day, [])
    steps = data.steps.get(day, [])
    workouts = data.workouts.get(day, [])
    checkins = data.checkins.get(day, [])
    overlapping = data.events.get(day, [])
    work = set(work_calendars)
    return {
        "sleep_h": round(sum(a for _, a in sleep) / 60, 2) if sleep else None,
        "hrv_ms": _hrv_for_day(data, day, tz),
        "rhr": round(sum(rhr) / len(rhr), 1) if rhr else None,
        "steps": round(sum(steps)) if steps else None,
        "cal_h": round(merged_hours(((s, e) for s, e, _ in overlapping), start, end), 2),
        "meetings": len(overlapping),
        "work_h": round(
            merged_hours(((s, e) for s, e, cal in overlapping if cal in work), start, end), 2
        ),
        "workout_min": float(sum(workouts)),
        "stress": round(sum(c[0] for c in checkins) / len(checkins), 1) if checkins else None,
        "energy": round(sum(c[1] for c in checkins) / len(checkins), 1) if checkins else None,
    }


def compute_day(
    session: Session, day: date, tz: ZoneInfo, work_calendars: Sequence[str]
) -> dict[str, Any]:
    """Daily values of local ``day`` (all ``VALUE_FIELDS``, without ``readiness``)."""
    return _day_values(_load(session, day, day, tz), day, tz, work_calendars)


def _range_days(first: date, last: date) -> list[date]:
    return [first + timedelta(days=i) for i in range((last - first).days + 1)]


def _recompute_range(session: Session, first: date, last: date, now: datetime) -> int:
    settings = get_settings()
    tz = ZoneInfo(settings.timezone)
    work = parse_csv(settings.work_calendars)
    data = _load(session, first, last, tz)

    window_start = first - timedelta(days=BASELINE_WINDOW_DAYS)
    existing = {
        row.date: row
        for row in session.scalars(
            select(DailySummary).where(DailySummary.date >= window_start, DailySummary.date <= last)
        )
    }
    hrv: dict[date, float | None] = {d: r.hrv_ms for d, r in existing.items() if d < first}
    rhr: dict[date, float | None] = {d: r.rhr for d, r in existing.items() if d < first}

    written = 0
    for day in _range_days(first, last):
        values = _day_values(data, day, tz, work)
        values["readiness"] = readiness(
            values["hrv_ms"],
            baseline(hrv, day),
            values["sleep_h"],
            values["rhr"],
            baseline(rhr, day),
            values["cal_h"],
        )
        hrv[day] = values["hrv_ms"]
        rhr[day] = values["rhr"]
        row = existing.get(day)
        if row is None:
            row = DailySummary(date=day)
            session.add(row)
        for name, value in values.items():
            setattr(row, name, value)
        row.computed_at = now
        written += 1
    session.flush()
    return written


def recompute_days(session: Session, days: Iterable[date], now: datetime) -> int:
    """Recompute ``days`` and every following day up to today (local day of ``now``).

    Later days depend on earlier ones through baselines and readiness, so the
    whole range ``[min(days), today]`` is rewritten in ascending order. Days after
    today are ignored; the first day is clamped to ``today - MAX_RECOMPUTE_DAYS``.
    Idempotent; returns the number of written days. Flushes, does not commit.
    """
    tz = ZoneInfo(get_settings().timezone)
    today = local_day(now, tz)
    relevant = [d for d in days if d <= today]
    if not relevant:
        return 0
    first = max(min(relevant), today - timedelta(days=MAX_RECOMPUTE_DAYS))
    return _recompute_range(session, first, today, now)


def recompute_all(session: Session, now: datetime) -> int:
    """Recompute every day from the earliest data day up to today. Empty DB → 0.

    The range is bounded by ``MAX_RECOMPUTE_DAYS`` (see ``recompute_days``).
    """
    tz = ZoneInfo(get_settings().timezone)
    firsts = [
        session.execute(
            select(func.min(Sample.start)).where(Sample.metric.in_(ANALYTICS_METRICS))
        ).scalar_one_or_none()
    ]
    firsts += [
        session.execute(select(func.min(col))).scalar_one_or_none()
        for col in (
            SleepSession.end,
            Workout.start,
            Checkin.at,
            CalendarEvent.start,
        )
    ]
    days = [local_day(ts, tz) for ts in firsts if ts is not None]
    if not days:
        return 0
    return recompute_days(session, [min(days)], now)
