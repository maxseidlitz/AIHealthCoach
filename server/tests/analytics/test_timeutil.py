"""Time helpers (plan M1 "Festgelegte Schnittstellen", brief §6: UTC stored, Europe/Berlin days).

Expected values derived by hand from the Berlin offsets: CET = UTC+1, CEST = UTC+2;
2026-03-29 02:00 CET -> 03:00 CEST (23 h day), 2026-10-25 03:00 CEST -> 02:00 CET (25 h day).
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.analytics.timeutil import day_bounds, local_day, merged_hours

BERLIN = ZoneInfo("Europe/Berlin")


def utc(y: int, mo: int, d: int, h: int = 0, mi: int = 0) -> datetime:
    return datetime(y, mo, d, h, mi, tzinfo=UTC)


# --- local_day -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("ts", "expected"),
    [
        # Winter (UTC+1): 22:59 UTC = 23:59 local, 23:00 UTC = 00:00 next day.
        (utc(2026, 12, 2, 22, 59), date(2026, 12, 2)),
        (utc(2026, 12, 2, 23, 0), date(2026, 12, 3)),
        (utc(2026, 12, 2, 23, 30), date(2026, 12, 3)),
        # Summer (UTC+2): 21:59 UTC = 23:59 local, 22:00 UTC = 00:00 next day.
        (utc(2026, 7, 1, 21, 59), date(2026, 7, 1)),
        (utc(2026, 7, 1, 22, 0), date(2026, 7, 2)),
        # New year across the UTC date line.
        (utc(2026, 12, 31, 23, 0), date(2027, 1, 1)),
    ],
)
def test_local_day_uses_local_midnight(ts: datetime, expected: date) -> None:
    assert local_day(ts, BERLIN) == expected


def test_local_day_accepts_non_utc_aware_input() -> None:
    ts = datetime(2026, 12, 3, 0, 30, tzinfo=BERLIN)
    assert local_day(ts, BERLIN) == date(2026, 12, 3)


def test_local_day_dst_switch_days() -> None:
    # 2026-03-29 01:30 UTC = 03:30 CEST, still 29th.
    assert local_day(utc(2026, 3, 29, 1, 30), BERLIN) == date(2026, 3, 29)
    # 2026-03-29 22:00 UTC = 00:00 CEST on the 30th.
    assert local_day(utc(2026, 3, 29, 22, 0), BERLIN) == date(2026, 3, 30)
    # 2026-10-25 22:59 UTC = 23:59 CET, still 25th; 23:00 UTC = 26th.
    assert local_day(utc(2026, 10, 25, 22, 59), BERLIN) == date(2026, 10, 25)
    assert local_day(utc(2026, 10, 25, 23, 0), BERLIN) == date(2026, 10, 26)


# --- day_bounds ------------------------------------------------------------------------


def _assert_utc(value: datetime) -> None:
    assert value.tzinfo is not None
    assert value.utcoffset() == timedelta(0)


def test_day_bounds_regular_winter_day() -> None:
    start, end = day_bounds(date(2026, 12, 3), BERLIN)
    _assert_utc(start)
    _assert_utc(end)
    assert start == utc(2026, 12, 2, 23)
    assert end == utc(2026, 12, 3, 23)


def test_day_bounds_regular_summer_day() -> None:
    start, end = day_bounds(date(2026, 7, 1), BERLIN)
    assert start == utc(2026, 6, 30, 22)
    assert end == utc(2026, 7, 1, 22)


def test_day_bounds_spring_forward_is_23_hours() -> None:
    start, end = day_bounds(date(2026, 3, 29), BERLIN)
    _assert_utc(start)
    _assert_utc(end)
    assert start == utc(2026, 3, 28, 23)
    assert end == utc(2026, 3, 29, 22)
    assert end - start == timedelta(hours=23)


def test_day_bounds_fall_back_is_25_hours() -> None:
    start, end = day_bounds(date(2026, 10, 25), BERLIN)
    _assert_utc(start)
    _assert_utc(end)
    assert start == utc(2026, 10, 24, 22)
    assert end == utc(2026, 10, 25, 23)
    assert end - start == timedelta(hours=25)


def test_day_bounds_are_contiguous_across_dst() -> None:
    d = date(2026, 3, 27)
    for _ in range(5):
        _, end = day_bounds(d, BERLIN)
        nxt, _ = day_bounds(d + timedelta(days=1), BERLIN)
        assert end == nxt
        d += timedelta(days=1)


def test_day_bounds_roundtrip_with_local_day() -> None:
    for d in (date(2026, 3, 29), date(2026, 10, 25), date(2026, 12, 3)):
        start, end = day_bounds(d, BERLIN)
        assert local_day(start, BERLIN) == d
        assert local_day(end - timedelta(microseconds=1), BERLIN) == d
        assert local_day(end, BERLIN) == d + timedelta(days=1)


# --- merged_hours ----------------------------------------------------------------------

DAY_START = utc(2026, 12, 2, 23)  # 2026-12-03 00:00 Berlin
DAY_END = utc(2026, 12, 3, 23)  # 2026-12-04 00:00 Berlin


def local(h: int, m: int = 0, day_offset: int = 0) -> datetime:
    """2026-12-03 h:m Berlin (+day_offset) as UTC."""
    return DAY_START + timedelta(days=day_offset, hours=h, minutes=m)


def test_merged_hours_empty() -> None:
    assert merged_hours([], DAY_START, DAY_END) == 0.0


def test_merged_hours_single() -> None:
    assert merged_hours([(local(9), local(10, 30))], DAY_START, DAY_END) == pytest.approx(1.5)


def test_merged_hours_overlap_is_counted_once() -> None:
    # 09-11 and 10-12 -> 09-12 = 3 h
    got = merged_hours([(local(9), local(11)), (local(10), local(12))], DAY_START, DAY_END)
    assert got == pytest.approx(3.0)


def test_merged_hours_nested() -> None:
    # 09-17 contains 10-11 -> 8 h
    got = merged_hours([(local(9), local(17)), (local(10), local(11))], DAY_START, DAY_END)
    assert got == pytest.approx(8.0)


def test_merged_hours_touching_intervals() -> None:
    got = merged_hours([(local(9), local(10)), (local(10), local(11))], DAY_START, DAY_END)
    assert got == pytest.approx(2.0)


def test_merged_hours_unsorted_input_and_generator() -> None:
    intervals = [(local(14), local(15)), (local(9), local(10)), (local(9, 30), local(11))]
    got = merged_hours((iv for iv in intervals), DAY_START, DAY_END)
    # 09-11 (2 h) + 14-15 (1 h)
    assert got == pytest.approx(3.0)


def test_merged_hours_clipped_to_window() -> None:
    # Previous day 22:00 -> 02:00: only 00:00-02:00 counts.
    before = (local(22, day_offset=-1), local(2))
    # 23:00 -> next day 03:00: only 23:00-24:00 counts.
    after = (local(23), local(3, day_offset=1))
    assert merged_hours([before], DAY_START, DAY_END) == pytest.approx(2.0)
    assert merged_hours([after], DAY_START, DAY_END) == pytest.approx(1.0)
    assert merged_hours([before, after], DAY_START, DAY_END) == pytest.approx(3.0)


def test_merged_hours_outside_window_is_zero() -> None:
    iv = [(local(9, day_offset=1), local(10, day_offset=1)), (local(9, day_offset=-1), local(10))]
    # Second one is 9:00 yesterday -> 10:00 today: clipped to 00:00-10:00 = 10 h.
    assert merged_hours(iv[:1], DAY_START, DAY_END) == 0.0
    assert merged_hours(iv[1:], DAY_START, DAY_END) == pytest.approx(10.0)


def test_merged_hours_interval_ending_at_window_start_is_zero() -> None:
    assert merged_hours([(local(20, day_offset=-1), DAY_START)], DAY_START, DAY_END) == 0.0


def test_merged_hours_whole_day_and_dst_day() -> None:
    assert merged_hours([(DAY_START, DAY_END)], DAY_START, DAY_END) == pytest.approx(24.0)
    # 2026-03-29 00:00-05:00 Berlin is only 4 real hours (02:00 -> 03:00 skipped).
    start, end = utc(2026, 3, 28, 23), utc(2026, 3, 29, 22)
    ev = (start, datetime(2026, 3, 29, 5, tzinfo=BERLIN).astimezone(UTC))
    assert merged_hours([ev], start, end) == pytest.approx(4.0)
    assert merged_hours([(start, end)], start, end) == pytest.approx(23.0)
