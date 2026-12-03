"""Readiness (brief §8, plan M1 B2):

    round(clamp(62 + (hrv-baseHRV)*1.6 + (sleep_h-7.4)*9 - (rhr-baseRHR)*2
                - max(0, cal_h-4)*2.5, 5, 99)).

Expected values computed by hand (see comments).
"""

from __future__ import annotations

import dataclasses

import pytest

from app.analytics.readiness import READINESS, ReadinessParams, readiness


def test_default_params_match_brief() -> None:
    assert ReadinessParams() == READINESS
    assert READINESS.base == 62.0
    assert READINESS.hrv == 1.6
    assert READINESS.sleep_ref == 7.4
    assert READINESS.sleep == 9.0
    assert READINESS.rhr == 2.0
    assert READINESS.cal_free == 4.0
    assert READINESS.cal == 2.5
    assert READINESS.lo == 5
    assert READINESS.hi == 99


def test_params_are_frozen() -> None:
    with pytest.raises(dataclasses.FrozenInstanceError):
        READINESS.base = 70.0  # type: ignore[misc]


def test_neutral_day_is_base() -> None:
    assert readiness(50.0, 50.0, 7.4, 55.0, 55.0, 3.0) == 62


def test_hand_example_low() -> None:
    # 62 + (45-50)*1.6 + (6.4-7.4)*9 - (57-55)*2 - (6-4)*2.5 = 62 - 8 - 9 - 4 - 5 = 36
    assert readiness(45.0, 50.0, 6.4, 57.0, 55.0, 6.0) == 36


def test_hand_example_high() -> None:
    # 62 + (58-52)*1.6 + (8.0-7.4)*9 - (52-54)*2 - 0 = 62 + 9.6 + 5.4 + 4 = 81
    assert readiness(58.0, 52.0, 8.0, 52.0, 54.0, 4.0) == 81


def test_returns_int() -> None:
    result = readiness(58.0, 52.0, 8.0, 52.0, 54.0, 4.0)
    assert isinstance(result, int)


@pytest.mark.parametrize(
    ("hrv", "expected"),
    [
        (50.25, 62),  # 62 + 0.4 = 62.4 -> 62
        (50.5, 63),  # 62 + 0.8 = 62.8 -> 63
        (49.75, 62),  # 62 - 0.4 = 61.6 -> 62
        (49.5, 61),  # 62 - 0.8 = 61.2 -> 61
    ],
)
def test_rounding(hrv: float, expected: int) -> None:
    assert readiness(hrv, 50.0, 7.4, 55.0, 55.0, 0.0) == expected


def test_clamp_high() -> None:
    # 62 + 50*1.6 = 142 -> 99
    assert readiness(100.0, 50.0, 7.4, 55.0, 55.0, 0.0) == 99


def test_clamp_low() -> None:
    # 62 - 40*1.6 = -2 -> 5
    assert readiness(10.0, 50.0, 7.4, 55.0, 55.0, 0.0) == 5


def test_inside_bounds_near_clamp_not_clamped() -> None:
    # 62 + (60-50)*1.6 + (8.4-7.4)*9 = 62 + 16 + 9 = 87 (no clamp)
    assert readiness(60.0, 50.0, 8.4, 55.0, 55.0, 0.0) == 87
    # 62 - (25)*1.6 - 1*9 - 2*2 = 62 - 40 - 9 - 4 = 9
    assert readiness(25.0, 50.0, 6.4, 57.0, 55.0, 0.0) == 9


@pytest.mark.parametrize("cal_h", [0.0, 2.0, 3.99, 4.0])
def test_calendar_up_to_four_hours_no_penalty(cal_h: float) -> None:
    assert readiness(50.0, 50.0, 7.4, 55.0, 55.0, cal_h) == 62


def test_calendar_penalty_above_four_hours() -> None:
    # 4.4 h -> -1.0 -> 61; 8 h -> -10 -> 52
    assert readiness(50.0, 50.0, 7.4, 55.0, 55.0, 4.4) == 61
    assert readiness(50.0, 50.0, 7.4, 55.0, 55.0, 8.0) == 52


def test_cal_h_none_counts_as_zero() -> None:
    assert readiness(45.0, 50.0, 6.4, 57.0, 55.0, None) == 41  # 62-8-9-4


@pytest.mark.parametrize("missing", ["hrv", "base_hrv", "sleep_h", "rhr", "base_rhr"])
def test_missing_input_gives_none(missing: str) -> None:
    args: dict[str, float | None] = {
        "hrv": 50.0,
        "base_hrv": 50.0,
        "sleep_h": 7.4,
        "rhr": 55.0,
        "base_rhr": 55.0,
        "cal_h": 3.0,
    }
    args[missing] = None
    assert (
        readiness(
            args["hrv"],
            args["base_hrv"],
            args["sleep_h"],
            args["rhr"],
            args["base_rhr"],
            args["cal_h"],
        )
        is None
    )


def test_custom_params_base() -> None:
    params = ReadinessParams(base=50.0)
    assert readiness(50.0, 50.0, 7.4, 55.0, 55.0, 0.0, params) == 50


def test_custom_params_calendar() -> None:
    # cal_free 2 h, 5 per hour: 3 h -> -5 -> 57
    params = ReadinessParams(cal_free=2.0, cal=5.0)
    assert readiness(50.0, 50.0, 7.4, 55.0, 55.0, 3.0, params=params) == 57


def test_custom_params_coefficients() -> None:
    # 62 + (55-50)*2 + (8.4-8.4)*9 - (56-55)*3 = 62 + 10 - 3 = 69
    params = ReadinessParams(hrv=2.0, sleep_ref=8.4, rhr=3.0)
    assert readiness(55.0, 50.0, 8.4, 56.0, 55.0, 0.0, params) == 69


def test_custom_params_bounds() -> None:
    params = ReadinessParams(lo=20, hi=80)
    assert readiness(10.0, 50.0, 7.4, 55.0, 55.0, 0.0, params) == 20
    assert readiness(100.0, 50.0, 7.4, 55.0, 55.0, 0.0, params) == 80
