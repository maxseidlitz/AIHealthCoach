"""Deterministic test data for Baseline (brief §14, plan M0 P2).

Port of ``makeData`` in ``docs/prototype/index.html``: calendar load drives next-day
sleep and HRV, the last four days show a declining HRV (47/45/43/41 ms) and the
following week is fully booked. Days are calendar days in ``TIMEZONE``; all
timestamps are stored as tz-aware UTC (ADR 0002). Every value, including
bookkeeping timestamps, is derived from ``today`` and ``seed`` only, so two runs
with the same parameters produce identical rows (apart from surrogate ids).

The seed only writes into an empty database. ``reset=True`` deletes ALL rows of
the seeded tables (plus the derived ``daily_summary``), including real imported
data; it is therefore refused unless ``DEMO_MODE=true``.

``today`` is the last seeded day and carries full daily values (morning HRV,
steps/resting HR for the whole day, a sleep session ending that morning, an
evening check-in). When seeding early in the day, some of these timestamps lie
in the future; that is intended for demo data.

Finally ``daily_summary`` is rebuilt via ``recompute_all`` with ``now`` = today
06:00 local, so the derived rows are deterministic as well.

Usage (from ``server/``)::

    python -m scripts.seed_testdata --days 60 --seed 7 [--reset] [--today YYYY-MM-DD]
"""

from __future__ import annotations

import argparse
import logging
import random
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.analytics.summary import recompute_all
from app.config import get_settings
from app.db.base import Base
from app.db.models import (
    CalendarEvent,
    Checkin,
    DailySummary,
    HealthCheck,
    PlanItem,
    Sample,
    SleepSession,
    Workout,
)

logger = logging.getLogger("baseline.seed")

SOURCE = "seed"
CALENDAR = "Testdaten"
TITLES = (
    "Vorlesung",
    "Projektmeeting",
    "Jour fixe",
    "Workshop",
    "Team-Call",
    "Review",
    "Lerngruppe",
    "Kundentermin",
    "1:1",
    "Planung",
)
# Fixed agenda for ``today`` in the prototype: (start hour, length h, title); sum = 6.5 h.
TODAY_EVENTS: tuple[tuple[float, float, str], ...] = (
    (8.5, 1.5, "Vorlesung"),
    (10.25, 1.0, "Projektmeeting"),
    (11.5, 0.5, "Jour fixe"),
    (13.0, 1.5, "Workshop"),
    (14.75, 0.5, "Team-Call"),
    (15.5, 1.0, "Review"),
    (16.75, 0.5, "Lerngruppe"),
)
SEEDED_MODELS: tuple[type[Base], ...] = (
    Sample,
    SleepSession,
    Workout,
    CalendarEvent,
    Checkin,
    PlanItem,
    HealthCheck,
)


class SeedError(RuntimeError):
    """Raised when seeding would mix with existing data or reset is not allowed."""


@dataclass(frozen=True)
class _WorkoutSpec:
    type: str
    minutes: int
    hard: bool
    start_hour: float


@dataclass(frozen=True)
class _Day:
    date: date
    cal: float
    meetings: int
    sleep_h: float
    hrv: int
    rhr: int
    steps: int
    workout: _WorkoutSpec | None
    stress: int | None
    energy: int | None


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _r1(v: float) -> float:
    """Round to one decimal like the prototype's ``r1`` (half away from zero for v >= 0)."""
    return float(int(v * 10 + 0.5)) / 10


def _jround(v: float) -> int:
    """JavaScript ``Math.round`` (halves round up)."""
    return int((v + 0.5) // 1)


def _make_days(r: Callable[[], float], n: int, today: date) -> list[_Day]:
    """Daily values following the prototype's ``makeData`` loop (same draw order)."""
    days: list[_Day] = []
    for i in range(n):
        d = today + timedelta(days=i - (n - 1))
        wd = d.weekday()  # Mon=0 .. Sun=6
        we = wd >= 5
        last = i >= n - 4
        cal = _r1(r() * 1.2) if we else _r1(2 + r() * 4.5)
        if last:
            cal = _r1(5.4 + r() * 1.2)
        if i == n - 1:
            cal = 6.5
        prev_cal = days[-1].cal if days else 3.0
        prev_hard = bool(days and days[-1].workout and days[-1].workout.hard)

        workout: _WorkoutSpec | None = None
        if wd == 1 and r() > 0.2:  # Tuesday
            workout = _WorkoutSpec("Lauf Zone 2", 45, False, 18.0)
        if wd == 3 and r() > 0.2 and not last:  # Thursday
            workout = _WorkoutSpec("Intervalle", 35, True, 18.0)
        if wd == 6 and r() > 0.2:  # Sunday
            workout = _WorkoutSpec("Langer Lauf", 70, False, 9.5)

        stress = int(_clamp(_jround(1.5 + cal * 0.45 + (r() - 0.5) * 1.5), 1, 5))
        has_check = r() < 0.7 and i != n - 1
        sleep = _clamp(
            7.6 - max(0.0, prev_cal - 4) * 0.25 - (0.4 if stress >= 4 else 0) + (r() - 0.5) * 0.9,
            5.3,
            8.9,
        )
        hrv = _jround(
            52
            - max(0.0, prev_cal - 4) * 3.2
            - (4 if prev_hard else 0)
            + (sleep - 7.3) * 3
            + (r() - 0.5) * 6
        )
        if last:
            hrv = (47, 45, 43, 41)[i - (n - 4)]
        if i == n - 1:
            sleep = 6.2
        rhr = _jround(54 + (52 - hrv) * 0.25 + (r() - 0.5) * 2)
        steps = _jround((6000 + r() * 7000 if we else 5000 + r() * 6000) + (6000 if workout else 0))
        meetings = (1 if cal > 0 else 0) if we else max(1, _jround(cal * 1.1 + r() * 1.5))
        if not we:
            r()  # prototype draws ``work`` hours here; work_h comes from WORK_CALENDARS (§7)
        energy = int(_clamp(_jround((hrv - 38) / 5 + (sleep - 6.5)), 1, 5))
        days.append(
            _Day(
                date=d,
                cal=cal,
                meetings=meetings,
                sleep_h=_r1(sleep),
                hrv=hrv,
                rhr=rhr,
                steps=steps,
                workout=workout,
                stress=stress if has_check else None,
                energy=energy if has_check else None,
            )
        )
    return days


def _upcoming_events(
    r: Callable[[], float], today: date
) -> dict[date, list[tuple[float, float, str]]]:
    """Events for today+1..+7 (prototype loop), without dropping the remainder.

    The prototype stops at a remainder <= 0.2 h; we book it too so weekdays always
    carry 5-7.2 h. If the gaps would push the day past 22:00, they are compacted.
    """
    out: dict[date, list[tuple[float, float, str]]] = {}
    for k in range(1, 8):
        d = today + timedelta(days=k)
        we = d.weekday() >= 5
        h = (1.0 if r() < 0.4 else 0.0) if we else 5 + r() * 2.2
        h = round(h * 60) / 60  # whole minutes
        lengths: list[float] = []
        titles: list[str] = []
        gaps: list[float] = []
        while h > 1e-9:
            length = min(h, (0.5, 1.0, 1.5)[int(r() * 3)])
            lengths.append(length)
            titles.append(TITLES[int(r() * len(TITLES))])
            gaps.append(0.25 + (0.75 if r() < 0.3 else 0.0))
            h -= length
        if 8.5 + sum(lengths) + sum(gaps[:-1]) > 22.0:
            gaps = [0.25] * len(gaps)
        t = 8.5
        events: list[tuple[float, float, str]] = []
        for length, title, gap in zip(lengths, titles, gaps, strict=True):
            events.append((t, length, title))
            t += length + gap
        out[d] = events
    return out


def _past_events(day: _Day) -> list[tuple[float, float, str]]:
    """Spread a past day's booked hours evenly across its meetings."""
    if day.meetings <= 0 or day.cal <= 0:
        return []
    total_min = round(day.cal * 60)
    base, extra = divmod(total_min, day.meetings)
    events: list[tuple[float, float, str]] = []
    t = 8.5
    for idx in range(day.meetings):
        minutes = base + (1 if idx < extra else 0)
        if minutes <= 0:
            continue
        title = TITLES[(day.date.toordinal() + idx) % len(TITLES)]
        events.append((t, minutes / 60, title))
        t += minutes / 60 + 0.25
    return events


def _has_data(session: Session) -> bool:
    for model in SEEDED_MODELS:
        if session.execute(select(func.count()).select_from(model)).scalar_one():
            return True
    return False


def _wipe(session: Session) -> None:
    models: tuple[type[Base], ...] = (*SEEDED_MODELS, DailySummary)
    for model in models:
        session.execute(delete(model))


def seed(
    session: Session,
    days: int = 60,
    seed: int = 7,
    today: date | None = None,
    reset: bool = False,
) -> dict[str, int]:
    """Fill ``session`` with test data and return the row count per table.

    Raises ``SeedError`` if data exists and ``reset`` is false, or if ``reset`` is
    requested while ``DEMO_MODE`` is off. Does not commit.
    """
    if days < 4:
        raise ValueError("days must be at least 4")
    settings = get_settings()
    if reset and not settings.demo_mode:
        raise SeedError(
            "--reset deletes ALL rows of the seeded tables and is only allowed with DEMO_MODE=true"
        )
    tz = ZoneInfo(settings.timezone)
    if today is None:
        today = datetime.now(tz).date()

    if reset:
        _wipe(session)
        session.flush()
    elif _has_data(session):
        raise SeedError("database already contains data; rerun with --reset to replace it")

    def at(d: date, hour: float) -> datetime:
        """Local wall-clock time on day ``d`` (hours may exceed 24) as UTC."""
        minutes = round(hour * 60)
        local = datetime.combine(d, time(0), tzinfo=tz) + timedelta(minutes=minutes)
        # Re-attach tz so DST transitions resolve to the local wall clock.
        local = local.replace(tzinfo=None).replace(tzinfo=tz)
        return local.astimezone(UTC)

    rng = random.Random(seed)  # noqa: S311 - test data, not security relevant
    detail = random.Random(f"{seed}-detail")  # noqa: S311 - extra fields not in the prototype
    r = rng.random

    day_rows = _make_days(r, days, today)
    upcoming = _upcoming_events(r, today)
    stamp = at(today, 6.0)  # bookkeeping timestamp (updated_at/requested_at)

    samples: list[Sample] = []
    sleeps: list[SleepSession] = []
    workouts: list[Workout] = []
    events: list[CalendarEvent] = []
    checkins: list[Checkin] = []

    def add_events(d: date, items: Sequence[tuple[float, float, str]]) -> None:
        for idx, (start_h, length_h, title) in enumerate(items):
            events.append(
                CalendarEvent(
                    uid=f"seed-{d.isoformat()}-{idx}@baseline.local",
                    recurrence_id="",
                    calendar=CALENDAR,
                    title=title,
                    start=at(d, start_h),
                    end=at(d, start_h + length_h),
                    all_day=False,
                    updated_at=stamp,
                )
            )

    for day in day_rows:
        key = day.date.isoformat()
        morning = at(day.date, 7.0)
        samples.append(
            Sample(
                metric="hrv",
                start=morning,
                end=morning,
                value=float(day.hrv),
                unit="ms",
                source=SOURCE,
                source_id=f"hrv:{key}:0",
            )
        )
        samples.append(
            Sample(
                metric="resting_hr",
                start=at(day.date, 0.0),
                end=at(day.date, 24.0),
                value=float(day.rhr),
                unit="count/min",
                source=SOURCE,
                source_id=f"resting_hr:{key}:0",
            )
        )
        samples.append(
            Sample(
                metric="steps",
                start=at(day.date, 0.0),
                end=at(day.date, 24.0),
                value=float(day.steps),
                unit="count",
                source=SOURCE,
                source_id=f"steps:{key}:0",
            )
        )

        asleep = round(day.sleep_h * 60)
        awake = 10 + int(detail.random() * 25)
        deep = round(asleep * (0.13 + detail.random() * 0.07))
        rem = round(asleep * (0.19 + detail.random() * 0.06))
        end_h = 6.5 + round(detail.random() * 6) * 0.125  # 06:30 .. 07:15
        sleeps.append(
            SleepSession(
                start=at(day.date, end_h) - timedelta(minutes=asleep + awake),
                end=at(day.date, end_h),
                asleep_min=float(asleep),
                deep_min=float(deep),
                rem_min=float(rem),
                core_min=float(asleep - deep - rem),
                awake_min=float(awake),
                source=SOURCE,
                source_id=f"sleep:{key}:0",
            )
        )

        if day.workout is not None:
            w = day.workout
            pace = (6.2 if not w.hard else 5.4) + detail.random() * 0.4  # min/km
            avg_hr = (138 if not w.hard else 158) + int(detail.random() * 8)
            workouts.append(
                Workout(
                    type=w.type,
                    start=at(day.date, w.start_hour),
                    end=at(day.date, w.start_hour + w.minutes / 60),
                    duration_min=float(w.minutes),
                    energy_kcal=float(round(w.minutes * (10.5 if w.hard else 9.0))),
                    avg_hr=float(avg_hr),
                    distance_km=round(w.minutes / pace, 2),
                    source=SOURCE,
                    source_id=f"workout:{key}:0",
                )
            )

        if day.stress is not None and day.energy is not None:
            checkins.append(
                Checkin(at=at(day.date, 20.0), stress=day.stress, energy=day.energy, mood=None)
            )

        add_events(day.date, TODAY_EVENTS if day.date == today else _past_events(day))

    for d, items in upcoming.items():
        add_events(d, items)

    def p(k: int) -> date:
        return today + timedelta(days=k)

    plan_spec: tuple[tuple[date, time, str, int, str, str | None], ...] = (
        (
            today,
            time(17, 30),
            "Lockerer Lauf, Zone 2",
            30,
            "Training",
            "Ersetzt die Intervalle \u2013 HRV unter Baseline",
        ),
        (
            today,
            time(18, 15),
            "1-Min-Atmung (Health-Check)",
            1,
            "Wellness",
            "Frische HRV nach dem Lauf",
        ),
        (p(2), time(18, 30), "Atmung nach dem letzten Termin", 10, "Wellness", None),
        (
            p(3),
            time(17, 0),
            "Intervalle 6 \u00d7 3 Min",
            40,
            "Training",
            "Nur wenn Readiness \u2265 70",
        ),
        (p(4), time(21, 30), "Bildschirm-Stopp, Lesen", 30, "Wellness", None),
        (p(5), time(10, 0), "Langer Lauf", 60, "Training", None),
    )
    plan_items = [
        PlanItem(
            date=d,
            time=t,
            title=title,
            minutes=minutes,
            type=typ,
            note=note,
            done=False,
            created_by="coach",
            calendar_uid=None,
        )
        for d, t, title, minutes, typ, note in plan_spec
    ]
    checks = [
        HealthCheck(
            kind="breathing_1min",
            requested_at=stamp,
            due_at=at(today, 18.25),
            reason=(
                "Nach dem Lauf brauche ich eine frische HRV, "
                "um deine Erholung vom Tag einzuschätzen."
            ),
            status="open",
            result_json=None,
        )
    ]

    session.add_all([*samples, *sleeps, *workouts, *events, *checkins, *plan_items, *checks])
    session.flush()
    counts = {
        "samples": len(samples),
        "sleep_sessions": len(sleeps),
        "workouts": len(workouts),
        "calendar_events": len(events),
        "checkins": len(checkins),
        "plan_items": len(plan_items),
        "health_checks": len(checks),
        # Derived; ``now`` = today 06:00 local keeps the seed deterministic.
        "daily_summary": recompute_all(session, now=stamp),
    }
    logger.info("seeded rows: %s", counts)
    return counts


def _parse_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid date: {value!r}") from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fill the Baseline DB with test data.")
    parser.add_argument("--days", type=int, default=60, help="history length in days")
    parser.add_argument("--seed", type=int, default=7, help="PRNG seed")
    parser.add_argument(
        "--reset",
        action="store_true",
        help="delete ALL rows of these tables first (demo only, requires DEMO_MODE=true)",
    )
    parser.add_argument("--today", type=_parse_date, default=None, help="YYYY-MM-DD")
    args = parser.parse_args(argv)

    logging.basicConfig(level=get_settings().log_level, format="%(levelname)s %(message)s")
    # Build the engine from current settings (not the import-time engine in app.db.session).
    from app.db.session import make_engine

    engine = make_engine(get_settings().database_url)
    try:
        with Session(engine) as session:
            try:
                counts = seed(
                    session, days=args.days, seed=args.seed, today=args.today, reset=args.reset
                )
            except (SeedError, ValueError) as exc:
                session.rollback()
                logger.error("%s", exc)
                return 1
            session.commit()
    finally:
        engine.dispose()
    for table, n in counts.items():
        print(f"{table}: {n}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
