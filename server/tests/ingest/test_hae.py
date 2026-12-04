"""HAE payload parsing and upsert (plan M2 C1, C2, C6; brief §7.1, §15 M2).

Expected values are derived by hand from docs/loop/m2-plan.md ("Festlegungen → HAE")
and docs/research/hae-format.md. Fixtures in ``tests/fixtures/hae/`` are synthetic
(sources listed in docs/research/hae-format.md). Times in the fixtures are ``+0100``
(CET), i.e. UTC = local - 1 h; local days are Europe/Berlin.
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import DailySummary, RawPayload, Sample, SleepSession, Workout
from app.ingest.hae import process_hae_payload, purge_raw_payloads
from tests.ingest.helpers import load_fixture, metric, metrics_payload, utc

NOW = utc(2025, 1, 16, 12)
D13 = date(2025, 1, 13)
D14 = date(2025, 1, 14)
D15 = date(2025, 1, 15)


def _samples(session: Session, metric_name: str) -> list[Sample]:
    session.expire_all()
    return list(
        session.scalars(
            select(Sample).where(Sample.metric == metric_name).order_by(Sample.start, Sample.value)
        )
    )


def _count(session: Session, model: type[Any]) -> int:
    session.expire_all()
    return int(session.execute(select(func.count()).select_from(model)).scalar_one())


def _sleeps(session: Session) -> list[SleepSession]:
    session.expire_all()
    return list(session.scalars(select(SleepSession).order_by(SleepSession.start)))


def _workouts(session: Session) -> list[Workout]:
    session.expire_all()
    return list(session.scalars(select(Workout).order_by(Workout.start)))


def _summary(session: Session, day: date) -> DailySummary:
    session.expire_all()
    row = session.get(DailySummary, day)
    assert row is not None, f"daily_summary for {day} missing"
    return row


def _log_text(caplog: pytest.LogCaptureFixture) -> str:
    # Only the rendered messages; caplog.text also contains line numbers.
    return "\n".join(r.getMessage() for r in caplog.records)


# --- C1: metrics_v2.json ---------------------------------------------------------


def test_metrics_fixture_counts_per_metric(session: Session) -> None:
    process_hae_payload(session, load_fixture("metrics_v2.json"), NOW)

    assert len(_samples(session, "hrv")) == 2
    assert len(_samples(session, "resting_hr")) == 1
    # Same timestamp from iPhone and Apple Watch: the device source is part of the key,
    # cross-source dedupe is M7 (plan) → both rows are kept.
    assert len(_samples(session, "steps")) == 3
    assert len(_samples(session, "heart_rate")) == 2
    assert _count(session, Sample) == 8
    assert _count(session, SleepSession) == 1
    assert _count(session, Workout) == 0


def test_metrics_fixture_values_units_and_utc_times(session: Session) -> None:
    process_hae_payload(session, load_fixture("metrics_v2.json"), NOW)

    hrv = _samples(session, "hrv")
    assert [s.start for s in hrv] == [utc(2025, 1, 14, 2, 12), utc(2025, 1, 14, 6, 41)]
    assert [s.value for s in hrv] == pytest.approx([48.3, 41.7])
    assert {s.unit for s in hrv} == {"ms"}
    [rhr] = _samples(session, "resting_hr")
    assert rhr.start == utc(2025, 1, 13, 23, 0)  # 2025-01-14 00:00 +0100
    assert rhr.value == pytest.approx(54)
    assert rhr.unit == "count/min"

    steps = _samples(session, "steps")
    assert [(s.start, s.value) for s in steps] == [
        (utc(2025, 1, 14, 7), 1185),
        (utc(2025, 1, 14, 7), 1320),
        (utc(2025, 1, 14, 8), 412),
    ]
    assert {s.unit for s in steps} == {"count"}


def test_heart_rate_uses_avg(session: Session) -> None:
    process_hae_payload(session, load_fixture("metrics_v2.json"), NOW)

    hr = _samples(session, "heart_rate")
    assert [(s.start, s.value) for s in hr] == [
        (utc(2025, 1, 14, 6, 30), 63),
        (utc(2025, 1, 14, 6, 31), 66),
    ]
    assert {s.unit for s in hr} == {"count/min"}


def test_samples_source_is_hae_with_unique_source_ids(session: Session) -> None:
    process_hae_payload(session, load_fixture("metrics_v2.json"), NOW)

    session.expire_all()
    rows = list(session.scalars(select(Sample)))
    assert {r.source for r in rows} == {"hae"}
    ids = [r.source_id for r in rows]
    assert len(set(ids)) == len(ids)
    assert all(0 < len(i) <= 128 for i in ids)


def test_unknown_metric_ignored(session: Session) -> None:
    process_hae_payload(session, load_fixture("metrics_v2.json"), NOW)

    session.expire_all()
    metrics = set(session.scalars(select(Sample.metric).distinct()))
    assert metrics == {"hrv", "resting_hr", "steps", "heart_rate"}


def test_unknown_metric_logged_once_by_name_without_values(
    session: Session, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    payload = metrics_payload(
        metric(
            "time_in_daylight",
            "min",
            {"date": "2025-01-14 00:00:00 +0100", "qty": 98765.4321, "source": "Apple Watch"},
            {"date": "2025-01-15 00:00:00 +0100", "qty": 97531.8642, "source": "Apple Watch"},
        ),
        metric(
            "step_count",
            "count",
            {"date": "2025-01-14 09:00:00 +0100", "qty": 13579, "source": "Apple Watch"},
        ),
    )

    process_hae_payload(session, payload, NOW)

    text = _log_text(caplog)
    assert sum("time_in_daylight" in r.getMessage() for r in caplog.records) == 1
    for value in ("98765", "97531", "13579"):
        assert value not in text
    assert len(_samples(session, "steps")) == 1


def test_unexpected_unit_row_dropped_and_logged_without_value(
    session: Session, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)

    process_hae_payload(session, load_fixture("bad_unit.json"), NOW)

    assert _samples(session, "resting_hr") == []
    # The rest of the payload is still imported.
    assert [s.value for s in _samples(session, "steps")] == [412]
    text = _log_text(caplog)
    assert "resting_heart_rate" in text
    assert "mmHg" in text
    assert "54" not in text
    assert "412" not in text


@pytest.mark.parametrize("name", ["vo2max", "vo2_max"])
def test_vo2max_both_spellings(session: Session, name: str) -> None:
    payload = metrics_payload(
        metric(
            name,
            "ml/(kg·min)",
            {"date": "2025-01-14 18:00:00 +0100", "qty": 44.2, "source": "Apple Watch"},
        )
    )

    process_hae_payload(session, payload, NOW)

    [row] = _samples(session, "vo2max")
    assert row.value == pytest.approx(44.2)
    assert row.start == utc(2025, 1, 14, 17)


def test_respiratory_rate_mapped(session: Session) -> None:
    payload = metrics_payload(
        metric(
            "respiratory_rate",
            "count/min",
            {"date": "2025-01-14 03:00:00 +0100", "qty": 14.5, "source": "Apple Watch"},
        )
    )

    process_hae_payload(session, payload, NOW)

    [row] = _samples(session, "respiratory_rate")
    assert row.value == pytest.approx(14.5)


def test_active_energy_kcal_kept(session: Session) -> None:
    payload = metrics_payload(
        metric(
            "active_energy",
            "kcal",
            {"date": "2025-01-14 10:00:00 +0100", "qty": 250, "source": "Apple Watch"},
        )
    )

    process_hae_payload(session, payload, NOW)

    [row] = _samples(session, "active_energy")
    assert row.value == pytest.approx(250)
    assert row.unit == "kcal"


def test_active_energy_kj_converted_to_kcal(session: Session) -> None:
    process_hae_payload(session, load_fixture("active_energy_kj.json"), NOW)

    [row] = _samples(session, "active_energy")
    # 418.4 kJ / 4.184 = 100 kcal
    assert row.value == pytest.approx(100.0, abs=0.01)
    assert row.unit == "kcal"


def test_workout_energy_kj_converted_to_kcal(session: Session) -> None:
    process_hae_payload(session, load_fixture("active_energy_kj.json"), NOW)

    [w] = _workouts(session)
    # Column is energy_kcal (brief §6): 836.8 kJ = 200 kcal.
    assert w.energy_kcal == pytest.approx(200.0, abs=0.01)
    assert w.duration_min == pytest.approx(30.0)


# --- C1: sleep -----------------------------------------------------------------------


def test_sleep_aggregated_mapping(session: Session) -> None:
    process_hae_payload(session, load_fixture("metrics_v2.json"), NOW)

    [s] = _sleeps(session)
    # sleepStart 2025-01-13 23:05 +0100, sleepEnd 2025-01-14 06:40 +0100
    assert s.start == utc(2025, 1, 13, 22, 5)
    assert s.end == utc(2025, 1, 14, 5, 40)
    # hours → minutes: totalSleep 7.25 h, deep 1.15, rem 2.0, core 4.1, awake 0.35
    assert s.asleep_min == pytest.approx(435)
    assert s.deep_min == pytest.approx(69)
    assert s.rem_min == pytest.approx(120)
    assert s.core_min == pytest.approx(246)
    assert s.awake_min == pytest.approx(21)
    assert s.source == "hae"


def test_sleep_aggregated_date_without_time_accepted(session: Session) -> None:
    payload = load_fixture("metrics_v2.json")
    [sleep_metric] = [m for m in payload["data"]["metrics"] if m["name"] == "sleep_analysis"]
    sleep_metric["data"][0]["date"] = "2025-01-14"  # older wiki format: yyyy-MM-dd

    process_hae_payload(session, payload, NOW)

    [s] = _sleeps(session)
    assert s.start == utc(2025, 1, 13, 22, 5)
    assert s.end == utc(2025, 1, 14, 5, 40)
    assert s.asleep_min == pytest.approx(435)


def test_sleep_unaggregated_segments_grouped_into_sessions(session: Session) -> None:
    process_hae_payload(session, load_fixture("sleep_unaggregated.json"), NOW)

    night, nap = _sleeps(session)
    # Night: 23:00 → 06:30 local, no gaps; Core 2 h + Deep 1 h + REM 1 h + Core 3.25 h.
    assert night.start == utc(2025, 1, 13, 22, 0)
    assert night.end == utc(2025, 1, 14, 5, 30)
    assert night.asleep_min == pytest.approx(435)
    assert night.core_min == pytest.approx(315)
    assert night.deep_min == pytest.approx(60)
    assert night.rem_min == pytest.approx(60)
    assert night.awake_min == pytest.approx(15)
    # Nap 14:00-14:40 local: gap of 7.5 h > 60 min → own session.
    assert nap.start == utc(2025, 1, 14, 13, 0)
    assert nap.end == utc(2025, 1, 14, 13, 40)
    assert nap.asleep_min == pytest.approx(40)


def _segment(start: str, end: str, hours: float, value: str = "Core") -> dict[str, Any]:
    return {
        "date": start,
        "startDate": start,
        "endDate": end,
        "qty": hours,
        "value": value,
        "source": "Apple Watch",
    }


@pytest.mark.parametrize(
    ("second_start", "second_end", "expected_sessions"),
    [
        # gap exactly 60 min → not > 60 → same session
        ("2025-01-14 03:00:00 +0100", "2025-01-14 05:00:00 +0100", 1),
        # gap 61 min → split
        ("2025-01-14 03:01:00 +0100", "2025-01-14 05:01:00 +0100", 2),
    ],
)
def test_sleep_unaggregated_gap_threshold(
    session: Session, second_start: str, second_end: str, expected_sessions: int
) -> None:
    payload = metrics_payload(
        metric(
            "sleep_analysis",
            "hr",
            _segment("2025-01-14 00:00:00 +0100", "2025-01-14 02:00:00 +0100", 2.0),
            _segment(second_start, second_end, 2.0),
        )
    )

    process_hae_payload(session, payload, NOW)

    sessions = _sleeps(session)
    assert len(sessions) == expected_sessions
    assert sum(s.asleep_min for s in sessions) == pytest.approx(240)


# --- C1: workouts --------------------------------------------------------------------


def test_workouts_v2_mapping(session: Session) -> None:
    process_hae_payload(session, load_fixture("workouts_v2.json"), NOW)

    run, strength = _workouts(session)
    assert run.source == "hae"
    assert run.source_id == "3F1B6C2A-9D4E-4A7B-8C11-2E5F0A9B7D10"
    assert run.type == "Running"
    assert run.start == utc(2025, 1, 14, 16, 30)
    assert run.end == utc(2025, 1, 14, 17, 5)
    assert run.duration_min == pytest.approx(35.0)  # 2100 s
    assert run.energy_kcal == pytest.approx(412)
    assert run.avg_hr == pytest.approx(152)
    assert run.distance_km == pytest.approx(6.1)

    assert strength.source_id == "A07C55E9-1B2D-4C3E-9F40-6D8E7B1A2C35"
    assert strength.type == "Traditional Strength Training"
    assert strength.start == utc(2025, 1, 15, 6, 0)
    assert strength.duration_min == pytest.approx(45.5)  # 2730 s
    assert strength.energy_kcal == pytest.approx(236)
    assert strength.avg_hr == pytest.approx(109)
    assert strength.distance_km is None
    assert _count(session, Sample) == 0  # workout time series are not samples


def test_workouts_v1_without_id_uses_fallback_key(session: Session) -> None:
    process_hae_payload(session, load_fixture("workouts_v1.json"), NOW)

    [w] = _workouts(session)
    assert w.type == "Running"
    assert w.start == utc(2025, 1, 14, 16, 30)
    assert w.end == utc(2025, 1, 14, 17, 5)
    # v1 has no duration field → end - start
    assert w.duration_min == pytest.approx(35.0)

    process_hae_payload(session, load_fixture("workouts_v1.json"), NOW)
    assert _count(session, Workout) == 1


def test_combined_payload_imports_metrics_and_workouts(session: Session) -> None:
    days = process_hae_payload(session, load_fixture("combined_example.json"), NOW)

    assert len(_samples(session, "hrv")) == 1
    assert len(_samples(session, "steps")) == 1
    assert _count(session, Workout) == 1
    assert days == {D14}


# --- edge cases: empty / missing data -----------------------------------------------


@pytest.mark.parametrize(
    "payload",
    [
        {"data": {}},
        {"data": {"metrics": [], "workouts": []}},
        {"data": {"metrics": [{"name": "step_count", "units": "count", "data": None}]}},
        {"data": {"stateOfMind": [], "symptoms": []}},
    ],
)
def test_empty_payloads_touch_nothing(session: Session, payload: dict[str, Any]) -> None:
    days = process_hae_payload(session, payload, NOW)

    assert days == set()
    assert _count(session, Sample) == 0
    assert _count(session, SleepSession) == 0
    assert _count(session, Workout) == 0


# --- time zones ----------------------------------------------------------------------


def test_same_instant_with_different_offsets_is_one_row(session: Session) -> None:
    payload = metrics_payload(
        metric("heart_rate_variability", "ms", {"date": "2025-01-14 03:12:00 +0100", "qty": 48.3})
    )
    process_hae_payload(session, payload, NOW)
    payload = metrics_payload(
        metric("heart_rate_variability", "ms", {"date": "2025-01-14 02:12:00 +0000", "qty": 49.0})
    )
    process_hae_payload(session, payload, NOW)

    [row] = _samples(session, "hrv")
    assert row.start == utc(2025, 1, 14, 2, 12)
    assert row.value == pytest.approx(49.0)


def test_touched_days_are_local_days(session: Session) -> None:
    # 2025-01-14 23:30 UTC = 2025-01-15 00:30 Europe/Berlin
    payload = metrics_payload(
        metric(
            "heart_rate_variability",
            "ms",
            {"date": "2025-01-14 23:30:00 +0000", "qty": 50, "source": "Apple Watch"},
        )
    )

    days = process_hae_payload(session, payload, NOW)

    assert days == {D15}
    [row] = _samples(session, "hrv")
    assert row.start == utc(2025, 1, 14, 23, 30)


def test_dst_spring_forward(session: Session) -> None:
    # 2025-03-30: 02:00 CET → 03:00 CEST
    payload = metrics_payload(
        metric(
            "heart_rate_variability",
            "ms",
            {"date": "2025-03-30 01:30:00 +0100", "qty": 40},
            {"date": "2025-03-30 03:30:00 +0200", "qty": 42},
        )
    )

    days = process_hae_payload(session, payload, utc(2025, 4, 1, 12))

    assert days == {date(2025, 3, 30)}
    assert [s.start for s in _samples(session, "hrv")] == [
        utc(2025, 3, 30, 0, 30),
        utc(2025, 3, 30, 1, 30),
    ]


def test_dst_fall_back_same_wall_clock_two_rows(session: Session) -> None:
    # 2025-10-26: 02:30 exists twice (CEST +0200, then CET +0100).
    payload = metrics_payload(
        metric(
            "heart_rate_variability",
            "ms",
            {"date": "2025-10-26 02:30:00 +0200", "qty": 40},
            {"date": "2025-10-26 02:30:00 +0100", "qty": 42},
        )
    )

    days = process_hae_payload(session, payload, utc(2025, 10, 28, 12))

    assert days == {date(2025, 10, 26)}
    rows = _samples(session, "hrv")
    assert [(s.start, s.value) for s in rows] == [
        (utc(2025, 10, 26, 0, 30), 40),
        (utc(2025, 10, 26, 1, 30), 42),
    ]


# --- C6: touched days + daily_summary -----------------------------------------------


def test_metrics_touched_days(session: Session) -> None:
    days = process_hae_payload(session, load_fixture("metrics_v2.json"), NOW)

    assert D14 in days
    # The sleep session starts on the 13th (local); counting that day is allowed.
    assert days <= {D13, D14}


def test_workouts_touched_days(session: Session) -> None:
    days = process_hae_payload(session, load_fixture("workouts_v2.json"), NOW)

    assert days == {D14, D15}


def test_daily_summary_recomputed_after_metrics(session: Session) -> None:
    process_hae_payload(session, load_fixture("metrics_v2.json"), NOW)

    s = _summary(session, D14)
    assert s.sleep_h == pytest.approx(7.25)
    # Morning HRV (00:00-10:00 local): median(48.3, 41.7) = 45.0
    assert s.hrv_ms == pytest.approx(45.0)
    assert s.rhr == pytest.approx(54.0)
    assert s.steps == 1320 + 1185 + 412
    assert s.computed_at == NOW


def test_daily_summary_recomputed_after_workouts(session: Session) -> None:
    process_hae_payload(session, load_fixture("workouts_v2.json"), NOW)

    assert _summary(session, D14).workout_min == pytest.approx(35.0)
    assert _summary(session, D15).workout_min == pytest.approx(45.5)


def test_daily_summary_after_unaggregated_sleep(session: Session) -> None:
    process_hae_payload(session, load_fixture("sleep_unaggregated.json"), NOW)

    # Night 435 min + nap 40 min, both end on the 14th → 475 / 60 = 7.92 h
    assert _summary(session, D14).sleep_h == pytest.approx(7.92)


# --- C2: re-import --------------------------------------------------------------------


@pytest.mark.parametrize(
    "fixture",
    [
        "metrics_v2.json",
        "workouts_v2.json",
        "combined_example.json",
        "sleep_unaggregated.json",
        "workouts_v1.json",
        "active_energy_kj.json",
    ],
)
def test_reimport_creates_no_duplicates(session: Session, fixture: str) -> None:
    process_hae_payload(session, load_fixture(fixture), NOW)
    counts = (_count(session, Sample), _count(session, SleepSession), _count(session, Workout))

    process_hae_payload(session, load_fixture(fixture), NOW)
    process_hae_payload(session, load_fixture(fixture), NOW)

    assert (
        _count(session, Sample),
        _count(session, SleepSession),
        _count(session, Workout),
    ) == counts


def test_reimport_updates_changed_sample_value(session: Session) -> None:
    process_hae_payload(session, load_fixture("metrics_v2.json"), NOW)
    payload = load_fixture("metrics_v2.json")
    [hrv_metric] = [m for m in payload["data"]["metrics"] if m["name"] == "heart_rate_variability"]
    hrv_metric["data"][0]["qty"] = 50.1

    process_hae_payload(session, payload, NOW)

    hrv = _samples(session, "hrv")
    assert len(hrv) == 2
    assert sorted(s.value for s in hrv) == [pytest.approx(41.7), pytest.approx(50.1)]
    # daily_summary follows: median(50.1, 41.7) = 45.9
    assert _summary(session, D14).hrv_ms == pytest.approx(45.9)


def test_reimport_updates_growing_step_count(session: Session) -> None:
    # Period "Default" resends today with growing values (research §1).
    payload = metrics_payload(
        metric(
            "step_count",
            "count",
            {"date": "2025-01-14 00:00:00 +0100", "qty": 2000, "source": "Apple Watch"},
        )
    )
    process_hae_payload(session, payload, NOW)
    payload["data"]["metrics"][0]["data"][0]["qty"] = 5500
    process_hae_payload(session, payload, NOW)

    assert [s.value for s in _samples(session, "steps")] == [5500]
    assert _summary(session, D14).steps == 5500


def test_reimport_updates_changed_sleep(session: Session) -> None:
    process_hae_payload(session, load_fixture("metrics_v2.json"), NOW)
    payload = load_fixture("metrics_v2.json")
    [sleep_metric] = [m for m in payload["data"]["metrics"] if m["name"] == "sleep_analysis"]
    sleep_metric["data"][0]["totalSleep"] = 7.5

    process_hae_payload(session, payload, NOW)

    [s] = _sleeps(session)
    assert s.asleep_min == pytest.approx(450)
    assert _summary(session, D14).sleep_h == pytest.approx(7.5)


def test_reimport_updates_changed_workout(session: Session) -> None:
    process_hae_payload(session, load_fixture("workouts_v2.json"), NOW)
    payload = load_fixture("workouts_v2.json")
    payload["data"]["workouts"][0]["duration"] = 2400
    payload["data"]["workouts"][0]["activeEnergyBurned"]["qty"] = 450

    process_hae_payload(session, payload, NOW)

    run, _ = _workouts(session)
    assert _count(session, Workout) == 2
    assert run.duration_min == pytest.approx(40.0)
    assert run.energy_kcal == pytest.approx(450)
    assert _summary(session, D14).workout_min == pytest.approx(40.0)


# --- raw payload retention ------------------------------------------------------------


def test_purge_raw_payloads_removes_only_older_than_30_days(session: Session) -> None:
    ages = {
        "31d": timedelta(days=31),
        "30d+1s": timedelta(days=30, seconds=1),
        "30d": timedelta(days=30),  # exactly on the boundary → kept (not older than 30 days)
        "29d": timedelta(days=29),
        "now": timedelta(0),
    }
    for label, age in ages.items():
        session.add(
            RawPayload(
                source="hae", received_at=NOW - age, body={"label": label}, status="processed"
            )
        )
    session.commit()

    removed = purge_raw_payloads(session, NOW)
    session.commit()

    assert removed == 2
    session.expire_all()
    left = {r.body["label"] for r in session.scalars(select(RawPayload))}
    assert left == {"30d", "29d", "now"}


def test_purge_raw_payloads_custom_days(session: Session) -> None:
    session.add(
        RawPayload(source="hae", received_at=NOW - timedelta(days=8), body={}, status="processed")
    )
    session.add(
        RawPayload(source="hae", received_at=NOW - timedelta(days=6), body={}, status="processed")
    )
    session.commit()

    assert purge_raw_payloads(session, NOW, days=7) == 1
    session.commit()
    assert _count(session, RawPayload) == 1


def test_purge_raw_payloads_empty_db(session: Session) -> None:
    assert purge_raw_payloads(session, NOW) == 0


# --- review round 1: robustness -----------------------------------------------------------


def test_implausible_timestamps_are_skipped_rest_imported(
    session: Session, caplog: pytest.LogCaptureFixture
) -> None:
    payload = metrics_payload(
        metric(
            "step_count",
            "count",
            {"date": "1970-01-01 00:00:00 +0000", "qty": 1, "source": "iPhone"},
            {"date": "9999-12-31 23:59:59 -0800", "qty": 2, "source": "iPhone"},
            {"date": "2025-01-14 08:00:00 +0100", "qty": 300, "source": "iPhone"},
        )
    )
    with caplog.at_level(logging.INFO):
        process_hae_payload(session, payload, NOW)

    assert [s.value for s in _samples(session, "steps")] == [300]
    assert "skipped=2" in _log_text(caplog)


def test_sleep_end_moving_across_midnight_recomputes_old_day(session: Session) -> None:
    def payload(end: str) -> dict[str, Any]:
        return {
            "data": {
                "metrics": [
                    {
                        "name": "sleep_analysis",
                        "units": "hr",
                        "data": [
                            {
                                "date": "2025-01-14 00:00:00 +0100",
                                "totalSleep": 7.0,
                                "sleepStart": "2025-01-13 23:00:00 +0100",
                                "sleepEnd": end,
                                "source": "Apple Watch",
                            }
                        ],
                    }
                ]
            }
        }

    process_hae_payload(session, payload("2025-01-14 06:00:00 +0100"), NOW)
    assert _summary(session, D14).sleep_h == pytest.approx(7.0)

    # Same session (same date/source key) now ends on the 15th local day.
    days = process_hae_payload(session, payload("2025-01-15 00:30:00 +0100"), NOW)

    assert D14 in days
    assert D15 in days
    assert not _summary(session, D14).sleep_h
    assert _summary(session, D15).sleep_h == pytest.approx(7.0)


def test_unaggregated_sleep_split_across_two_payloads_does_not_crash(session: Session) -> None:
    """Partial unaggregated sessions from two payloads overlap until M7 (accepted).

    Requirement (docs/setup-health-auto-export.md): sleep_analysis runs with Summarize
    Data on, which yields one session per night.
    """

    def seg(start: str, end: str, value: str) -> dict[str, Any]:
        return {"startDate": start, "endDate": end, "value": value, "source": "Apple Watch"}

    first = metrics_payload(
        metric(
            "sleep_analysis",
            "hr",
            seg("2025-01-13 23:00:00 +0100", "2025-01-14 01:00:00 +0100", "Core"),
        )
    )
    second = metrics_payload(
        metric(
            "sleep_analysis",
            "hr",
            seg("2025-01-13 23:00:00 +0100", "2025-01-14 01:00:00 +0100", "Core"),
            seg("2025-01-14 01:00:00 +0100", "2025-01-14 06:00:00 +0100", "Deep"),
        )
    )
    process_hae_payload(session, first, NOW)
    process_hae_payload(session, second, NOW)

    # Same start → same key → the later, fuller payload replaces the partial session.
    [s] = _sleeps(session)
    assert s.asleep_min == pytest.approx(420)


def test_more_than_500_samples_import_completely_and_idempotently(session: Session) -> None:
    points = [
        {
            "date": f"2025-01-14 {h:02d}:{m:02d}:00 +0100",
            "qty": 40 + (h * 60 + m) % 7,
            "source": "Apple Watch",
        }
        for h in range(24)
        for m in range(0, 60, 2)
    ]  # 720 points
    payload = metrics_payload(metric("heart_rate_variability", "ms", *points))

    process_hae_payload(session, payload, NOW)
    process_hae_payload(session, payload, NOW)

    assert _count(session, Sample) == 720


def test_nullable_sleep_fields_keep_old_value_on_reimport(session: Session) -> None:
    process_hae_payload(session, load_fixture("metrics_v2.json"), NOW)
    payload = load_fixture("metrics_v2.json")
    [sleep_metric] = [m for m in payload["data"]["metrics"] if m["name"] == "sleep_analysis"]
    del sleep_metric["data"][0]["deep"]

    process_hae_payload(session, payload, NOW)

    [s] = _sleeps(session)
    assert s.deep_min == pytest.approx(69)  # 1.15 h kept via COALESCE
