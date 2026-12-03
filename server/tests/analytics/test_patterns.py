"""Patterns (brief §8, plan M1 B3/B6): HRV streak, sleep debt, load effect, preview load.

Expected values derived by hand from the plan's "Definitionen" section.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.analytics.patterns import (
    LoadEffect,
    Preview,
    hrv_streak,
    load_effect,
    preview_load,
    sleep_debt,
)

BERLIN = ZoneInfo("Europe/Berlin")
T = date(2026, 12, 3)

Series = dict[date, float | None]


def ago(n: int) -> date:
    return T - timedelta(days=n)


# --- hrv_streak ------------------------------------------------------------------------


def _streak_series(low_days: int, *, today_value: float | None = 40.0) -> Series:
    """T-30..T-1 at 50 ms, the most recent ``low_days`` of them at 40 ms; T = today_value.

    Baseline(T) lies between 40 and 50 and is >= 49 for low_days <= 3, so 40 is always
    below baseline - 3 and 50 never is.
    """
    s: Series = {ago(k): (40.0 if k <= low_days else 50.0) for k in range(1, 31)}
    if today_value is not None:
        s[T] = today_value
    return s


def test_hrv_streak_counts_today_and_previous_days() -> None:
    # T-30..T-4 = 50 (27x), T-3..T-1 = 40 -> baseline (1350+120)/30 = 49, threshold 46.
    # T, T-1, T-2, T-3 below -> 4
    assert hrv_streak(_streak_series(3), T) == 4


def test_hrv_streak_three() -> None:
    assert hrv_streak(_streak_series(2), T) == 3


def test_hrv_streak_today_not_low_is_zero() -> None:
    assert hrv_streak(_streak_series(3, today_value=50.0), T) == 0


def test_hrv_streak_today_missing_starts_yesterday() -> None:
    assert hrv_streak(_streak_series(3, today_value=None), T) == 3


def test_hrv_streak_today_none_value_starts_yesterday() -> None:
    s = _streak_series(3, today_value=None)
    s[T] = None
    assert hrv_streak(s, T) == 3


def test_hrv_streak_broken_by_missing_day() -> None:
    s = _streak_series(3)
    del s[ago(2)]  # T, T-1 low, T-2 missing, T-3 low
    assert hrv_streak(s, T) == 2


def test_hrv_streak_broken_by_none_day() -> None:
    s = _streak_series(3)
    s[ago(1)] = None
    assert hrv_streak(s, T) == 1


def test_hrv_streak_exactly_baseline_minus_3_does_not_count() -> None:
    # Window all 50 -> baseline 50, threshold 47. T = 47 is not < 47.
    s: Series = {ago(k): 50.0 for k in range(1, 31)}
    s[T] = 47.0
    assert hrv_streak(s, T) == 0
    s[T] = 46.9
    assert hrv_streak(s, T) == 1


def test_hrv_streak_without_baseline_is_zero() -> None:
    # Only 9 days in the window -> no baseline -> 0, despite very low values.
    s: Series = {ago(k): 10.0 for k in range(1, 10)}
    s[T] = 10.0
    assert hrv_streak(s, T) == 0


def test_hrv_streak_empty() -> None:
    assert hrv_streak({}, T) == 0


def test_hrv_streak_uses_todays_baseline_for_all_days() -> None:
    # Baseline(T) from T-30..T-1: 20 x 60 + 10 x 45 -> (1200+450)/30 = 55, threshold 52.
    # T-10..T-1 = 45 and T = 45 -> all 11 below today's threshold.
    s: Series = {ago(k): (45.0 if k <= 10 else 60.0) for k in range(1, 31)}
    s[T] = 45.0
    assert hrv_streak(s, T) == 11


def test_hrv_streak_capped_by_max_days() -> None:
    s = _streak_series(3)  # uncapped streak = 4
    assert hrv_streak(s, T) == 4
    assert hrv_streak(s, T, max_days=2) == 2
    assert hrv_streak(s, T, max_days=10) == 4


# --- sleep_debt ------------------------------------------------------------------------


def test_sleep_debt_hand_example() -> None:
    s: Series = {
        T: 6.5,  # 1.0
        ago(1): 7.5,  # 0 (exactly 7.5)
        ago(2): 8.0,  # 0 (above)
        ago(3): 5.0,  # 2.5
        ago(4): None,  # 0
        # ago(5) missing -> 0
        ago(6): 7.0,  # 0.5
        ago(7): 3.0,  # outside window
        T + timedelta(days=1): 2.0,  # future, outside window
    }
    assert sleep_debt(s, T) == pytest.approx(4.0)


def test_sleep_debt_empty() -> None:
    assert sleep_debt({}, T) == 0.0


def test_sleep_debt_all_good_sleep() -> None:
    assert sleep_debt({ago(k): 8.0 for k in range(7)}, T) == 0.0


def test_sleep_debt_full_week() -> None:
    # 7 x (7.5 - 7.0) = 3.5
    assert sleep_debt({ago(k): 7.0 for k in range(7)}, T) == pytest.approx(3.5)


def test_sleep_debt_rounded_to_one_decimal() -> None:
    # 0.23 + 0.19 = 0.42 -> 0.4
    assert sleep_debt({T: 7.27, ago(1): 7.31}, T) == pytest.approx(0.4, abs=1e-9)
    # 0.06 + 0.03 = 0.09 -> 0.1
    assert sleep_debt({T: 7.44, ago(1): 7.47}, T) == pytest.approx(0.1, abs=1e-9)


def test_sleep_debt_rounds_half_up() -> None:
    # 7.5 - 7.25 = 0.25 exactly -> 0.3 (Python's round() would give 0.2)
    assert sleep_debt({T: 7.25}, T) == 0.3
    # 0.25 + 0.5 = 0.75 -> 0.8
    assert sleep_debt({T: 7.25, ago(1): 7.0}, T) == 0.8


# --- load_effect -----------------------------------------------------------------------


def _pairs(n_high: int, n_normal: int) -> tuple[Series, Series]:
    """Disjoint pairs (D, D+1) with D = T-1-2k: cal only on D, hrv only on D+1.

    High pairs: cal 6.0 -> next-day hrv 40; normal pairs: cal 3.0 -> hrv 50.
    """
    cal: Series = {}
    hrv: Series = {}
    for i in range(n_high + n_normal):
        d = T - timedelta(days=1 + 2 * i)
        high = i < n_high
        cal[d] = 6.0 if high else 3.0
        hrv[d + timedelta(days=1)] = 40.0 if high else 50.0
    return cal, hrv


def test_load_effect_eight_each() -> None:
    cal, hrv = _pairs(8, 8)
    eff = load_effect(cal, hrv, T)
    assert eff is not None
    assert isinstance(eff, LoadEffect)
    assert eff.n_high == 8
    assert eff.n_normal == 8
    assert eff.mean_hrv_high == pytest.approx(40.0)
    assert eff.mean_hrv_normal == pytest.approx(50.0)
    assert eff.diff == pytest.approx(10.0)  # normal - high


def test_load_effect_seven_high_is_none() -> None:
    cal, hrv = _pairs(7, 8)
    assert load_effect(cal, hrv, T) is None


def test_load_effect_seven_normal_is_none() -> None:
    cal, hrv = _pairs(8, 7)
    assert load_effect(cal, hrv, T) is None


def test_load_effect_empty_is_none() -> None:
    assert load_effect({}, {}, T) is None


def test_load_effect_exactly_five_hours_is_normal() -> None:
    cal, hrv = _pairs(8, 7)
    d = T - timedelta(days=40)
    cal[d] = 5.0
    hrv[d + timedelta(days=1)] = 58.0
    eff = load_effect(cal, hrv, T)
    assert eff is not None
    assert eff.n_high == 8
    assert eff.n_normal == 8
    # (7*50 + 58) / 8 = 51
    assert eff.mean_hrv_normal == pytest.approx(51.0)
    assert eff.diff == pytest.approx(11.0)


def test_load_effect_just_above_five_hours_is_high() -> None:
    cal, hrv = _pairs(7, 8)
    d = T - timedelta(days=40)
    cal[d] = 5.01
    hrv[d + timedelta(days=1)] = 32.0
    eff = load_effect(cal, hrv, T)
    assert eff is not None
    assert eff.n_high == 8
    # (7*40 + 32) / 8 = 39
    assert eff.mean_hrv_high == pytest.approx(39.0)


def test_load_effect_zero_calendar_hours_is_a_normal_day() -> None:
    cal, hrv = _pairs(8, 7)
    d = T - timedelta(days=40)
    cal[d] = 0.0
    hrv[d + timedelta(days=1)] = 50.0
    eff = load_effect(cal, hrv, T)
    assert eff is not None
    assert eff.n_normal == 8


def test_load_effect_pairs_need_both_values() -> None:
    cal, hrv = _pairs(7, 7)
    # cal without next-day hrv, and hrv without previous-day cal, and None values:
    cal[T - timedelta(days=40)] = 6.0
    hrv[T - timedelta(days=44)] = 40.0
    cal[T - timedelta(days=50)] = 6.0
    hrv[T - timedelta(days=49)] = None
    cal[T - timedelta(days=54)] = None
    hrv[T - timedelta(days=53)] = 50.0
    assert load_effect(cal, hrv, T) is None
    # Completing one high and one normal pair makes both groups reach 8.
    hrv[T - timedelta(days=39)] = 40.0
    cal[T - timedelta(days=45)] = 3.0
    eff = load_effect(cal, hrv, T)
    assert eff is not None
    assert (eff.n_high, eff.n_normal) == (8, 8)


def test_load_effect_ignores_pairs_older_than_90_days() -> None:
    cal, hrv = _pairs(7, 8)
    old = T - timedelta(days=150)
    cal[old] = 6.0
    hrv[old + timedelta(days=1)] = 0.0
    assert load_effect(cal, hrv, T) is None
    # With 8 recent high pairs the old outlier must not affect the means.
    cal8, hrv8 = _pairs(8, 8)
    cal8[old] = 6.0
    hrv8[old + timedelta(days=1)] = 0.0
    eff = load_effect(cal8, hrv8, T)
    assert eff is not None
    assert eff.n_high == 8
    assert eff.mean_hrv_high == pytest.approx(40.0)


def test_load_effect_ignores_future_pairs() -> None:
    cal, hrv = _pairs(7, 8)
    # Pair (T, T+1) needs hrv of tomorrow -> not "up to T".
    cal[T] = 6.0
    hrv[T + timedelta(days=1)] = 40.0
    assert load_effect(cal, hrv, T) is None


# --- preview_load ----------------------------------------------------------------------


def at(d: date, h: int, m: int = 0) -> datetime:
    return datetime.combine(d, time(h, m), tzinfo=BERLIN).astimezone(UTC)


def plus(n: int) -> date:
    return T + timedelta(days=n)


def test_preview_empty() -> None:
    p = preview_load([], T, BERLIN)
    assert isinstance(p, Preview)
    assert p.hours == 0.0
    assert p.events == 0


def test_preview_only_next_five_days() -> None:
    events = [
        (at(T, 9), at(T, 17), False),  # today: excluded
        (at(plus(1), 9), at(plus(1), 10), False),  # 1 h
        (at(plus(5), 14), at(plus(5), 16), False),  # 2 h
        (at(plus(6), 9), at(plus(6), 17), False),  # day 6: excluded
        (at(ago(1), 9), at(ago(1), 17), False),  # past: excluded
    ]
    p = preview_load(events, T, BERLIN)
    assert p.hours == pytest.approx(3.0)
    assert p.events == 2


def test_preview_excludes_all_day_events() -> None:
    events = [
        (at(plus(2), 0), at(plus(3), 0), True),
        (at(plus(2), 9), at(plus(2), 11), False),
    ]
    p = preview_load(events, T, BERLIN)
    assert p.hours == pytest.approx(2.0)
    assert p.events == 1


def test_preview_merges_overlaps() -> None:
    events = [
        (at(plus(1), 9), at(plus(1), 11), False),
        (at(plus(1), 10), at(plus(1), 12), False),
        (at(plus(1), 10), at(plus(1), 10, 30), False),
    ]
    p = preview_load(events, T, BERLIN)
    assert p.hours == pytest.approx(3.0)
    assert p.events == 3


def test_preview_event_across_midnight_is_split_and_clipped() -> None:
    events = [
        # T+3 23:00 -> T+4 01:00: both days in range -> 2 h
        (at(plus(3), 23), at(plus(4), 1), False),
        # T+5 22:00 -> T+6 02:00: only 2 h inside the window
        (at(plus(5), 22), at(plus(6), 2), False),
    ]
    p = preview_load(events, T, BERLIN)
    assert p.hours == pytest.approx(4.0)


def test_preview_event_from_today_into_tomorrow_counts_only_tomorrow_part() -> None:
    p = preview_load([(at(T, 22), at(plus(1), 1), False)], T, BERLIN)
    assert p.hours == pytest.approx(1.0)


def test_preview_full_hand_example() -> None:
    events = [
        (at(T, 8), at(T, 9), False),  # today: excluded
        (at(plus(1), 9), at(plus(1), 11), False),  # } merged 09-12 = 3 h
        (at(plus(1), 10), at(plus(1), 12), False),  # }
        (at(plus(2), 0), at(plus(3), 0), True),  # all-day: excluded
        (at(plus(3), 23), at(plus(4), 1), False),  # 2 h
        (at(plus(5), 8), at(plus(5), 9, 30), False),  # 1.5 h
        (at(plus(6), 8), at(plus(6), 9), False),  # excluded
    ]
    p = preview_load(events, T, BERLIN)
    assert p.hours == pytest.approx(6.5)
    assert p.events == 4


def test_preview_days_parameter() -> None:
    events = [(at(plus(k), 9), at(plus(k), 10), False) for k in range(1, 8)]
    p = preview_load(events, T, BERLIN, days=2)
    assert p.hours == pytest.approx(2.0)
    assert p.events == 2
    p5 = preview_load(events, T, BERLIN)
    assert p5.hours == pytest.approx(5.0)
    assert p5.events == 5


def test_preview_over_spring_forward() -> None:
    today = date(2026, 3, 28)
    # 2026-03-29 00:00-05:00 Berlin is 4 real hours.
    ev = (at(date(2026, 3, 29), 0), at(date(2026, 3, 29), 5), False)
    p = preview_load([ev], today, BERLIN)
    assert p.hours == pytest.approx(4.0)
    assert p.events == 1
