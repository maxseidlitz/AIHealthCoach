"""HAE <-> iOS dedupe (plan M7 G2; brief §7.2).

Rules from docs/loop/m7-plan.md ("Dedupe"): iOS wins. An HAE row (``source="hae"``) counts as
replaced if an iOS row of the *same metric* exists whose interval (+/- 60 s tolerance, both
bounds inclusive) overlaps the HAE interval; sleep sessions: overlap > 50 % of the shorter
session; workouts: same type (case-insensitive) and start within 5 min (inclusive). Replaced
HAE rows are deleted, in both import directions (``hae_first``: iOS import removes them;
``ios_first``: the HAE import never writes them). Values are never compared. Everything runs
through the two HTTP endpoints. All data is synthetic.

Assumption (inclusive bounds): exactly 60 s / exactly 5 min counts as overlap/match, one
second more does not.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models import Sample, SleepSession, Workout
from tests.ingest.helpers import TEST_TOKEN
from tests.ingest.ios_helpers import (
    DAY,
    at,
    aware,
    hae_heart_rate_payload,
    hae_metric_payload,
    hae_sleep_payload,
    hae_steps_payload,
    hae_workout_payload,
    ios_payload,
    post_hae,
    post_ios,
    rows,
    sample,
    sleep_session,
    steps,
    summary,
    workout,
)


@pytest.fixture(autouse=True)
def _token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("INGEST_TOKEN", TEST_TOKEN)
    get_settings.cache_clear()


@pytest.fixture(params=["hae_first", "ios_first"])
def run(request: pytest.FixtureRequest, client: TestClient) -> Callable[[Any, Any], None]:
    """Import an HAE and an iOS payload in the parametrized order."""

    def _run(hae: Any, ios: Any) -> None:
        order = [("hae", hae), ("ios", ios)]
        if request.param == "ios_first":
            order.reverse()
        for kind, body in order:
            r = post_hae(client, body) if kind == "hae" else post_ios(client, body)
            assert r.status_code == 202

    return _run


def _hae_starts(
    session: Session, model: type[Sample] | type[Workout] | type[SleepSession]
) -> list[datetime]:
    return sorted(aware(r.start) for r in rows(session, model, "hae"))


# --- steps / samples: +/- 60 s tolerance -------------------------------------------------

# iOS steps bucket 10:00:00 ... 10:10:00; HAE point (start = end) at the given time.
_STEP_CASES = [
    (at(10, 5), True),  # inside
    (at(10, 0), True),  # on the start
    (at(10, 10), True),  # on the end
    (at(10, 11, 0), True),  # exactly 60 s after the end
    (at(10, 11, 1), False),  # 61 s after the end
    (at(9, 59, 0), True),  # exactly 60 s before the start
    (at(9, 58, 59), False),  # 61 s before the start
    (at(14), False),  # far away
]


@pytest.mark.parametrize(("hae_at", "replaced"), _STEP_CASES)
def test_steps_tolerance_is_60_seconds_inclusive(
    run: Callable[[Any, Any], None],
    session: Session,
    hae_at: datetime,
    replaced: bool,
) -> None:
    run(
        hae_steps_payload((hae_at, 321)),
        ios_payload(samples=[steps("ios-1", at(10), at(10, 10), 5000)]),
    )

    assert len(rows(session, Sample, "ios")) == 1
    assert len(rows(session, Sample, "hae")) == (0 if replaced else 1)


# Zero-length iOS HRV sample at 05:31:00.
@pytest.mark.parametrize(
    ("hae_at", "replaced"),
    [
        (at(5, 31, 0), True),
        (at(5, 32, 0), True),  # +60 s
        (at(5, 32, 1), False),  # +61 s
        (at(5, 30, 0), True),  # -60 s
        (at(5, 29, 59), False),  # -61 s
    ],
)
def test_point_samples_tolerance_is_60_seconds_inclusive(
    run: Callable[[Any, Any], None],
    session: Session,
    hae_at: datetime,
    replaced: bool,
) -> None:
    run(
        hae_metric_payload("heart_rate_variability", "ms", (hae_at, 41.0)),
        ios_payload(samples=[sample("hrv", "ios-hrv", at(5, 31), 48.2, "ms")]),
    )

    assert len(rows(session, Sample, "ios")) == 1
    assert len(rows(session, Sample, "hae")) == (0 if replaced else 1)


def test_values_are_not_compared_only_overlap(
    run: Callable[[Any, Any], None], session: Session
) -> None:
    # HAE reports an hourly bucket total, iOS a single small step sample: values differ a lot.
    run(
        hae_steps_payload((at(10, 3), 4000)),
        ios_payload(samples=[steps("ios-1", at(10, 2), at(10, 4), 12)]),
    )

    assert rows(session, Sample, "hae") == []
    assert [s.value for s in rows(session, Sample, "ios")] == [12]


def test_different_metric_is_not_replaced(
    run: Callable[[Any, Any], None], session: Session
) -> None:
    run(
        hae_heart_rate_payload(at(10, 5), 70),
        ios_payload(samples=[steps("ios-1", at(10), at(10, 10), 500)]),
    )

    assert len(rows(session, Sample, "hae")) == 1
    assert len(rows(session, Sample, "ios")) == 1


def test_hae_rows_without_overlap_stay_and_overlapping_ones_go(
    run: Callable[[Any, Any], None], session: Session
) -> None:
    run(
        hae_steps_payload((at(8), 400), (at(12, 5), 650), (at(15), 600)),
        ios_payload(samples=[steps("ios-1", at(12), at(12, 10), 700)]),
    )

    assert _hae_starts(session, Sample) == [at(8), at(15)]
    assert len(rows(session, Sample, "ios")) == 1


def test_hae_on_other_day_is_untouched(run: Callable[[Any, Any], None], session: Session) -> None:
    run(
        hae_steps_payload((at(10, 5, days=-1), 111)),
        ios_payload(samples=[steps("ios-1", at(10), at(10, 10), 500)]),
    )

    assert _hae_starts(session, Sample) == [at(10, 5, days=-1)]


def test_one_ios_row_replaces_several_hae_rows(
    run: Callable[[Any, Any], None], session: Session
) -> None:
    run(
        hae_steps_payload((at(10, 1), 10), (at(10, 4), 20), (at(10, 9), 30)),
        ios_payload(samples=[steps("ios-1", at(10), at(10, 10), 60)]),
    )

    assert rows(session, Sample, "hae") == []


# --- daily_summary: steps are not counted twice --------------------------------------------


def test_steps_not_double_counted_in_daily_summary(
    run: Callable[[Any, Any], None], session: Session
) -> None:
    # HAE: 400 + 650 + 600; iOS: 700 replaces the 12:00 HAE bucket -> 400 + 700 + 600 = 1700
    # (without dedupe: 400 + 650 + 600 + 700 = 2350).
    run(
        hae_steps_payload((at(8), 400), (at(12, 5), 650), (at(15), 600)),
        ios_payload(samples=[steps("ios-1", at(12), at(12, 10), 700)]),
    )

    day = summary(session, DAY)
    assert day is not None
    assert day.steps == 1700


def test_fully_covered_hae_day_counts_only_ios_steps(
    run: Callable[[Any, Any], None], session: Session
) -> None:
    run(
        hae_steps_payload((at(8, 2), 400), (at(9, 2), 500)),
        ios_payload(
            samples=[steps("ios-1", at(8), at(8, 10), 390), steps("ios-2", at(9), at(9, 10), 480)]
        ),
    )

    day = summary(session, DAY)
    assert day is not None
    assert day.steps == 870


def test_hae_import_after_ios_does_not_change_summary_for_covered_buckets(
    client: TestClient, session: Session
) -> None:
    assert (
        post_ios(client, ios_payload(samples=[steps("i", at(10), at(10, 10), 300)])).status_code
        == 202
    )
    before = summary(session, DAY)
    assert before is not None and before.steps == 300

    assert post_hae(client, hae_steps_payload((at(10, 5), 999))).status_code == 202

    after = summary(session, DAY)
    assert after is not None and after.steps == 300


def test_ios_import_after_hae_recomputes_summary_down(client: TestClient, session: Session) -> None:
    assert post_hae(client, hae_steps_payload((at(10, 5), 999))).status_code == 202
    before = summary(session, DAY)
    assert before is not None and before.steps == 999

    assert (
        post_ios(client, ios_payload(samples=[steps("i", at(10), at(10, 10), 300)])).status_code
        == 202
    )

    after = summary(session, DAY)
    assert after is not None and after.steps == 300


# --- sleep: overlap > 50 % of the shorter session -----------------------------------------

# iOS session 22:00 (prev day) ... 06:00 = 480 min.
_IOS_SLEEP = (at(-2), at(6))


@pytest.mark.parametrize(
    ("hae_start", "hae_end", "replaced"),
    [
        (at(-2), at(6), True),  # identical
        (at(-1), at(7), True),  # 420 / 480 = 87.5 %
        (at(-2, 5), at(5, 55), True),  # contained
        (at(0, 0), at(1, 0), True),  # short nap fully inside: 100 % of the shorter one
        (at(1, 59), at(9, 59), True),  # 241 / 480 = 50.2 % > 50 %
        (at(2), at(10), False),  # 240 / 480 = exactly 50 %
        (at(2, 1), at(10, 1), False),  # 239 / 480 = 49.8 %
        (at(5), at(13), False),  # 60 / 480 = 12.5 %
        (at(7), at(8), False),  # starts right after the iOS session
        (at(8, days=-1), at(14, days=-1), False),  # previous day, no overlap
    ],
)
def test_sleep_overlap_more_than_half_of_shorter_session(
    run: Callable[[Any, Any], None],
    session: Session,
    hae_start: datetime,
    hae_end: datetime,
    replaced: bool,
) -> None:
    run(
        hae_sleep_payload(hae_start, hae_end),
        ios_payload(sleeps=[sleep_session("ios-s", *_IOS_SLEEP, asleep=420)]),
    )

    assert len(rows(session, SleepSession, "ios")) == 1
    assert len(rows(session, SleepSession, "hae")) == (0 if replaced else 1)


def test_sleep_not_double_counted_in_daily_summary(
    run: Callable[[Any, Any], None], session: Session
) -> None:
    run(
        hae_sleep_payload(at(-1), at(7)),  # 8 h, would add 8 h to the wake-up day
        ios_payload(sleeps=[sleep_session("ios-s", at(-2), at(6), asleep=420)]),
    )

    day = summary(session, DAY)
    assert day is not None
    assert day.sleep_h == pytest.approx(7.0)  # only the iOS session (420 min)


# --- workouts: same type (case-insensitive) and start within 5 min ------------------------


@pytest.mark.parametrize(
    ("hae_name", "hae_start", "replaced"),
    [
        ("Running", at(7), True),  # same start
        ("running", at(7), True),  # case-insensitive
        ("RUNNING", at(7, 2), True),
        ("Running", at(7, 5, 0), True),  # exactly +5 min
        ("Running", at(7, 5, 1), False),  # 5 min 1 s
        ("Running", at(6, 55, 0), True),  # exactly -5 min
        ("Running", at(6, 54, 59), False),
        ("Cycling", at(7), False),  # other type
        ("Running", at(15), False),  # other time
    ],
)
def test_workout_same_type_and_start_within_5_minutes(
    run: Callable[[Any, Any], None],
    session: Session,
    hae_name: str,
    hae_start: datetime,
    replaced: bool,
) -> None:
    run(
        hae_workout_payload("hae-w-1", hae_name, hae_start, hae_start + timedelta(minutes=40)),
        ios_payload(workouts=[workout("ios-w", "running", at(7), at(7, 42))]),
    )

    assert len(rows(session, Workout, "ios")) == 1
    assert len(rows(session, Workout, "hae")) == (0 if replaced else 1)


def test_workout_not_double_counted_in_daily_summary(
    run: Callable[[Any, Any], None], session: Session
) -> None:
    run(
        hae_workout_payload("hae-w-1", "Running", at(7, 1), at(7, 44), duration_min=42.5),
        ios_payload(workouts=[workout("ios-w", "Running", at(7), at(7, 43), duration_min=42.5)]),
    )

    day = summary(session, DAY)
    assert day is not None
    assert day.workout_min == pytest.approx(42.5)


def test_unmatched_hae_workout_stays_and_counts(
    run: Callable[[Any, Any], None], session: Session
) -> None:
    run(
        hae_workout_payload("hae-w-1", "Cycling", at(17), at(18), duration_min=60),
        ios_payload(workouts=[workout("ios-w", "Running", at(7), at(7, 40), duration_min=40)]),
    )

    day = summary(session, DAY)
    assert day is not None
    assert day.workout_min == pytest.approx(100.0)


# --- iOS deletion does not bring the HAE row back ------------------------------------------


def test_ios_deleted_does_not_restore_replaced_hae_row(
    client: TestClient, session: Session
) -> None:
    assert post_hae(client, hae_steps_payload((at(10, 5), 999))).status_code == 202
    assert (
        post_ios(client, ios_payload(samples=[steps("i", at(10), at(10, 10), 300)])).status_code
        == 202
    )
    assert rows(session, Sample, "hae") == []

    assert post_ios(client, ios_payload(deleted=["i"])).status_code == 202

    assert rows(session, Sample, "hae") == []
    assert rows(session, Sample, "ios") == []
    day = summary(session, DAY)
    assert day is not None
    assert day.steps is None


def test_ios_deleted_does_not_restore_replaced_hae_sleep_and_workout(
    client: TestClient, session: Session
) -> None:
    assert post_hae(client, hae_sleep_payload(at(-1), at(7))).status_code == 202
    assert (
        post_hae(client, hae_workout_payload("hw", "Running", at(7, 1), at(7, 40))).status_code
        == 202
    )
    body = ios_payload(
        sleeps=[sleep_session("s", at(-2), at(6))],
        workouts=[workout("w", "Running", at(7), at(7, 40))],
    )
    assert post_ios(client, body).status_code == 202

    assert post_ios(client, ios_payload(deleted=["s", "w"])).status_code == 202

    assert rows(session, SleepSession) == []
    assert rows(session, Workout) == []


# --- idempotence ---------------------------------------------------------------------------


def _all_payloads() -> tuple[dict[str, Any], dict[str, Any]]:
    hae_body = hae_steps_payload((at(8), 400), (at(12, 5), 650))
    ios_body = ios_payload(
        samples=[steps("ios-1", at(12), at(12, 10), 700)],
        sleeps=[sleep_session("ios-s", at(-2), at(6), asleep=420)],
        workouts=[workout("ios-w", "Running", at(7), at(7, 43))],
    )
    return hae_body, ios_body


def test_repeated_imports_in_both_directions_are_idempotent(
    client: TestClient, session: Session
) -> None:
    hae_body, ios_body = _all_payloads()
    hae_body["data"]["metrics"].append(hae_sleep_payload(at(-1), at(7))["data"]["metrics"][0])
    hae_body["data"]["workouts"] = hae_workout_payload("hw", "Running", at(7, 1), at(7, 44))[
        "data"
    ]["workouts"]

    for _ in range(3):
        assert post_hae(client, hae_body).status_code == 202
        assert post_ios(client, ios_body).status_code == 202

    # HAE: only the 08:00 steps bucket survives; iOS rows are untouched.
    assert _hae_starts(session, Sample) == [at(8)]
    assert rows(session, SleepSession, "hae") == []
    assert rows(session, Workout, "hae") == []
    assert len(rows(session, Sample, "ios")) == 1
    assert len(rows(session, SleepSession, "ios")) == 1
    assert len(rows(session, Workout, "ios")) == 1
    day = summary(session, DAY)
    assert day is not None
    assert day.steps == 1100  # 400 + 700
    assert day.sleep_h == pytest.approx(7.0)
    assert day.workout_min == pytest.approx(42.5)


def test_hae_resend_with_grown_values_keeps_non_overlapping_row_updated(
    client: TestClient, session: Session
) -> None:
    # HAE resends the current day with growing values; the non-overlapping bucket is updated
    # in place, the replaced bucket stays away.
    assert (
        post_ios(client, ios_payload(samples=[steps("i", at(12), at(12, 10), 700)])).status_code
        == 202
    )
    assert post_hae(client, hae_steps_payload((at(8), 400), (at(12, 5), 650))).status_code == 202
    assert post_hae(client, hae_steps_payload((at(8), 450), (at(12, 5), 700))).status_code == 202

    assert [s.value for s in rows(session, Sample, "hae")] == [450]
    day = summary(session, DAY)
    assert day is not None
    assert day.steps == 1150


# --- interval length caps (ios.py MAX_*_SPAN) ------------------------------------------


def test_overlong_ios_interval_is_dropped_and_does_not_delete_hae_rows(
    client: TestClient, session: Session
) -> None:
    assert post_hae(client, hae_steps_payload((at(10), 100))).status_code == 202
    huge = sample("steps", "ios-huge", aware(datetime(2000, 1, 1)), 1, "count", at(23, 59))

    assert post_ios(client, ios_payload(samples=[huge])).status_code == 202

    assert rows(session, Sample, "ios") == []
    assert len(rows(session, Sample, "hae")) == 1


@pytest.mark.parametrize(
    ("span", "kept"),
    [(timedelta(hours=24), True), (timedelta(hours=24, seconds=1), False)],
)
def test_sample_span_limit_is_24h(
    client: TestClient, session: Session, span: timedelta, kept: bool
) -> None:
    start = at(0)
    body = ios_payload(samples=[steps("u-span", start, start + span, 10)])

    assert post_ios(client, body).status_code == 202
    assert len(rows(session, Sample, "ios")) == (1 if kept else 0)


@pytest.mark.parametrize(
    ("span", "kept"),
    [(timedelta(hours=24), True), (timedelta(hours=24, seconds=1), False)],
)
def test_sleep_span_limit_is_24h(
    client: TestClient, session: Session, span: timedelta, kept: bool
) -> None:
    start = at(0)
    body = ios_payload(sleeps=[sleep_session("s-span", start, start + span)])

    assert post_ios(client, body).status_code == 202
    assert len(rows(session, SleepSession, "ios")) == (1 if kept else 0)


@pytest.mark.parametrize(
    ("span", "kept"),
    [(timedelta(hours=48), True), (timedelta(hours=48, seconds=1), False)],
)
def test_workout_span_limit_is_48h(
    client: TestClient, session: Session, span: timedelta, kept: bool
) -> None:
    start = at(0)
    body = ios_payload(workouts=[workout("w-span", "Hiking", start, start + span)])

    assert post_ios(client, body).status_code == 202
    assert len(rows(session, Workout, "ios")) == (1 if kept else 0)
