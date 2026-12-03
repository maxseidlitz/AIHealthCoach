"""Pattern analytics on daily values (brief §8, precised in docs/loop/m1-plan.md)."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from app.analytics.baselines import baseline
from app.analytics.rounding import round_half_up
from app.analytics.timeutil import day_bounds, merged_hours

HRV_STREAK_MARGIN_MS = 3.0
SLEEP_TARGET_H = 7.5
SLEEP_DEBT_DAYS = 7
LOAD_EFFECT_DAYS = 90
LOAD_EFFECT_HIGH_H = 5.0
LOAD_EFFECT_MIN_N = 8


def hrv_streak(hrv: Mapping[date, float | None], today: date, max_days: int | None = None) -> int:
    """Consecutive days back from ``today`` with HRV below today's baseline - 3 ms.

    If ``today`` has no HRV value yet, counting starts at the day before. A missing
    value breaks the streak. No baseline → 0. ``max_days`` caps the result (and the
    loop) for callers that only loaded a bounded window.
    """
    base = baseline(hrv, today)
    if base is None:
        return 0
    threshold = base - HRV_STREAK_MARGIN_MS
    day = today if hrv.get(today) is not None else today - timedelta(days=1)
    streak = 0
    while max_days is None or streak < max_days:
        v = hrv.get(day)
        if v is None or not v < threshold:
            return streak
        streak += 1
        day -= timedelta(days=1)
    return streak


def sleep_debt(sleep_h: Mapping[date, float | None], today: date) -> float:
    """Σ max(0, 7.5 - sleep_h) over ``[today - 6, today]``; missing days count 0.

    Rounded half up to 1 decimal (``0.25`` → ``0.3``).
    """
    total = 0.0
    for offset in range(SLEEP_DEBT_DAYS):
        v = sleep_h.get(today - timedelta(days=offset))
        if v is not None:
            total += max(0.0, SLEEP_TARGET_H - v)
    return round_half_up(total, 1)


@dataclass(frozen=True)
class LoadEffect:
    mean_hrv_high: float
    mean_hrv_normal: float
    diff: float
    n_high: int
    n_normal: int


def load_effect(
    cal_h: Mapping[date, float | None], hrv: Mapping[date, float | None], today: date
) -> LoadEffect | None:
    """Mean next-day HRV after days with cal_h > 5 ("high") vs. ≤ 5 ("normal").

    Pairs (D, D+1) with D+1 in the last 90 days up to and including ``today``
    (i.e. D in ``[today - 90, today - 1]``) where both values exist. Each group
    needs at least 8 pairs, otherwise ``None``. ``diff = normal - high``; not rounded.
    """
    high: list[float] = []
    normal: list[float] = []
    for offset in range(1, LOAD_EFFECT_DAYS + 1):
        d = today - timedelta(days=offset)
        c = cal_h.get(d)
        h = hrv.get(d + timedelta(days=1))
        if c is None or h is None:
            continue
        (high if c > LOAD_EFFECT_HIGH_H else normal).append(h)
    if len(high) < LOAD_EFFECT_MIN_N or len(normal) < LOAD_EFFECT_MIN_N:
        return None
    mean_high = sum(high) / len(high)
    mean_normal = sum(normal) / len(normal)
    return LoadEffect(
        mean_hrv_high=mean_high,
        mean_hrv_normal=mean_normal,
        diff=mean_normal - mean_high,
        n_high=len(high),
        n_normal=len(normal),
    )


@dataclass(frozen=True)
class Preview:
    hours: float
    events: int


def preview_load(
    events: Iterable[tuple[datetime, datetime, bool]],
    today: date,
    tz: ZoneInfo,
    days: int = 5,
) -> Preview:
    """Calendar load for local days ``today + 1 … today + days``.

    ``hours``: Σ over those days of the merged (union) duration of non-all-day
    events clipped to each day, rounded to 2 decimals. ``events``: number of
    non-all-day events overlapping the window (each event counted once).
    """
    timed = [(s, e) for s, e, all_day in events if not all_day]
    total = 0.0
    for offset in range(1, days + 1):
        start, end = day_bounds(today + timedelta(days=offset), tz)
        total += merged_hours(timed, start, end)
    window_start, _ = day_bounds(today + timedelta(days=1), tz)
    _, window_end = day_bounds(today + timedelta(days=days), tz)
    count = sum(1 for s, e in timed if s < window_end and e > window_start)
    return Preview(hours=round(total, 2), events=count)
