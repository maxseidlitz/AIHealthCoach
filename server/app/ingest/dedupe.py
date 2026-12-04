"""HAE <-> iOS overlap rules (brief §7.2, ADR 0006): iOS rows win, superseded HAE rows are deleted.

Both sources deliver the same HealthKit data, but HAE aggregates (steps/energy as time buckets,
sleep as one session per night), so values are not comparable. A HAE row is therefore
superseded when an iOS row of the same kind overlaps it in time:

- samples: same ``metric``, intervals overlap with a tolerance of 60 s (HAE points have
  ``start == end``);
- sleep sessions: overlap > 50 % of the shorter session;
- workouts: same ``type`` (case-insensitive) and start within 5 min.

Used by ``hae.py`` (HAE rows overlapping stored iOS rows are not written) and ``ios.py``
(stored HAE rows overlapping the incoming iOS rows are deleted and their days recomputed).
Only counts are logged, never values.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.analytics.timeutil import local_day
from app.config import get_settings
from app.db.base import Base
from app.db.models import Sample, SleepSession, Workout

HAE_SOURCE = "hae"
IOS_SOURCE = "ios"

SAMPLE_TOLERANCE = timedelta(seconds=60)
SLEEP_MIN_OVERLAP = 0.5  # fraction of the shorter session
WORKOUT_START_TOLERANCE = timedelta(minutes=5)
# Upper bound of an iOS sleep interval (enforced by ios.py); keep in sync with MAX_SLEEP_SPAN there.
MAX_SLEEP_SPAN = timedelta(hours=24)
_CHUNK = 500

Interval = tuple[datetime, datetime]


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


class IntervalIndex:
    """Sorted intervals with prefix-max of ``end``: O(log n) overlap queries."""

    def __init__(self, intervals: Iterable[Interval]) -> None:
        items = sorted(intervals)
        self._starts = [s for s, _ in items]
        self._max_end: list[datetime] = []
        for _, end in items:
            self._max_end.append(end if not self._max_end else max(self._max_end[-1], end))

    def overlaps(self, start: datetime, end: datetime, tol: timedelta = SAMPLE_TOLERANCE) -> bool:
        """Does any stored ``[a, b]`` satisfy ``a <= end + tol`` and ``b >= start - tol``?"""
        idx = bisect_right(self._starts, end + tol)
        return idx > 0 and self._max_end[idx - 1] >= start - tol


def sleep_overlaps(a: Interval, b: Interval) -> bool:
    """Overlap longer than 50 % of the shorter session (zero-length: contained in the other)."""
    overlap = (min(a[1], b[1]) - max(a[0], b[0])).total_seconds()
    shorter = min((a[1] - a[0]).total_seconds(), (b[1] - b[0]).total_seconds())
    if shorter <= 0:
        return overlap >= 0
    return overlap > SLEEP_MIN_OVERLAP * shorter


class SleepIndex:
    """Sleep intervals sorted by start. Every indexed interval is at most ``max_span`` long, so
    candidates for ``[s, e]`` start within ``[s - max_span, e]`` (bisect, no full scan)."""

    def __init__(self, intervals: Iterable[Interval], max_span: timedelta) -> None:
        self._items = sorted(intervals)
        self._starts = [s for s, _ in self._items]
        self._span = max_span

    def overlaps(self, interval: Interval) -> bool:
        left = bisect_left(self._starts, interval[0] - self._span)
        right = bisect_right(self._starts, interval[1])
        return any(sleep_overlaps(interval, other) for other in self._items[left:right])


def workouts_match(a_type: str, a_start: datetime, b_type: str, b_start: datetime) -> bool:
    return (
        a_type.casefold() == b_type.casefold() and abs(a_start - b_start) <= WORKOUT_START_TOLERANCE
    )


def _bounds(rows: Sequence[dict[str, Any]], tol: timedelta) -> tuple[datetime, datetime]:
    return (
        min(r["start"] for r in rows) - tol,
        max(r["end"] for r in rows) + tol,
    )


def _sample_intervals(
    session: Session, source: str, metrics: set[str], lo: datetime, hi: datetime
) -> list[tuple[int, str, datetime, datetime]]:
    stmt = select(Sample.id, Sample.metric, Sample.start, Sample.end).where(
        Sample.source == source,
        Sample.metric.in_(sorted(metrics)),
        Sample.start <= hi,
        Sample.end >= lo,
    )
    return [(i, m, _aware(s), _aware(e)) for i, m, s, e in session.execute(stmt)]


def _sleep_intervals(
    session: Session, source: str, lo: datetime, hi: datetime
) -> list[tuple[int, datetime, datetime]]:
    stmt = select(SleepSession.id, SleepSession.start, SleepSession.end).where(
        SleepSession.source == source, SleepSession.start <= hi, SleepSession.end >= lo
    )
    return [(i, _aware(s), _aware(e)) for i, s, e in session.execute(stmt)]


def _workout_rows(
    session: Session, source: str, lo: datetime, hi: datetime
) -> list[tuple[int, str, datetime]]:
    stmt = select(Workout.id, Workout.type, Workout.start).where(
        Workout.source == source, Workout.start >= lo, Workout.start <= hi
    )
    return [(i, t, _aware(s)) for i, t, s in session.execute(stmt)]


@dataclass
class Superseded:
    """Ids of HAE rows superseded by iOS rows."""

    samples: list[int]
    sleeps: list[int]
    workouts: list[int]

    @property
    def count(self) -> int:
        return len(self.samples) + len(self.sleeps) + len(self.workouts)


def drop_superseded_rows(
    session: Session,
    samples: Sequence[dict[str, Any]],
    sleeps: Sequence[dict[str, Any]],
    workouts: Sequence[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], int]:
    """HAE import: drop incoming HAE rows that overlap a stored iOS row.

    Returns the remaining rows and the number of dropped rows.
    """
    kept_samples = list(samples)
    kept_sleeps = list(sleeps)
    kept_workouts = list(workouts)

    if samples:
        lo, hi = _bounds(samples, SAMPLE_TOLERANCE)
        by_metric: dict[str, list[Interval]] = defaultdict(list)
        for _, metric, s, e in _sample_intervals(
            session, IOS_SOURCE, {r["metric"] for r in samples}, lo, hi
        ):
            by_metric[metric].append((s, e))
        indexes = {m: IntervalIndex(v) for m, v in by_metric.items()}
        kept_samples = [
            r
            for r in samples
            if r["metric"] not in indexes or not indexes[r["metric"]].overlaps(r["start"], r["end"])
        ]

    if sleeps:
        lo, hi = _bounds(sleeps, timedelta(0))
        stored_index = SleepIndex(
            ((s, e) for _, s, e in _sleep_intervals(session, IOS_SOURCE, lo, hi)),
            MAX_SLEEP_SPAN,
        )
        kept_sleeps = [r for r in sleeps if not stored_index.overlaps((r["start"], r["end"]))]

    if workouts:
        lo = min(r["start"] for r in workouts) - WORKOUT_START_TOLERANCE
        hi = max(r["start"] for r in workouts) + WORKOUT_START_TOLERANCE
        ios_workouts = _workout_rows(session, IOS_SOURCE, lo, hi)
        kept_workouts = [
            r
            for r in workouts
            if not any(workouts_match(r["type"], r["start"], t, s) for _, t, s in ios_workouts)
        ]

    dropped = (
        len(samples)
        - len(kept_samples)
        + len(sleeps)
        - len(kept_sleeps)
        + len(workouts)
        - len(kept_workouts)
    )
    return kept_samples, kept_sleeps, kept_workouts, dropped


def find_superseded_hae_rows(
    session: Session,
    samples: Sequence[dict[str, Any]],
    sleeps: Sequence[dict[str, Any]],
    workouts: Sequence[dict[str, Any]],
) -> tuple[Superseded, set[date]]:
    """iOS import: stored HAE rows overlapping the incoming iOS rows, plus their local days.

    Day attribution as in ``app.analytics.summary``: samples/workouts by start, sleep by end.
    """
    tz = ZoneInfo(get_settings().timezone)
    days: set[date] = set()
    sample_ids: list[int] = []
    sleep_ids: list[int] = []
    workout_ids: list[int] = []

    if samples:
        lo, hi = _bounds(samples, SAMPLE_TOLERANCE)
        by_metric: dict[str, list[Interval]] = defaultdict(list)
        for r in samples:
            by_metric[r["metric"]].append((r["start"], r["end"]))
        indexes = {m: IntervalIndex(v) for m, v in by_metric.items()}
        for sid, metric, s, e in _sample_intervals(session, HAE_SOURCE, set(indexes), lo, hi):
            if indexes[metric].overlaps(s, e):
                sample_ids.append(sid)
                days.add(local_day(s, tz))

    if sleeps:
        lo, hi = _bounds(sleeps, timedelta(0))
        incoming = SleepIndex(((r["start"], r["end"]) for r in sleeps), MAX_SLEEP_SPAN)
        for sid, s, e in _sleep_intervals(session, HAE_SOURCE, lo, hi):
            if incoming.overlaps((s, e)):
                sleep_ids.append(sid)
                days.add(local_day(e, tz))

    if workouts:
        lo = min(r["start"] for r in workouts) - WORKOUT_START_TOLERANCE
        hi = max(r["start"] for r in workouts) + WORKOUT_START_TOLERANCE
        starts = sorted((r["start"], r["type"]) for r in workouts)
        keys = [s for s, _ in starts]
        for wid, wtype, ws in _workout_rows(session, HAE_SOURCE, lo, hi):
            left = bisect_left(keys, ws - WORKOUT_START_TOLERANCE)
            right = bisect_right(keys, ws + WORKOUT_START_TOLERANCE)
            if any(workouts_match(wtype, ws, t, s) for s, t in starts[left:right]):
                workout_ids.append(wid)
                days.add(local_day(ws, tz))

    return Superseded(sample_ids, sleep_ids, workout_ids), days


def _delete_ids(session: Session, model: type[Base], ids: Sequence[int]) -> None:
    column = model.__table__.c["id"]
    for i in range(0, len(ids), _CHUNK):
        session.execute(
            delete(model)
            .where(column.in_(ids[i : i + _CHUNK]))
            .execution_options(synchronize_session=False)
        )


def delete_superseded_hae_rows(
    session: Session,
    samples: Sequence[dict[str, Any]],
    sleeps: Sequence[dict[str, Any]],
    workouts: Sequence[dict[str, Any]],
) -> tuple[int, set[date]]:
    """Delete stored HAE rows superseded by the given iOS rows; return (count, touched days)."""
    superseded, days = find_superseded_hae_rows(session, samples, sleeps, workouts)
    _delete_ids(session, Sample, superseded.samples)
    _delete_ids(session, SleepSession, superseded.sleeps)
    _delete_ids(session, Workout, superseded.workouts)
    return superseded.count, days
