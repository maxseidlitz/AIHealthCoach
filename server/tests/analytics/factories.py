"""Synthetic row factories for the analytics DB tests (no real health data).

All times are given as Europe/Berlin wall-clock time and stored as tz-aware UTC
(brief §6, ADR 0002).
"""

from __future__ import annotations

import itertools
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.db.models import (
    CalendarEvent,
    Checkin,
    DailySummary,
    HealthCheck,
    Sample,
    SleepSession,
    Workout,
)

BERLIN = ZoneInfo("Europe/Berlin")
_ids = itertools.count(1)


def berlin(d: date, hour: int = 0, minute: int = 0) -> datetime:
    """Local Berlin wall-clock time on ``d`` as tz-aware UTC."""
    return datetime.combine(d, time(hour, minute), tzinfo=BERLIN).astimezone(UTC)


def add_sample(session: Session, metric: str, at: datetime, value: float) -> None:
    n = next(_ids)
    session.add(
        Sample(
            metric=metric,
            start=at,
            end=at,
            value=value,
            unit=None,
            source="test",
            source_id=f"{metric}:{n}",
        )
    )


def add_sleep(session: Session, end: datetime, asleep_min: float) -> None:
    n = next(_ids)
    session.add(
        SleepSession(
            start=end - timedelta(minutes=asleep_min + 10),
            end=end,
            asleep_min=asleep_min,
            deep_min=None,
            rem_min=None,
            core_min=None,
            awake_min=10.0,
            source="test",
            source_id=f"sleep:{n}",
        )
    )


def add_workout(session: Session, start: datetime, minutes: float) -> None:
    n = next(_ids)
    session.add(
        Workout(
            type="Lauf",
            start=start,
            end=start + timedelta(minutes=minutes),
            duration_min=minutes,
            energy_kcal=None,
            avg_hr=None,
            distance_km=None,
            source="test",
            source_id=f"workout:{n}",
        )
    )


def add_event(
    session: Session,
    start: datetime,
    end: datetime,
    *,
    calendar: str = "Privat",
    all_day: bool = False,
) -> None:
    n = next(_ids)
    session.add(
        CalendarEvent(
            uid=f"ev-{n}@test.local",
            recurrence_id="",
            calendar=calendar,
            title="Termin",
            start=start,
            end=end,
            all_day=all_day,
            updated_at=datetime(2026, 1, 1, tzinfo=UTC),
        )
    )


def add_all_day(session: Session, d: date, *, calendar: str = "Privat") -> None:
    add_event(
        session,
        berlin(d),
        berlin(d + timedelta(days=1)),
        calendar=calendar,
        all_day=True,
    )


def add_checkin(session: Session, at: datetime, stress: int, energy: int) -> None:
    session.add(Checkin(at=at, stress=stress, energy=energy, mood=None, note=None))


def add_health_check(session: Session, due_at: datetime, status: str = "open") -> None:
    session.add(
        HealthCheck(
            kind="breathing_1min",
            requested_at=due_at - timedelta(hours=6),
            due_at=due_at,
            reason="Test",
            status=status,
            result_json=None,
        )
    )


def add_summary(
    session: Session,
    d: date,
    *,
    hrv_ms: float | None = None,
    sleep_h: float | None = None,
    rhr: float | None = None,
    cal_h: float | None = 0.0,
) -> None:
    session.add(
        DailySummary(
            date=d,
            sleep_h=sleep_h,
            hrv_ms=hrv_ms,
            rhr=rhr,
            steps=None,
            cal_h=cal_h,
            meetings=0,
            work_h=0.0,
            workout_min=0.0,
            stress=None,
            energy=None,
            readiness=None,
            computed_at=datetime(2026, 1, 1, tzinfo=UTC),
        )
    )
