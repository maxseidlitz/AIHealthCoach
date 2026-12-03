"""Local-day helpers. All day boundaries are evaluated in the configured time zone."""

from collections.abc import Iterable
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo


def _require_aware(ts: datetime) -> None:
    if ts.tzinfo is None or ts.utcoffset() is None:
        raise ValueError("timezone-aware datetime required")


def local_day(ts: datetime, tz: ZoneInfo) -> date:
    """Calendar date of ``ts`` in ``tz``. ``ts`` must be timezone-aware."""
    _require_aware(ts)
    return ts.astimezone(tz).date()


def day_bounds(d: date, tz: ZoneInfo) -> tuple[datetime, datetime]:
    """UTC interval ``[start, end)`` of local day ``d``.

    DST-correct: days with a clock change are 23 or 25 hours long. Local midnight
    never falls into a gap/fold in Europe/Berlin; for other zones ``fold=0`` is used.
    """
    start = datetime.combine(d, time.min, tzinfo=tz).astimezone(UTC)
    end = datetime.combine(d + timedelta(days=1), time.min, tzinfo=tz).astimezone(UTC)
    return start, end


def merged_hours(
    intervals: Iterable[tuple[datetime, datetime]], start: datetime, end: datetime
) -> float:
    """Length in hours of the union of ``intervals`` clipped to ``[start, end)``.

    Overlapping or touching intervals are merged. Empty or inverted intervals are
    ignored. The result is not rounded.
    """
    clipped: list[tuple[datetime, datetime]] = []
    for s, e in intervals:
        cs = max(s, start)
        ce = min(e, end)
        if ce > cs:
            clipped.append((cs, ce))
    clipped.sort()

    total = timedelta(0)
    cur_s: datetime | None = None
    cur_e: datetime | None = None
    for s, e in clipped:
        if cur_s is None or cur_e is None:
            cur_s, cur_e = s, e
        elif s <= cur_e:
            cur_e = max(cur_e, e)
        else:
            total += cur_e - cur_s
            cur_s, cur_e = s, e
    if cur_s is not None and cur_e is not None:
        total += cur_e - cur_s
    return total.total_seconds() / 3600.0
