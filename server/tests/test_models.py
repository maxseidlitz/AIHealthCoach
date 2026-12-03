"""Identity and time model (brief §6, plan M0 interfaces, ADR 0002).

- (source, source_id) unique on samples / sleep_sessions / workouts -> idempotent import.
- calendar_events (uid, recurrence_id) unique (RFC 5545 §3.8.4.4), insights.dedupe_key unique.
- All datetimes stored as UTC and returned tz-aware; naive datetimes are rejected.
- CHECK constraints from the migration reject out-of-range values.
All values are synthetic.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import CalendarEvent, Insight, Sample, SleepSession, Workout

BERLIN = ZoneInfo("Europe/Berlin")
T0 = datetime(2026, 11, 30, 6, 0, tzinfo=UTC)


def make_sample(source: str = "hae", source_id: str = "s-1", **kw: Any) -> Sample:
    data: dict[str, Any] = {
        "metric": "hrv",
        "start": T0,
        "end": T0,
        "value": 50.0,
        "unit": "ms",
        "source": source,
        "source_id": source_id,
    }
    data.update(kw)
    return Sample(**data)


def make_sleep(source: str = "hae", source_id: str = "sl-1") -> SleepSession:
    return SleepSession(
        start=T0 - timedelta(hours=8),
        end=T0,
        asleep_min=420,
        deep_min=60,
        rem_min=90,
        core_min=270,
        awake_min=20,
        source=source,
        source_id=source_id,
    )


def make_workout(source: str = "hae", source_id: str = "w-1") -> Workout:
    return Workout(
        type="Lauf Zone 2",
        start=T0,
        end=T0 + timedelta(minutes=45),
        duration_min=45,
        energy_kcal=420.0,
        avg_hr=138.0,
        distance_km=7.5,
        source=source,
        source_id=source_id,
    )


def make_event(uid: str = "evt-1@example.invalid", recurrence_id: str = "") -> CalendarEvent:
    return CalendarEvent(
        uid=uid,
        calendar="Arbeit",
        title="Jour fixe",
        start=T0 + timedelta(hours=3),
        end=T0 + timedelta(hours=4),
        all_day=False,
        updated_at=T0,
    )


def make_insight(dedupe_key: str = "hrv_streak:2026-11-30") -> Insight:
    return Insight(
        recurrence_id=recurrence_id,
        created_at=T0,
        kind="hrv_streak",
        severity="warn",
        title="HRV seit 3 Tagen unter Baseline",
        body="Synthetischer Testtext.",
        dedupe_key=dedupe_key,
        delivered_at=None,
    )


FACTORIES = {
    "samples": make_sample,
    "sleep_sessions": make_sleep,
    "workouts": make_workout,
}


@pytest.mark.parametrize("kind", sorted(FACTORIES))
def test_duplicate_source_and_source_id_rejected(session: Session, kind: str) -> None:
    factory = FACTORIES[kind]
    session.add(factory("hae", "dup-1"))
    session.commit()
    session.add(factory("hae", "dup-1"))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


@pytest.mark.parametrize("kind", sorted(FACTORIES))
def test_same_source_id_with_other_source_allowed(session: Session, kind: str) -> None:
    factory = FACTORIES[kind]
    session.add(factory("hae", "shared-1"))
    session.add(factory("ios", "shared-1"))
    session.commit()


@pytest.mark.parametrize("kind", sorted(FACTORIES))
def test_different_source_id_same_source_allowed(session: Session, kind: str) -> None:
    factory = FACTORIES[kind]
    session.add(factory("hae", "a"))
    session.add(factory("hae", "b"))
    session.commit()


def test_calendar_event_uid_unique_for_non_recurring(session: Session) -> None:
    session.add(make_event("same@example.invalid"))
    session.commit()
    session.add(make_event("same@example.invalid"))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()
    session.add(make_event("other@example.invalid"))
    session.commit()


def test_insight_dedupe_key_unique(session: Session) -> None:
    session.add(make_insight("k1"))
    session.commit()
    session.add(make_insight("k1"))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()
    session.add(make_insight("k2"))
    session.commit()


def test_recurring_instances_share_uid(session: Session) -> None:
    uid = "weekly@example.invalid"
    session.add(make_event(uid, ""))  # master / non-recurring
    session.add(make_event(uid, "2026-12-07T09:00:00+00:00"))
    session.add(make_event(uid, "2026-12-14T09:00:00+00:00"))
    session.commit()
    session.add(make_event(uid, "2026-12-07T09:00:00+00:00"))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


def test_recurrence_id_defaults_to_empty(session: Session) -> None:
    ev = CalendarEvent(
        uid="plain@example.invalid",
        calendar="Arbeit",
        title="Termin",
        start=T0,
        end=T0 + timedelta(hours=1),
        updated_at=T0,
    )
    session.add(ev)
    session.commit()
    assert ev.recurrence_id == ""


def _assert_utc_aware(value: datetime | None, expected: datetime) -> None:
    assert value is not None
    assert value.tzinfo is not None, "datetime must be returned tz-aware"
    assert value.utcoffset() == timedelta(0), "datetime must be returned in UTC"
    assert value == expected


def test_datetimes_roundtrip_as_utc_aware(engine: Engine) -> None:
    with Session(engine) as s:
        s.add(make_sample(source_id="rt-1"))
        s.add(make_event("rt@example.invalid"))
        s.commit()
    with Session(engine) as s:
        sample = s.execute(select(Sample).where(Sample.source_id == "rt-1")).scalar_one()
        _assert_utc_aware(sample.start, T0)
        _assert_utc_aware(sample.end, T0)
        ev = s.execute(
            select(CalendarEvent).where(CalendarEvent.uid == "rt@example.invalid")
        ).scalar_one()
        _assert_utc_aware(ev.start, T0 + timedelta(hours=3))
        _assert_utc_aware(ev.updated_at, T0)


@pytest.mark.parametrize(
    "local",
    [
        # Last Sunday of March 2026: 02:00 CET -> 03:00 CEST (spring forward).
        datetime(2026, 3, 29, 1, 30, tzinfo=BERLIN),
        datetime(2026, 3, 29, 3, 30, tzinfo=BERLIN),
        # Last Sunday of October 2026: 03:00 CEST -> 02:00 CET; fold picks the 2nd 02:30.
        datetime(2026, 10, 25, 2, 30, fold=0, tzinfo=BERLIN),
        datetime(2026, 10, 25, 2, 30, fold=1, tzinfo=BERLIN),
    ],
    ids=["before-spring-dst", "after-spring-dst", "autumn-fold0", "autumn-fold1"],
)
def test_berlin_aware_input_stored_as_same_instant_in_utc(engine: Engine, local: datetime) -> None:
    sid = f"dst-{local.isoformat()}-{local.fold}"
    with Session(engine) as s:
        s.add(make_sample(source_id=sid, start=local, end=local))
        s.commit()
    with Session(engine) as s:
        sample = s.execute(select(Sample).where(Sample.source_id == sid)).scalar_one()
        _assert_utc_aware(sample.start, local.astimezone(UTC))


def test_autumn_fold_instants_stay_distinct(engine: Engine) -> None:
    a = datetime(2026, 10, 25, 2, 30, fold=0, tzinfo=BERLIN)
    b = datetime(2026, 10, 25, 2, 30, fold=1, tzinfo=BERLIN)
    with Session(engine) as s:
        s.add(make_sample(source_id="fold-a", start=a, end=a))
        s.add(make_sample(source_id="fold-b", start=b, end=b))
        s.commit()
    with Session(engine) as s:
        rows = s.execute(select(Sample).order_by(Sample.source_id)).scalars().all()
        starts = [r.start for r in rows]
    assert starts[1] - starts[0] == timedelta(hours=1)
    assert date(2026, 10, 25) == starts[0].astimezone(BERLIN).date()
