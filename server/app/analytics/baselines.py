"""Personal baselines (brief §8)."""

from collections.abc import Mapping
from datetime import date, timedelta

BASELINE_WINDOW_DAYS = 30
BASELINE_MIN_DAYS = 10


def baseline(values: Mapping[date, float | None], day: date) -> float | None:
    """Mean of non-empty daily values in ``[day - 30, day - 1]`` (``day`` excluded).

    Returns ``None`` if fewer than ``BASELINE_MIN_DAYS`` values exist. Not rounded.
    """
    window: list[float] = []
    for offset in range(1, BASELINE_WINDOW_DAYS + 1):
        v = values.get(day - timedelta(days=offset))
        if v is not None:
            window.append(v)
    if len(window) < BASELINE_MIN_DAYS:
        return None
    return sum(window) / len(window)
