"""Shared half-up rounding (used by readiness and sleep_debt)."""

import pytest

from app.analytics.rounding import round_half_up


@pytest.mark.parametrize(
    ("value", "ndigits", "expected"),
    [
        (0.25, 1, 0.3),
        (0.35, 1, 0.4),
        (0.24, 1, 0.2),
        (2.5, 0, 3.0),
        (3.5, 0, 4.0),
        (62.49, 0, 62.0),
        (0.49999999999999994, 0, 0.0),
        (1.005, 2, 1.01),
    ],
)
def test_round_half_up(value: float, ndigits: int, expected: float) -> None:
    assert round_half_up(value, ndigits) == expected
