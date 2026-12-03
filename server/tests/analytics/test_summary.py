"""daily_summary computation and recompute (plan M1 B5/B6, brief §6/§8).

Data sets are small, synthetic and hand-crafted; expected values derived from the
plan's "Tageswerte" definitions. Days are Europe/Berlin calendar days.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.analytics.summary import (
    MAX_RECOMPUTE_DAYS,
    compute_day,
    recompute_all,
    recompute_days,
)
from app.db.models import DailySummary, Sample
from tests.analytics.factories import (
    BERLIN,
    add_all_day,
    add_checkin,
    add_event,
    add_sample,
    add_sleep,
    add_workout,
    berlin,
)

D = date(2026, 11, 20)  # a regular winter day (UTC+1)
NO_WORK: tuple[str, ...] = ()


def ago(n: int, d: date = D) -> date:
    return d - timedelta(days=n)


def rows(session: Session) -> list[DailySummary]:
    return list(session.execute(select(DailySummary).order_by(DailySummary.date)).scalars())


def row(session: Session, d: date) -> DailySummary:
    r = session.get(DailySummary, d)
    assert r is not None, d
    return r


def snapshot(session: Session) -> list[tuple[Any, ...]]:
    return [
        (
            r.date,
            r.sleep_h,
            r.hrv_ms,
            r.rhr,
            r.steps,
            r.cal_h,
            r.meetings,
            r.work_h,
            r.workout_min,
            r.stress,
            r.energy,
            r.readiness,
            r.computed_at,
        )
        for r in rows(session)
    ]


def as_utc(value: datetime) -> datetime:
    assert value.tzinfo is not None
    return value.astimezone(UTC)


# --- compute_day: individual values -----------------------------------------------------


def test_compute_day_empty_day(session: Session) -> None:
    v = compute_day(session, D, BERLIN, NO_WORK)
    assert v["sleep_h"] is None
    assert v["hrv_ms"] is None
    assert v["rhr"] is None
    assert v["steps"] is None
    assert v["cal_h"] == 0.0
    assert v["meetings"] == 0
    assert v["work_h"] == 0.0
    assert v["workout_min"] == 0.0
    assert v["stress"] is None
    assert v["energy"] is None


def test_hrv_morning_median_odd(session: Session) -> None:
    add_sample(session, "hrv", berlin(ago(1), 23, 0), 99.0)  # previous day
    add_sample(session, "hrv", berlin(D, 0, 0), 48.0)  # 00:00 inclusive
    add_sample(session, "hrv", berlin(D, 7, 0), 52.0)
    add_sample(session, "hrv", berlin(D, 9, 59), 60.0)
    add_sample(session, "hrv", berlin(D, 10, 0), 100.0)  # 10:00 exclusive
    add_sample(session, "hrv", berlin(D, 15, 0), 1.0)
    session.flush()
    assert compute_day(session, D, BERLIN, NO_WORK)["hrv_ms"] == pytest.approx(52.0)


def test_hrv_morning_median_even(session: Session) -> None:
    add_sample(session, "hrv", berlin(D, 6, 0), 48.0)
    add_sample(session, "hrv", berlin(D, 8, 0), 53.0)
    session.flush()
    # median(48, 53) = 50.5
    assert compute_day(session, D, BERLIN, NO_WORK)["hrv_ms"] == pytest.approx(50.5)


def test_hrv_morning_window_uses_local_midnight(session: Session) -> None:
    # 00:30 Berlin = 23:30 UTC of the previous day -> belongs to D.
    add_sample(session, "hrv", berlin(D, 0, 30), 47.0)
    session.flush()
    assert compute_day(session, D, BERLIN, NO_WORK)["hrv_ms"] == pytest.approx(47.0)
    assert compute_day(session, ago(1), BERLIN, NO_WORK)["hrv_ms"] is None


def test_hrv_morning_rounded_to_one_decimal(session: Session) -> None:
    add_sample(session, "hrv", berlin(D, 6, 0), 48.33)
    add_sample(session, "hrv", berlin(D, 7, 0), 48.4)
    session.flush()
    # median = 48.365 -> 48.4
    assert compute_day(session, D, BERLIN, NO_WORK)["hrv_ms"] == pytest.approx(48.4)


def test_hrv_fallback_after_main_sleep_ignores_afternoon_nap(session: Session) -> None:
    # No HRV sample before 10:00, so the fallback applies.
    add_sleep(session, berlin(D, 10, 30), 420.0)  # late wake-up: main sleep
    add_sleep(session, berlin(D, 15, 0), 45.0)  # afternoon nap
    add_sample(session, "hrv", berlin(D, 12, 0), 55.0)  # first after main sleep -> expected
    add_sample(session, "hrv", berlin(D, 15, 30), 44.0)  # first after nap: ignored
    session.flush()
    v = compute_day(session, D, BERLIN, NO_WORK)
    assert v["hrv_ms"] == pytest.approx(55.0)
    # Both sessions end on D: (420 + 45) / 60 = 7.75
    assert v["sleep_h"] == pytest.approx(7.75)


def test_hrv_fallback_uses_longest_session_even_if_it_ends_last(session: Session) -> None:
    add_sleep(session, berlin(D, 3, 0), 30.0)  # short early session
    add_sleep(session, berlin(D, 10, 30), 400.0)  # main sleep, ends after the window
    add_sample(session, "hrv", berlin(D, 10, 15), 99.0)  # before main sleep end
    add_sample(session, "hrv", berlin(D, 11, 0), 47.0)
    session.flush()
    assert compute_day(session, D, BERLIN, NO_WORK)["hrv_ms"] == pytest.approx(47.0)


def test_hrv_fallback_after_late_wake_up(session: Session) -> None:
    add_sleep(session, berlin(D, 10, 30), 480.0)
    add_sample(session, "hrv", berlin(D, 10, 15), 99.0)  # before sleep end
    add_sample(session, "hrv", berlin(D, 11, 0), 44.0)
    add_sample(session, "hrv", berlin(D, 15, 0), 70.0)
    session.flush()
    assert compute_day(session, D, BERLIN, NO_WORK)["hrv_ms"] == pytest.approx(44.0)


def test_hrv_morning_window_wins_over_fallback(session: Session) -> None:
    add_sleep(session, berlin(D, 7, 0), 420.0)
    add_sample(session, "hrv", berlin(D, 8, 0), 51.0)
    add_sample(session, "hrv", berlin(D, 12, 0), 30.0)
    session.flush()
    assert compute_day(session, D, BERLIN, NO_WORK)["hrv_ms"] == pytest.approx(51.0)


def test_hrv_none_without_morning_value_and_without_sleep(session: Session) -> None:
    add_sample(session, "hrv", berlin(D, 15, 0), 50.0)
    session.flush()
    assert compute_day(session, D, BERLIN, NO_WORK)["hrv_ms"] is None


def test_hrv_fallback_not_taken_from_next_day(session: Session) -> None:
    add_sleep(session, berlin(D, 11, 0), 480.0)
    add_sample(session, "hrv", berlin(D + timedelta(days=1), 0, 30), 50.0)
    session.flush()
    assert compute_day(session, D, BERLIN, NO_WORK)["hrv_ms"] is None


def test_sleep_session_ending_on_d_counts_for_d(session: Session) -> None:
    # Ends D 00:30 Berlin (= D-1 23:30 UTC): counts for D, not D-1.
    add_sleep(session, berlin(D, 0, 30), 90.0)
    # Ends D-1 23:59 Berlin: counts for D-1.
    add_sleep(session, berlin(ago(1), 23, 59), 30.0)
    # Main night ending D 06:45.
    add_sleep(session, berlin(D, 6, 45), 375.0)
    session.flush()
    # (90 + 375) / 60 = 7.75
    assert compute_day(session, D, BERLIN, NO_WORK)["sleep_h"] == pytest.approx(7.75)
    assert compute_day(session, ago(1), BERLIN, NO_WORK)["sleep_h"] == pytest.approx(0.5)


def test_sleep_rounded_to_two_decimals(session: Session) -> None:
    add_sleep(session, berlin(D, 7, 0), 437.0)  # 7.28333.. -> 7.28
    session.flush()
    assert compute_day(session, D, BERLIN, NO_WORK)["sleep_h"] == pytest.approx(7.28)


def test_rhr_mean(session: Session) -> None:
    add_sample(session, "resting_hr", berlin(D, 0, 0), 54.0)
    add_sample(session, "resting_hr", berlin(D, 23, 0), 57.0)
    add_sample(session, "resting_hr", berlin(D + timedelta(days=1), 0, 0), 90.0)
    session.flush()
    assert compute_day(session, D, BERLIN, NO_WORK)["rhr"] == pytest.approx(55.5)


def test_rhr_rounded_to_one_decimal(session: Session) -> None:
    for v in (54.0, 55.0, 55.0):
        add_sample(session, "resting_hr", berlin(D, 12, 0), v)
    session.flush()
    # 164 / 3 = 54.666.. -> 54.7
    assert compute_day(session, D, BERLIN, NO_WORK)["rhr"] == pytest.approx(54.7)


def test_steps_sum_by_local_day(session: Session) -> None:
    add_sample(session, "steps", berlin(D, 0, 30), 1000.0)  # D-1 23:30 UTC
    add_sample(session, "steps", berlin(D, 18, 0), 2500.0)
    add_sample(session, "steps", berlin(D + timedelta(days=1), 0, 10), 4000.0)  # D 23:10 UTC
    add_sample(session, "steps", berlin(ago(1), 23, 50), 300.0)
    session.flush()
    v = compute_day(session, D, BERLIN, NO_WORK)
    assert v["steps"] == 3500
    assert isinstance(v["steps"], int)


def test_other_metrics_do_not_leak(session: Session) -> None:
    add_sample(session, "heart_rate", berlin(D, 7, 0), 120.0)
    add_sample(session, "active_energy", berlin(D, 7, 0), 500.0)
    session.flush()
    v = compute_day(session, D, BERLIN, NO_WORK)
    assert v["hrv_ms"] is None
    assert v["rhr"] is None
    assert v["steps"] is None


def _calendar_day(session: Session) -> None:
    add_event(session, berlin(D, 9), berlin(D, 10), calendar="Arbeit")
    add_event(session, berlin(D, 9, 30), berlin(D, 11), calendar="Privat")
    add_event(session, berlin(ago(1), 23), berlin(D, 1), calendar="Arbeit")  # clipped: 1 h
    add_all_day(session, D, calendar="Arbeit")  # excluded
    add_event(session, berlin(D + timedelta(days=1), 9), berlin(D + timedelta(days=1), 12))
    add_event(session, berlin(ago(1), 9), berlin(ago(1), 12))
    session.flush()


def test_calendar_hours_and_meetings(session: Session) -> None:
    _calendar_day(session)
    v = compute_day(session, D, BERLIN, NO_WORK)
    # union: 00:00-01:00 + 09:00-11:00 = 3 h
    assert v["cal_h"] == pytest.approx(3.0)
    # three non-all-day events overlap D
    assert v["meetings"] == 3
    assert v["work_h"] == 0.0


def test_work_hours_only_from_work_calendars(session: Session) -> None:
    _calendar_day(session)
    v = compute_day(session, D, BERLIN, ["Arbeit"])
    # Arbeit: 09:00-10:00 + 00:00-01:00 = 2 h (all-day excluded)
    assert v["work_h"] == pytest.approx(2.0)
    assert v["cal_h"] == pytest.approx(3.0)
    both = compute_day(session, D, BERLIN, ["Arbeit", "Privat"])
    assert both["work_h"] == pytest.approx(3.0)
    other = compute_day(session, D, BERLIN, ["Uni"])
    assert other["work_h"] == 0.0


def test_calendar_hours_rounded_to_two_decimals(session: Session) -> None:
    add_event(session, berlin(D, 9), berlin(D, 9, 20))  # 0.3333.. h
    session.flush()
    assert compute_day(session, D, BERLIN, NO_WORK)["cal_h"] == pytest.approx(0.33)


def test_workout_minutes(session: Session) -> None:
    add_workout(session, berlin(D, 7, 0), 45.0)
    add_workout(session, berlin(D, 18, 0), 30.0)
    add_workout(session, berlin(ago(1), 23, 30), 60.0)  # starts on D-1
    session.flush()
    assert compute_day(session, D, BERLIN, NO_WORK)["workout_min"] == pytest.approx(75.0)


def test_stress_energy_mean(session: Session) -> None:
    add_checkin(session, berlin(D, 8, 0), 2, 4)
    add_checkin(session, berlin(D, 20, 0), 3, 3)
    add_checkin(session, berlin(D, 23, 30), 5, 1)  # D 22:30 UTC
    add_checkin(session, berlin(D + timedelta(days=1), 0, 30), 1, 5)  # D 23:30 UTC: next day
    session.flush()
    v = compute_day(session, D, BERLIN, NO_WORK)
    assert v["stress"] == pytest.approx(3.3)  # 10/3
    assert v["energy"] == pytest.approx(2.7)  # 8/3


# --- DST days ---------------------------------------------------------------------------


def test_spring_forward_day(session: Session) -> None:
    d = date(2026, 3, 29)
    add_event(session, berlin(d, 0), berlin(d, 5))  # 4 real hours
    add_sample(session, "steps", berlin(d, 23, 30), 100.0)  # 21:30 UTC -> d
    add_sample(session, "steps", berlin(d, 1, 30), 10.0)  # 00:30 UTC -> d
    add_sample(session, "steps", berlin(d + timedelta(days=1), 0, 30), 1000.0)  # next day
    session.flush()
    v = compute_day(session, d, BERLIN, NO_WORK)
    assert v["cal_h"] == pytest.approx(4.0)
    assert v["steps"] == 110


def test_fall_back_day(session: Session) -> None:
    d = date(2026, 10, 25)
    add_event(session, berlin(d, 0), berlin(d, 4))  # 5 real hours
    add_sample(session, "steps", datetime(2026, 10, 24, 22, 30, tzinfo=UTC), 7.0)  # 00:30 CEST
    add_sample(session, "steps", datetime(2026, 10, 25, 22, 30, tzinfo=UTC), 70.0)  # 23:30 CET
    add_sample(session, "steps", datetime(2026, 10, 25, 23, 0, tzinfo=UTC), 700.0)  # 26th
    session.flush()
    v = compute_day(session, d, BERLIN, NO_WORK)
    assert v["cal_h"] == pytest.approx(5.0)
    assert v["steps"] == 77


def test_recompute_all_over_dst_has_one_row_per_local_day(session: Session) -> None:
    days = [date(2026, 3, 27) + timedelta(days=k) for k in range(4)]  # 27..30
    for d in days:
        add_sample(session, "steps", berlin(d, 0, 30), 1000.0)
        add_sample(session, "steps", berlin(d, 23, 30), 1.0)
    session.flush()
    now = berlin(days[-1], 23, 45)
    n = recompute_all(session, now)
    assert n == 4
    assert [r.date for r in rows(session)] == days
    assert all(r.steps == 1001 for r in rows(session))


# --- recompute / readiness ---------------------------------------------------------------


def _full_day(session: Session, d: date, hrv: float = 50.0, rhr: float = 55.0) -> None:
    add_sample(session, "hrv", berlin(d, 7, 0), hrv)
    add_sample(session, "resting_hr", berlin(d, 12, 0), rhr)
    add_sleep(session, berlin(d, 6, 30), 444.0)  # 7.4 h
    add_sample(session, "steps", berlin(d, 12, 0), 8000.0)


def test_recompute_all_bounded_for_ancient_sample(session: Session) -> None:
    add_sample(session, "steps", datetime(1970, 1, 1, 12, tzinfo=UTC), 1.0)
    add_sample(session, "steps", berlin(D, 12), 500.0)
    session.flush()
    n = recompute_all(session, berlin(D, 21))
    assert n == MAX_RECOMPUTE_DAYS + 1
    dates = [r.date for r in rows(session)]
    assert dates[0] == D - timedelta(days=MAX_RECOMPUTE_DAYS)
    assert dates[-1] == D
    assert len(dates) == MAX_RECOMPUTE_DAYS + 1
    assert row(session, D).steps == 500


def test_recompute_days_clamps_ancient_day(session: Session) -> None:
    n = recompute_days(session, [date(1970, 1, 1)], berlin(D, 21))
    assert n == MAX_RECOMPUTE_DAYS + 1
    assert rows(session)[0].date == D - timedelta(days=MAX_RECOMPUTE_DAYS)


def test_recompute_all_ignores_non_analytics_metrics_for_start(session: Session) -> None:
    add_sample(session, "heart_rate", berlin(ago(10), 12), 80.0)  # not an analytics metric
    add_sample(session, "steps", berlin(D, 12), 500.0)
    session.flush()
    assert recompute_all(session, berlin(D, 21)) == 1
    assert [r.date for r in rows(session)] == [D]


def test_event_over_midnight_counts_for_every_touched_day(session: Session) -> None:
    add_event(session, berlin(ago(2), 22), berlin(D, 2), calendar="Arbeit")  # 3 days
    add_event(session, berlin(ago(1), 9), berlin(D, 0))  # ends exactly at midnight
    session.flush()
    recompute_days(session, [ago(3)], berlin(D, 21))
    session.flush()
    assert row(session, ago(3)).meetings == 0
    assert row(session, ago(2)).meetings == 1
    assert row(session, ago(2)).cal_h == pytest.approx(2.0)
    assert row(session, ago(1)).meetings == 2
    assert row(session, ago(1)).cal_h == pytest.approx(24.0)
    assert row(session, D).meetings == 1  # the midnight-ending event does not touch D
    assert row(session, D).cal_h == pytest.approx(2.0)


def test_empty_db_writes_nothing(session: Session) -> None:
    assert recompute_all(session, berlin(D, 21)) == 0
    session.flush()
    assert rows(session) == []


def test_readiness_none_with_nine_baseline_days(session: Session) -> None:
    for k in range(0, 10):  # D-9 .. D
        _full_day(session, ago(k))
    session.flush()
    assert recompute_all(session, berlin(D, 21)) == 10
    assert all(r.readiness is None for r in rows(session))


def test_readiness_set_with_ten_baseline_days(session: Session) -> None:
    for k in range(0, 11):  # D-10 .. D
        _full_day(session, ago(k))
    session.flush()
    assert recompute_all(session, berlin(D, 21)) == 11
    r = row(session, D)
    assert r.hrv_ms == pytest.approx(50.0)
    assert r.rhr == pytest.approx(55.0)
    assert r.sleep_h == pytest.approx(7.4)
    assert r.steps == 8000
    assert r.cal_h == 0.0
    # 62 + 0 + 0 - 0 - 0 = 62
    assert r.readiness == 62
    # D-1 only has 9 days before it -> None
    assert row(session, ago(1)).readiness is None


def test_readiness_hand_example_in_db(session: Session) -> None:
    for k in range(1, 11):  # baseline days D-10 .. D-1: hrv 50, rhr 55
        _full_day(session, ago(k))
    add_sample(session, "hrv", berlin(D, 7, 0), 45.0)
    add_sample(session, "resting_hr", berlin(D, 12, 0), 57.0)
    add_sleep(session, berlin(D, 6, 30), 384.0)  # 6.4 h
    add_event(session, berlin(D, 9), berlin(D, 15))  # 6 h
    session.flush()
    recompute_all(session, berlin(D, 21))
    # 62 + (45-50)*1.6 + (6.4-7.4)*9 - (57-55)*2 - (6-4)*2.5 = 62-8-9-4-5 = 36
    assert row(session, D).readiness == 36
    assert row(session, D).meetings == 1


def test_readiness_none_when_today_input_missing(session: Session) -> None:
    for k in range(1, 11):
        _full_day(session, ago(k))
    add_sample(session, "hrv", berlin(D, 7, 0), 50.0)
    add_sleep(session, berlin(D, 6, 30), 444.0)
    # no resting_hr on D
    session.flush()
    recompute_all(session, berlin(D, 21))
    assert row(session, D).rhr is None
    assert row(session, D).readiness is None


def test_computed_at_is_now(session: Session) -> None:
    _full_day(session, D)
    session.flush()
    now = berlin(D, 21)
    recompute_all(session, now)
    assert as_utc(row(session, D).computed_at) == now


def test_recompute_all_is_idempotent(session: Session) -> None:
    for k in range(0, 12):
        _full_day(session, ago(k))
    add_checkin(session, berlin(D, 20), 3, 4)
    session.flush()
    now = berlin(D, 21)
    first = recompute_all(session, now)
    session.flush()
    snap = snapshot(session)
    second = recompute_all(session, now)
    session.flush()
    assert first == second == 12
    assert snapshot(session) == snap
    assert session.execute(select(func.count()).select_from(DailySummary)).scalar_one() == 12


def test_recompute_days_refreshes_later_days(session: Session) -> None:
    for k in range(0, 11):  # D-10 .. D
        _full_day(session, ago(k))
    session.flush()
    now1 = berlin(D, 8)
    recompute_all(session, now1)
    session.flush()
    assert row(session, D).readiness == 62

    # A late HRV value arrives for D-1 morning: median(50, 60) = 55.
    add_sample(session, "hrv", berlin(ago(1), 8, 0), 60.0)
    session.flush()
    now2 = berlin(D, 21)
    written = recompute_days(session, [ago(1)], now2)
    session.flush()
    session.expire_all()
    # D-1 and D (all following days up to T)
    assert written == 2
    assert row(session, ago(1)).hrv_ms == pytest.approx(55.0)
    # baseHRV(D) = (9*50 + 55)/10 = 50.5 -> 62 + (50-50.5)*1.6 = 61.2 -> 61
    assert row(session, D).readiness == 61
    assert as_utc(row(session, D).computed_at) == now2
    assert as_utc(row(session, ago(1)).computed_at) == now2
    assert as_utc(row(session, ago(2)).computed_at) == now1


def test_recompute_days_counts_following_days(session: Session) -> None:
    for k in range(0, 6):
        _full_day(session, ago(k))
    session.flush()
    # D-3, D-2, D-1, D
    assert recompute_days(session, [ago(3)], berlin(D, 21)) == 4
    session.flush()
    assert [r.date for r in rows(session)] == [ago(3), ago(2), ago(1), D]


def test_recompute_days_unsorted_and_duplicate_input(session: Session) -> None:
    for k in range(0, 6):
        _full_day(session, ago(k))
    session.flush()
    # earliest is D-4 -> D-4..D = 5 days, each written once
    assert recompute_days(session, [ago(1), ago(4), ago(1)], berlin(D, 21)) == 5


def test_recompute_days_twice_same_rows(session: Session) -> None:
    for k in range(0, 4):
        _full_day(session, ago(k))
    session.flush()
    now = berlin(D, 21)
    recompute_days(session, [ago(3)], now)
    session.flush()
    snap = snapshot(session)
    recompute_days(session, [ago(3)], now)
    session.flush()
    assert snapshot(session) == snap


def test_recompute_does_not_touch_samples(session: Session) -> None:
    """Recompute must only write daily_summary (no side effects on raw data)."""
    _full_day(session, D)
    session.flush()
    before = session.execute(select(func.count()).select_from(Sample)).scalar_one()
    recompute_all(session, berlin(D, 21))
    session.flush()
    assert session.execute(select(func.count()).select_from(Sample)).scalar_one() == before


def test_recompute_uses_work_calendars_setting(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.conftest import clear_settings_cache

    monkeypatch.setenv("WORK_CALENDARS", "Arbeit, Uni")
    clear_settings_cache()
    add_event(session, berlin(D, 9), berlin(D, 11), calendar="Arbeit")
    add_event(session, berlin(D, 13), berlin(D, 14), calendar="Uni")
    add_event(session, berlin(D, 15), berlin(D, 16), calendar="Privat")
    session.flush()
    recompute_all(session, berlin(D, 21))
    r = row(session, D)
    assert r.work_h == pytest.approx(3.0)
    assert r.cal_h == pytest.approx(4.0)
    assert r.meetings == 3


def test_recompute_without_work_calendars_gives_zero(session: Session) -> None:
    add_event(session, berlin(D, 9), berlin(D, 11), calendar="Arbeit")
    session.flush()
    recompute_all(session, berlin(D, 21))
    assert row(session, D).work_h == 0.0
    assert row(session, D).cal_h == pytest.approx(2.0)


# --- seed data -----------------------------------------------------------------------

SEED_TODAY = date(2026, 12, 3)


def test_seed_fills_daily_summary(session: Session) -> None:
    from scripts.seed_testdata import seed

    seed(session, days=60, seed=7, today=SEED_TODAY)
    session.commit()
    all_rows = rows(session)
    assert len(all_rows) == 60
    assert [r.date for r in all_rows] == [SEED_TODAY - timedelta(days=k) for k in range(59, -1, -1)]
    today = row(session, SEED_TODAY)
    assert today.hrv_ms == pytest.approx(41.0)
    assert today.readiness is not None
    assert 5 <= today.readiness <= 99
    # The first 10 days have < 10 baseline days -> no readiness.
    assert all(r.readiness is None for r in all_rows[:10])
    assert all(r.readiness is not None for r in all_rows[10:])


def test_seed_summary_ends_on_seed_today(session: Session) -> None:
    """Upcoming calendar events (today+1..+7) must not create future summary rows."""
    from scripts.seed_testdata import seed

    today = date(2026, 4, 1)
    seed(session, days=10, seed=3, today=today)
    session.commit()
    assert [r.date for r in rows(session)] == [today - timedelta(days=k) for k in range(9, -1, -1)]
