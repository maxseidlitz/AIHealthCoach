"""Rules -> insights (brief §8, plan M1 B4/B6).

dedupe_key = f"{rule}:{T.isoformat()}" with T = local (Europe/Berlin) date of ``now``;
at most one insight per rule and day. Thresholds from the plan's rules table.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.analytics.rules import RULES, SUMMARY_LOOKBACK_DAYS, evaluate_rules
from app.db.models import CalendarEvent, Insight
from tests.analytics.factories import (
    BERLIN,
    add_checkin,
    add_event,
    add_health_check,
    add_summary,
    berlin,
)

T = date(2026, 12, 3)
NOON = berlin(T, 12)  # before 19:00 -> missing_checkin never fires at NOON


def ago(n: int) -> date:
    return T - timedelta(days=n)


def plus(n: int) -> date:
    return T + timedelta(days=n)


def by_kind(insights: list[Insight]) -> dict[str, Insight]:
    out: dict[str, Insight] = {}
    for i in insights:
        assert i.kind not in out, f"duplicate insight for rule {i.kind}"
        out[i.kind] = i
    return out


def stored(session: Session) -> list[Insight]:
    session.flush()
    return list(session.execute(select(Insight).order_by(Insight.id)).scalars())


def insight_count(session: Session) -> int:
    session.flush()
    return int(session.execute(select(func.count()).select_from(Insight)).scalar_one())


def _assert_insight(i: Insight, kind: str, severity: str, day: date = T) -> None:
    assert i.kind == kind
    assert i.severity == severity
    assert i.dedupe_key == f"{kind}:{day.isoformat()}"
    assert i.title.strip()
    assert i.body.strip()
    assert i.delivered_at is None


# --- empty DB -------------------------------------------------------------------------


def test_empty_db_creates_nothing_before_19(session: Session) -> None:
    assert evaluate_rules(session, NOON) == []
    assert insight_count(session) == 0


def test_empty_db_after_19_only_missing_checkin(session: Session) -> None:
    got = by_kind(evaluate_rules(session, berlin(T, 20)))
    assert set(got) == {"missing_checkin"}
    _assert_insight(got["missing_checkin"], "missing_checkin", "low")


# --- hrv_streak -----------------------------------------------------------------------


def _hrv_streak_summaries(session: Session, low_days: int) -> None:
    """T-30..T: 50 ms, except T and the ``low_days - 1`` days before it at 40 ms.

    baseHRV(T) over T-30..T-1 = (50*(31-low_days) + 40*(low_days-1)) / 30 >= 48.3
    (for low_days <= 6), so 40 < base - 3 and 50 is not -> streak == low_days.
    """
    for k in range(0, 31):
        add_summary(session, ago(k), hrv_ms=40.0 if k < low_days else 50.0)
    session.flush()


@pytest.mark.parametrize(
    ("streak", "severity"),
    [(2, None), (3, "medium"), (4, "medium"), (5, "high"), (6, "high")],
)
def test_hrv_streak_threshold_and_severity(
    session: Session, streak: int, severity: str | None
) -> None:
    _hrv_streak_summaries(session, streak)
    got = by_kind(evaluate_rules(session, NOON))
    if severity is None:
        assert "hrv_streak" not in got
    else:
        _assert_insight(got["hrv_streak"], "hrv_streak", severity)


def test_hrv_streak_needs_baseline(session: Session) -> None:
    # only 9 summary days before T -> no baseline -> streak 0
    for k in range(0, 10):
        add_summary(session, ago(k), hrv_ms=20.0)
    session.flush()
    assert "hrv_streak" not in by_kind(evaluate_rules(session, NOON))


# --- sleep_debt -----------------------------------------------------------------------


def test_sleep_debt_fires_at_three_hours(session: Session) -> None:
    # 3 x (7.5 - 6.5) = 3.0 h
    for k in range(0, 3):
        add_summary(session, ago(k), sleep_h=6.5)
    session.flush()
    got = by_kind(evaluate_rules(session, NOON))
    _assert_insight(got["sleep_debt"], "sleep_debt", "medium")


def test_sleep_debt_below_three_hours(session: Session) -> None:
    # 1.0 + 1.0 + 0.9 = 2.9 h
    add_summary(session, T, sleep_h=6.5)
    add_summary(session, ago(1), sleep_h=6.5)
    add_summary(session, ago(2), sleep_h=6.6)
    add_summary(session, ago(7), sleep_h=3.0)  # outside the 7-day window
    session.flush()
    assert "sleep_debt" not in by_kind(evaluate_rules(session, NOON))


# --- heavy_week -----------------------------------------------------------------------


def test_heavy_week_fires_at_24_hours(session: Session) -> None:
    for k in range(1, 5):  # 4 x 6 h = 24 h
        add_event(session, berlin(plus(k), 8), berlin(plus(k), 14))
    session.flush()
    got = by_kind(evaluate_rules(session, NOON))
    _assert_insight(got["heavy_week"], "heavy_week", "medium")


def test_heavy_week_below_24_hours(session: Session) -> None:
    for k in range(1, 4):  # 3 x 6 h
        add_event(session, berlin(plus(k), 8), berlin(plus(k), 14))
    add_event(session, berlin(plus(4), 8), berlin(plus(4), 13, 59))  # 5 h 59 min
    add_event(session, berlin(T, 8), berlin(T, 18))  # today: not in preview
    add_event(session, berlin(plus(6), 8), berlin(plus(6), 18))  # day 6: not in preview
    add_event(session, berlin(plus(5), 0), berlin(plus(6), 0), all_day=True)  # all-day
    # overlapping duplicate on T+1 must not count twice
    add_event(session, berlin(plus(1), 9), berlin(plus(1), 10))
    session.flush()
    assert "heavy_week" not in by_kind(evaluate_rules(session, NOON))


# --- missing_checkin ------------------------------------------------------------------


def test_missing_checkin_not_before_19(session: Session) -> None:
    got = by_kind(evaluate_rules(session, berlin(T, 18, 59)))
    assert "missing_checkin" not in got


def test_missing_checkin_from_19(session: Session) -> None:
    got = by_kind(evaluate_rules(session, berlin(T, 19, 0)))
    _assert_insight(got["missing_checkin"], "missing_checkin", "low")


def test_missing_checkin_uses_local_time_not_utc(session: Session) -> None:
    # 18:30 UTC = 19:30 Berlin (winter) -> fires; 17:59 UTC = 18:59 Berlin -> not.
    assert "missing_checkin" not in by_kind(
        evaluate_rules(session, datetime(2026, 12, 3, 17, 59, tzinfo=UTC))
    )
    assert "missing_checkin" in by_kind(
        evaluate_rules(session, datetime(2026, 12, 3, 18, 30, tzinfo=UTC))
    )


def test_missing_checkin_not_when_checked_in_today(session: Session) -> None:
    add_checkin(session, berlin(T, 8), 2, 4)
    session.flush()
    assert "missing_checkin" not in by_kind(evaluate_rules(session, berlin(T, 21)))


def test_missing_checkin_local_midnight_checkin_counts_for_today(session: Session) -> None:
    # 00:30 Berlin on T = 23:30 UTC on T-1
    add_checkin(session, berlin(T, 0, 30), 2, 4)
    session.flush()
    assert "missing_checkin" not in by_kind(evaluate_rules(session, berlin(T, 21)))


def test_missing_checkin_yesterday_does_not_count(session: Session) -> None:
    add_checkin(session, berlin(ago(1), 23, 30), 2, 4)
    session.flush()
    assert "missing_checkin" in by_kind(evaluate_rules(session, berlin(T, 21)))


# --- missing_measurement --------------------------------------------------------------


def test_missing_measurement_open_and_overdue(session: Session) -> None:
    add_health_check(session, NOON - timedelta(minutes=1))
    session.flush()
    got = by_kind(evaluate_rules(session, NOON))
    _assert_insight(got["missing_measurement"], "missing_measurement", "low")


def test_missing_measurement_not_yet_due(session: Session) -> None:
    add_health_check(session, NOON + timedelta(minutes=1))
    add_health_check(session, NOON)  # due_at == now is not "< now"
    session.flush()
    assert "missing_measurement" not in by_kind(evaluate_rules(session, NOON))


@pytest.mark.parametrize("status", ["done", "expired"])
def test_missing_measurement_only_open_checks(session: Session, status: str) -> None:
    add_health_check(session, NOON - timedelta(days=1), status=status)
    session.flush()
    assert "missing_measurement" not in by_kind(evaluate_rules(session, NOON))


def test_missing_measurement_one_insight_for_several_checks(session: Session) -> None:
    add_health_check(session, NOON - timedelta(hours=3))
    add_health_check(session, NOON - timedelta(hours=1))
    session.flush()
    got = evaluate_rules(session, NOON)
    assert [i.kind for i in got].count("missing_measurement") == 1


# --- dedupe -------------------------------------------------------------------------


def test_second_evaluation_same_day_creates_nothing(session: Session) -> None:
    add_health_check(session, NOON - timedelta(hours=1))
    _hrv_streak_summaries(session, 3)
    first = evaluate_rules(session, berlin(T, 20))
    assert {i.kind for i in first} == {"missing_measurement", "hrv_streak", "missing_checkin"}
    n = insight_count(session)
    assert n == 3
    assert evaluate_rules(session, berlin(T, 22)) == []
    assert insight_count(session) == n


def test_next_day_creates_again(session: Session) -> None:
    add_health_check(session, NOON - timedelta(hours=1))
    session.flush()
    first = by_kind(evaluate_rules(session, NOON))
    _assert_insight(first["missing_measurement"], "missing_measurement", "low", T)
    nxt = by_kind(evaluate_rules(session, NOON + timedelta(days=1)))
    _assert_insight(nxt["missing_measurement"], "missing_measurement", "low", plus(1))
    keys = [i.dedupe_key for i in stored(session)]
    assert keys == ["missing_measurement:2026-12-03", "missing_measurement:2026-12-04"]


def test_day_boundary_is_local(session: Session) -> None:
    add_health_check(session, NOON - timedelta(hours=1))
    session.flush()
    # 23:30 UTC on Dec 3 is already Dec 4 in Berlin.
    late = by_kind(evaluate_rules(session, datetime(2026, 12, 3, 23, 30, tzinfo=UTC)))
    assert late["missing_measurement"].dedupe_key == "missing_measurement:2026-12-04"


def test_existing_dedupe_key_blocks_rule(session: Session) -> None:
    session.add(
        Insight(
            created_at=NOON - timedelta(hours=2),
            kind="missing_measurement",
            severity="low",
            title="vorhanden",
            body="vorhanden",
            dedupe_key=f"missing_measurement:{T.isoformat()}",
            delivered_at=None,
        )
    )
    add_health_check(session, NOON - timedelta(hours=1))
    session.flush()
    assert evaluate_rules(session, NOON) == []
    assert insight_count(session) == 1


def test_unrelated_key_with_same_date_does_not_block(session: Session) -> None:
    session.add(
        Insight(
            created_at=NOON - timedelta(hours=2),
            kind="other",
            severity="low",
            title="fremd",
            body="fremd",
            dedupe_key=f"x_missing_measurement:{T.isoformat()}",
            delivered_at=None,
        )
    )
    add_health_check(session, NOON - timedelta(hours=1))
    session.flush()
    got = by_kind(evaluate_rules(session, NOON))
    _assert_insight(got["missing_measurement"], "missing_measurement", "low")


def test_emitted_kinds_are_registered_rules(session: Session) -> None:
    for k in range(0, 3):
        add_summary(session, ago(k), sleep_h=6.5)
    add_health_check(session, NOON - timedelta(hours=1))
    session.flush()
    got = evaluate_rules(session, berlin(T, 20))
    assert got
    assert {i.kind for i in got} <= set(RULES)


def test_hrv_streak_with_long_history_outside_lookback(session: Session) -> None:
    # 200 days of history; only the last SUMMARY_LOOKBACK_DAYS + 1 are loaded.
    for k in range(SUMMARY_LOOKBACK_DAYS + 1, 200):
        add_summary(session, ago(k), hrv_ms=10.0)  # outside every rule window
    _hrv_streak_summaries(session, 3)
    got = by_kind(evaluate_rules(session, NOON))
    _assert_insight(got["hrv_streak"], "hrv_streak", "medium")


def test_returned_insights_are_persisted(session: Session) -> None:
    add_health_check(session, NOON - timedelta(hours=1))
    session.flush()
    got = evaluate_rules(session, NOON)
    assert [i.dedupe_key for i in stored(session)] == [i.dedupe_key for i in got]


def test_texts_are_deterministic(session: Session) -> None:
    add_health_check(session, NOON - timedelta(hours=1))
    _hrv_streak_summaries(session, 4)
    session.flush()
    now = berlin(T, 20)
    first = sorted((i.kind, i.severity, i.title, i.body) for i in evaluate_rules(session, now))
    for i in stored(session):
        session.delete(i)
    session.flush()
    second = sorted((i.kind, i.severity, i.title, i.body) for i in evaluate_rules(session, now))
    assert first
    assert first == second


# --- seed data ------------------------------------------------------------------------


def _preview_hours_from_events(session: Session, today: date) -> float:
    """Booked hours T+1..T+5 by local start day (seed events neither overlap nor cross
    midnight, so a plain sum equals the merged union from the plan)."""
    hours: dict[date, float] = defaultdict(float)
    for ev in session.execute(select(CalendarEvent)).scalars():
        if ev.all_day:
            continue
        start = ev.start.astimezone(BERLIN)
        hours[start.date()] += (ev.end - ev.start).total_seconds() / 3600
    return sum(hours[today + timedelta(days=k)] for k in range(1, 6))


def test_seed_data_fires_expected_rules(session: Session) -> None:
    from scripts.seed_testdata import seed

    seed(session, days=60, seed=7, today=T)
    session.commit()
    now = berlin(T, 20)
    got = by_kind(evaluate_rules(session, now))
    # HRV 47/45/43/41 on T-3..T vs. a ~49 ms baseline -> streak 3 -> medium.
    _assert_insight(got["hrv_streak"], "hrv_streak", "medium")
    # Seed: no check-in on today, open breathing check due today 18:15.
    _assert_insight(got["missing_checkin"], "missing_checkin", "low")
    _assert_insight(got["missing_measurement"], "missing_measurement", "low")
    # heavy_week per plan definition (calendar days T+1..T+5, threshold 24 h).
    expected_heavy = _preview_hours_from_events(session, T) >= 24.0
    assert ("heavy_week" in got) == expected_heavy
    # Same evening, second run: nothing new.
    assert evaluate_rules(session, berlin(T, 21)) == []
