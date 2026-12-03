"""Seed script (plan M0 A3, brief §14, prototype ``makeData`` in docs/prototype/index.html).

Expectations derived from the spec / prototype:
- 60 days ending with ``today`` (prototype: last day index N-1 == today).
- Last 4 days (today-3 .. today) HRV 47, 45, 43, 41.
- Following week (+1 .. +7): weekdays carry 5-7.2 h of calendar events.
- Plan items + exactly one open health check.
- Deterministic for equal ``seed`` and ``today``; no duplicates without ``reset``.
- ``reset`` only with ``DEMO_MODE=true`` (it deletes all rows of the seeded tables).
- Brief §14: calendar load drives next-day sleep and HRV.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import Connection, Engine, MetaData, Table, func, select
from sqlalchemy.orm import Session

from tests.conftest import clear_settings_cache, migrate, sqlite_url

BERLIN = ZoneInfo("Europe/Berlin")
TODAY = date(2026, 12, 3)  # Thursday

SEEDED_TABLES = (
    "samples",
    "sleep_sessions",
    "workouts",
    "calendar_events",
    "checkins",
    "plan_items",
    "health_checks",
)


def _table(bind: Engine | Connection, name: str) -> Table:
    return Table(name, MetaData(), autoload_with=bind)


def _count(session: Session, name: str) -> int:
    table = _table(session.get_bind(), name)
    return int(session.execute(select(func.count()).select_from(table)).scalar_one())


def _snapshot(session: Session) -> dict[str, list[tuple[Any, ...]]]:
    """All seeded rows per table, without surrogate ids, in a stable order."""
    out: dict[str, list[tuple[Any, ...]]] = {}
    bind = session.get_bind()
    for name in SEEDED_TABLES:
        table = _table(bind, name)
        cols = [c for c in table.columns if c.name != "id"]
        rows = session.execute(select(*cols)).all()
        out[name] = sorted((tuple(r) for r in rows), key=repr)
    return out


def _fresh_session(
    tmp_path: Path, name: str, monkeypatch: pytest.MonkeyPatch
) -> tuple[Engine, Session]:
    eng = migrate(sqlite_url(tmp_path / f"{name}.db"), monkeypatch)
    return eng, Session(eng)


def _seed(session: Session, **kw: Any) -> dict[str, int]:
    from scripts.seed_testdata import seed

    params: dict[str, Any] = {"days": 60, "seed": 7, "today": TODAY, "reset": False}
    params.update(kw)
    result = seed(session, **params)
    session.commit()
    return result


def _as_utc(value: datetime) -> datetime:
    assert value.tzinfo is not None
    return value.astimezone(UTC)


def _hrv_by_local_day(session: Session) -> dict[date, list[tuple[datetime, float]]]:
    from app.db.models import Sample

    by_day: dict[date, list[tuple[datetime, float]]] = defaultdict(list)
    rows = session.execute(select(Sample).where(Sample.metric == "hrv")).scalars().all()
    for s in rows:
        start = _as_utc(s.start)
        by_day[start.astimezone(BERLIN).date()].append((start, float(s.value)))
    for vals in by_day.values():
        vals.sort()
    return by_day


@pytest.fixture
def demo_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEMO_MODE", "true")
    clear_settings_cache()


@pytest.fixture
def seeded(session: Session) -> tuple[Session, dict[str, int]]:
    counts = _seed(session)
    return session, counts


def test_returns_counts_matching_db(seeded: tuple[Session, dict[str, int]]) -> None:
    session, counts = seeded
    assert isinstance(counts, dict)
    for name in SEEDED_TABLES:
        assert name in counts, name
        assert counts[name] == _count(session, name), name
        assert counts[name] > 0, name


def test_sample_metrics(seeded: tuple[Session, dict[str, int]]) -> None:
    from app.db.models import Sample

    session, _ = seeded
    metrics = set(session.execute(select(Sample.metric).distinct()).scalars())
    assert {"hrv", "resting_hr", "steps"} <= metrics


def test_seed_fills_daily_summary(seeded: tuple[Session, dict[str, int]]) -> None:
    """Plan M1: the seed calls ``recompute_all`` at the end -> one row per seeded day."""
    from app.db.models import DailySummary

    session, _ = seeded
    assert _count(session, "daily_summary") == 60
    dates = sorted(session.execute(select(DailySummary.date)).scalars())
    assert dates == [TODAY - timedelta(days=k) for k in range(59, -1, -1)]


def test_hrv_covers_every_day_of_range(seeded: tuple[Session, dict[str, int]]) -> None:
    session, _ = seeded
    days = set(_hrv_by_local_day(session))
    expected = {TODAY - timedelta(days=k) for k in range(60)}
    assert days == expected


def test_last_four_days_hrv_declining(seeded: tuple[Session, dict[str, int]]) -> None:
    session, _ = seeded
    by_day = _hrv_by_local_day(session)
    last4 = [TODAY - timedelta(days=k) for k in (3, 2, 1, 0)]
    # Morning value per day = first HRV sample of the (Berlin) day.
    assert [by_day[d][0][1] for d in last4] == [47.0, 45.0, 43.0, 41.0]


def test_upcoming_weekdays_are_fully_booked(seeded: tuple[Session, dict[str, int]]) -> None:
    from app.db.models import CalendarEvent

    session, _ = seeded
    hours: dict[date, float] = defaultdict(float)
    for ev in session.execute(select(CalendarEvent)).scalars():
        start, end = _as_utc(ev.start), _as_utc(ev.end)
        hours[start.astimezone(BERLIN).date()] += (end - start).total_seconds() / 3600
    upcoming = [TODAY + timedelta(days=k) for k in range(1, 8)]
    weekdays = [d for d in upcoming if d.weekday() < 5]
    assert len(weekdays) == 5
    for d in weekdays:
        assert hours[d] >= 5.0, (d, hours[d])
        assert hours[d] <= 7.2 + 1e-9, (d, hours[d])


def test_exactly_one_open_health_check(seeded: tuple[Session, dict[str, int]]) -> None:
    from app.db.models import HealthCheck

    session, _ = seeded
    open_checks = (
        session.execute(select(HealthCheck).where(HealthCheck.status == "open")).scalars().all()
    )
    assert len(open_checks) == 1
    assert open_checks[0].kind in {"breathing_1min", "outdoor_run_vo2", "checkin"}


def test_plan_items_valid(seeded: tuple[Session, dict[str, int]]) -> None:
    from app.db.models import PlanItem

    session, _ = seeded
    items = session.execute(select(PlanItem)).scalars().all()
    assert items
    for it in items:
        assert it.type in {"Training", "Wellness"}
        assert it.created_by in {"coach", "user"}


def test_checkins_in_range(seeded: tuple[Session, dict[str, int]]) -> None:
    from app.db.models import Checkin

    session, _ = seeded
    for c in session.execute(select(Checkin)).scalars():
        assert 1 <= c.stress <= 5
        assert 1 <= c.energy <= 5


def test_all_datetimes_tz_aware_utc(seeded: tuple[Session, dict[str, int]]) -> None:
    from app.db import models

    session, _ = seeded
    classes = (
        models.Sample,
        models.SleepSession,
        models.Workout,
        models.CalendarEvent,
        models.Checkin,
        models.PlanItem,
        models.HealthCheck,
    )
    checked = 0
    for cls in classes:
        for obj in session.execute(select(cls)).scalars():
            for attr in cls.__mapper__.column_attrs:
                key = attr.key
                value = getattr(obj, key)
                if isinstance(value, datetime):
                    assert value.tzinfo is not None, (cls.__name__, key)
                    assert value.utcoffset() == timedelta(0), (cls.__name__, key)
                    checked += 1
    assert checked > 0


def test_deterministic_for_same_seed_and_today(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    eng_a, sa = _fresh_session(tmp_path, "a", monkeypatch)
    eng_b, sb = _fresh_session(tmp_path, "b", monkeypatch)
    try:
        counts_a = _seed(sa, seed=11)
        counts_b = _seed(sb, seed=11)
        assert counts_a == counts_b
        assert _snapshot(sa) == _snapshot(sb)
    finally:
        sa.close()
        sb.close()
        eng_a.dispose()
        eng_b.dispose()


def test_different_seed_gives_different_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    eng_a, sa = _fresh_session(tmp_path, "a", monkeypatch)
    eng_b, sb = _fresh_session(tmp_path, "b", monkeypatch)
    try:
        _seed(sa, seed=1)
        _seed(sb, seed=2)
        assert _snapshot(sa)["samples"] != _snapshot(sb)["samples"]
    finally:
        sa.close()
        sb.close()
        eng_a.dispose()
        eng_b.dispose()


def test_days_parameter_limits_history(session: Session) -> None:
    _seed(session, days=10)
    days = set(_hrv_by_local_day(session))
    assert days == {TODAY - timedelta(days=k) for k in range(10)}


def test_second_seed_without_reset_refuses_and_does_not_duplicate(
    seeded: tuple[Session, dict[str, int]],
) -> None:
    from scripts.seed_testdata import SeedError, seed

    session, counts = seeded
    before = _snapshot(session)
    with pytest.raises(SeedError):
        seed(session, days=60, seed=7, today=TODAY, reset=False)
    session.rollback()
    for name in SEEDED_TABLES:
        assert _count(session, name) == counts[name], name
    assert _snapshot(session) == before


@pytest.mark.usefixtures("demo_mode")
def test_reset_replaces_data(
    seeded: tuple[Session, dict[str, int]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session, _ = seeded
    counts = _seed(session, seed=99, reset=True)
    replaced = _snapshot(session)

    eng_ref, ref = _fresh_session(tmp_path, "ref", monkeypatch)
    try:
        ref_counts = _seed(ref, seed=99)
        assert counts == ref_counts
        assert replaced == _snapshot(ref)
    finally:
        ref.close()
        eng_ref.dispose()


@pytest.mark.usefixtures("demo_mode")
def test_reset_twice_is_stable(seeded: tuple[Session, dict[str, int]]) -> None:
    session, counts = seeded
    again = _seed(session, reset=True)
    assert again == counts
    for name in SEEDED_TABLES:
        assert _count(session, name) == counts[name], name


def test_main_cli_exit_code_zero(engine: Engine) -> None:
    from scripts.seed_testdata import main

    rc = main(["--days", "10", "--seed", "3"])
    assert rc == 0
    with Session(engine) as s:
        assert _count(s, "samples") > 0
        assert len(_hrv_by_local_day(s)) == 10


def test_reset_refused_without_demo_mode(seeded: tuple[Session, dict[str, int]]) -> None:
    from scripts.seed_testdata import SeedError, seed

    session, counts = seeded
    before = _snapshot(session)
    with pytest.raises(SeedError, match="DEMO_MODE"):
        seed(session, days=60, seed=99, today=TODAY, reset=True)
    session.rollback()
    for name in SEEDED_TABLES:
        assert _count(session, name) == counts[name], name
    assert _snapshot(session) == before


def test_main_cli_second_run_without_reset_fails(engine: Engine) -> None:
    from scripts.seed_testdata import main

    assert main(["--days", "10", "--seed", "3"]) == 0
    with Session(engine) as s:
        before = _snapshot(s)
    assert main(["--days", "10", "--seed", "3"]) == 1
    with Session(engine) as s:
        assert _snapshot(s) == before


def test_main_cli_reset_requires_demo_mode(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    from scripts.seed_testdata import main

    assert main(["--days", "10", "--seed", "3"]) == 0
    with Session(engine) as s:
        before = _snapshot(s)
    assert main(["--days", "10", "--seed", "4", "--reset"]) == 1
    with Session(engine) as s:
        assert _snapshot(s) == before

    monkeypatch.setenv("DEMO_MODE", "true")
    clear_settings_cache()
    assert main(["--days", "10", "--seed", "4", "--reset"]) == 0
    with Session(engine) as s:
        assert _snapshot(s) != before


def _booked_hours_by_local_day(session: Session) -> dict[date, float]:
    from app.db.models import CalendarEvent

    hours: dict[date, float] = defaultdict(float)
    for ev in session.execute(select(CalendarEvent)).scalars():
        start, end = _as_utc(ev.start), _as_utc(ev.end)
        hours[start.astimezone(BERLIN).date()] += (end - start).total_seconds() / 3600
    return hours


def _asleep_by_wake_day(session: Session) -> dict[date, float]:
    """Minutes asleep of the sleep session that ends on the morning of each Berlin day."""
    from app.db.models import SleepSession

    out: dict[date, float] = {}
    for sl in session.execute(select(SleepSession)).scalars():
        out[_as_utc(sl.end).astimezone(BERLIN).date()] = float(sl.asleep_min)
    return out


@pytest.mark.parametrize("seed_value", [7, 11, 23])
def test_calendar_load_lowers_next_day_sleep_and_hrv(session: Session, seed_value: int) -> None:
    """Brief §14: "Termin-Last beeinflusst Schlaf und HRV am Folgetag".

    Compare mornings after a day with > 5 h of booked events against mornings after
    <= 5 h. The last four days (today-3 .. today) are excluded as "following day":
    their HRV is hard-coded to 47/45/43/41 and today's sleep is fixed (prototype),
    so they carry no information about the load effect and would bias the means.
    """
    _seed(session, seed=seed_value)
    booked = _booked_hours_by_local_day(session)
    hrv = {d: vals[0][1] for d, vals in _hrv_by_local_day(session).items()}
    asleep = _asleep_by_wake_day(session)

    first = TODAY - timedelta(days=59)
    followers = [first + timedelta(days=k) for k in range(1, 60 - 4)]
    heavy = [d for d in followers if booked[d - timedelta(days=1)] > 5.0]
    light = [d for d in followers if booked[d - timedelta(days=1)] <= 5.0]
    assert len(heavy) >= 3, "seed produced too few heavy days to compare"
    assert len(light) >= 3

    def mean(values: list[float]) -> float:
        return sum(values) / len(values)

    assert mean([hrv[d] for d in heavy]) < mean([hrv[d] for d in light])
    assert mean([asleep[d] for d in heavy]) < mean([asleep[d] for d in light])
