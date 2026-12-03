"""Baseline (brief §8, plan M1 B1): mean of non-empty daily values in [D-30, D-1],
at least 10 values, otherwise None. Expected values computed by hand.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.analytics.baselines import BASELINE_MIN_DAYS, BASELINE_WINDOW_DAYS, baseline

D = date(2026, 12, 3)


def ago(n: int) -> date:
    return D - timedelta(days=n)


def test_constants() -> None:
    assert BASELINE_WINDOW_DAYS == 30
    assert BASELINE_MIN_DAYS == 10


def test_empty_is_none() -> None:
    assert baseline({}, D) is None


def test_exactly_ten_days_gives_mean() -> None:
    # 40, 42, ..., 58 -> mean 49
    values: dict[date, float | None] = {ago(k): 38.0 + 2 * k for k in range(1, 11)}
    assert baseline(values, D) == pytest.approx(49.0)


def test_nine_days_is_none() -> None:
    values: dict[date, float | None] = {ago(k): 50.0 for k in range(1, 10)}
    assert baseline(values, D) is None


def test_today_is_excluded() -> None:
    values: dict[date, float | None] = {ago(k): 50.0 for k in range(1, 11)}
    values[D] = 1000.0
    assert baseline(values, D) == pytest.approx(50.0)
    # Today must not count towards the minimum either.
    nine: dict[date, float | None] = {ago(k): 50.0 for k in range(1, 10)}
    nine[D] = 50.0
    assert baseline(nine, D) is None


def test_future_days_ignored() -> None:
    values: dict[date, float | None] = {ago(k): 50.0 for k in range(1, 11)}
    values[D + timedelta(days=1)] = 1000.0
    assert baseline(values, D) == pytest.approx(50.0)


def test_window_includes_d_minus_30() -> None:
    # D-30 .. D-21 (10 days): all in window.
    values: dict[date, float | None] = {ago(k): 60.0 for k in range(21, 31)}
    assert baseline(values, D) == pytest.approx(60.0)


def test_value_on_d_minus_31_ignored() -> None:
    # D-31 .. D-22: D-31 falls out -> only 9 values -> None.
    values: dict[date, float | None] = {ago(k): 60.0 for k in range(22, 32)}
    assert baseline(values, D) is None
    # With ten values inside, an outlier on D-31 must not shift the mean.
    inside: dict[date, float | None] = {ago(k): 60.0 for k in range(1, 11)}
    inside[ago(31)] = 0.0
    assert baseline(inside, D) == pytest.approx(60.0)


def test_full_window_mean() -> None:
    # 30 days: 15 x 40 and 15 x 60 -> 50
    values: dict[date, float | None] = {ago(k): (40.0 if k % 2 else 60.0) for k in range(1, 31)}
    assert baseline(values, D) == pytest.approx(50.0)


def test_none_values_are_skipped() -> None:
    values: dict[date, float | None] = {ago(k): 50.0 for k in range(1, 11)}
    for k in range(11, 16):
        values[ago(k)] = None
    assert baseline(values, D) == pytest.approx(50.0)


def test_none_values_do_not_count_towards_minimum() -> None:
    values: dict[date, float | None] = {ago(k): 50.0 for k in range(1, 10)}
    for k in range(10, 30):
        values[ago(k)] = None
    assert baseline(values, D) is None


def test_gaps_in_window() -> None:
    # Every third day: D-1, D-4, ..., D-28 -> 10 values: 41, 42, ..., 50 -> mean 45.5
    values: dict[date, float | None] = {ago(1 + 3 * i): 41.0 + i for i in range(10)}
    assert baseline(values, D) == pytest.approx(45.5)


def test_all_values_present_but_outside_window() -> None:
    values: dict[date, float | None] = {ago(k): 50.0 for k in range(31, 61)}
    assert baseline(values, D) is None
