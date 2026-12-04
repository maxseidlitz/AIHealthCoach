"""``POST /ingest/ios`` (plan M7 G1; brief §7.2, §12.2).

Expected values are derived by hand from the "Server-Vertrag" in docs/loop/m7-plan.md:
Bearer ``INGEST_TOKEN`` (503 without token, 401 on mismatch, auth before body parsing),
``INGEST_MAX_BYTES`` -> 413, invalid JSON -> 400, schema violation -> 422, otherwise the raw
body is stored (``source="ios"``) and ``202 {"status": "accepted", "id": ...}`` is returned;
rows are upserted on ``(ios, uuid)`` with value update, ``deleted`` removes ios rows, the
affected local days (Europe/Berlin) are recomputed. The TestClient runs the background task
before returning. All data is synthetic.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models import RawPayload, Sample, SleepSession, Workout
from tests.ingest.helpers import TEST_TOKEN
from tests.ingest.ios_helpers import (
    AUTH,
    DAY,
    IOS_URL,
    at,
    aware,
    ios_payload,
    iso,
    post_ios,
    rows,
    sample,
    sleep_session,
    steps,
    summary,
    workout,
)


@pytest.fixture
def token(monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv("INGEST_TOKEN", TEST_TOKEN)
    get_settings.cache_clear()
    return TEST_TOKEN


def _log_text(caplog: pytest.LogCaptureFixture) -> str:
    return "\n".join(r.getMessage() for r in caplog.records)


def _one_sample(session: Session) -> Sample:
    [s] = rows(session, Sample)
    assert isinstance(s, Sample)
    return s


# --- auth --------------------------------------------------------------------------------


def test_503_when_ingest_token_not_configured(client: TestClient, session: Session) -> None:
    r = post_ios(client, ios_payload())

    assert r.status_code == 503
    assert rows(session, RawPayload) == []


def test_503_when_ingest_token_empty(
    client: TestClient, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("INGEST_TOKEN", "")
    get_settings.cache_clear()

    r = client.post(IOS_URL, json=ios_payload(), headers={"Authorization": "Bearer "})

    assert r.status_code == 503
    assert rows(session, RawPayload) == []


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer wrong-token"},
        {"Authorization": f"Bearer {TEST_TOKEN}x"},
        {"Authorization": f"Bearer {TEST_TOKEN[:-1]}"},
        {"Authorization": f"Basic {TEST_TOKEN}"},
        {"Authorization": TEST_TOKEN},
    ],
)
def test_401_on_missing_or_wrong_token(
    client: TestClient, session: Session, token: str, headers: dict[str, str]
) -> None:
    body = ios_payload(samples=[steps("u-1", at(10), at(10, 5), 100)])

    r = post_ios(client, body, headers=headers)

    assert r.status_code == 401
    assert rows(session, RawPayload) == []
    assert rows(session, Sample) == []


@pytest.mark.parametrize(
    "content",
    [b"{not json", b"", b'{"schema_version": 2}', b'{"schema_version": 1, "samples": "x"}'],
)
def test_auth_is_checked_before_body_parsing(
    client: TestClient, session: Session, token: str, content: bytes
) -> None:
    r = client.post(
        IOS_URL,
        content=content,
        headers={"Authorization": "Bearer wrong", "Content-Type": "application/json"},
    )

    assert r.status_code == 401
    assert rows(session, RawPayload) == []


def test_auth_is_checked_before_size_limit(
    client: TestClient, session: Session, token: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("INGEST_MAX_BYTES", "100")
    get_settings.cache_clear()

    r = client.post(
        IOS_URL,
        content=b" " * 500 + b"{}",
        headers={"Authorization": "Bearer wrong", "Content-Type": "application/json"},
    )

    assert r.status_code == 401


# --- 202 + raw storage ---------------------------------------------------------------------


def test_202_accepted_and_raw_payload_stored_with_source_ios(
    client: TestClient, session: Session, token: str
) -> None:
    body = ios_payload(samples=[sample("hrv", "u-hrv", at(5, 31), 48.2, "ms")], device="iPhone15,2")

    r = post_ios(client, body)

    assert r.status_code == 202
    answer = r.json()
    assert answer["status"] == "accepted"
    assert isinstance(answer["id"], int)
    session.expire_all()
    raw = session.get(RawPayload, answer["id"])
    assert raw is not None
    assert raw.source == "ios"
    assert raw.body == body


def test_ios_payload_gets_processed_marker(
    client: TestClient, session: Session, token: str
) -> None:
    r = post_ios(client, ios_payload(samples=[sample("hrv", "u-m", at(5, 31), 48.2, "ms")]))

    assert r.status_code == 202
    session.expire_all()
    raw = session.get(RawPayload, r.json()["id"])
    assert raw is not None
    assert raw.status == "processed"
    assert raw.processed_at is not None


def test_ios_failed_processing_marks_payload_failed(
    client: TestClient, session: Session, token: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("synthetic failure")

    monkeypatch.setattr("app.ingest.routes_ios.process_ios_payload", boom)
    r = post_ios(client, ios_payload())

    assert r.status_code == 202
    session.expire_all()
    raw = session.get(RawPayload, r.json()["id"])
    assert raw is not None
    assert raw.status == "failed"


def test_empty_lists_are_accepted(client: TestClient, session: Session, token: str) -> None:
    r = post_ios(client, ios_payload())

    assert r.status_code == 202
    assert rows(session, Sample) == []
    assert len(rows(session, RawPayload)) == 1


# --- 400 / 413 -----------------------------------------------------------------------------


@pytest.mark.parametrize("content", [b"{not json", b"", b'{"schema_version": '])
def test_400_on_invalid_json(
    client: TestClient, session: Session, token: str, content: bytes
) -> None:
    r = client.post(IOS_URL, content=content, headers={**AUTH, "Content-Type": "application/json"})

    assert r.status_code == 400
    assert rows(session, Sample) == []


def _padded_body(size: int) -> bytes:
    """A valid v1 payload of exactly ``size`` bytes (trailing JSON whitespace)."""
    base = b'{"schema_version":1,"samples":[],"sleep":[],"workouts":[],"deleted":[]}'
    body = base + b" " * (size - len(base))
    assert len(body) == size
    return body


def test_413_when_body_exceeds_limit(
    client: TestClient, session: Session, token: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("INGEST_MAX_BYTES", "200")
    get_settings.cache_clear()

    r = client.post(
        IOS_URL, content=_padded_body(201), headers={**AUTH, "Content-Type": "application/json"}
    )

    assert r.status_code == 413
    assert rows(session, RawPayload) == []


def test_body_exactly_at_limit_is_accepted(
    client: TestClient, session: Session, token: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("INGEST_MAX_BYTES", "200")
    get_settings.cache_clear()

    r = client.post(
        IOS_URL, content=_padded_body(200), headers={**AUTH, "Content-Type": "application/json"}
    )

    assert r.status_code == 202
    assert len(rows(session, RawPayload)) == 1


# --- 422 -----------------------------------------------------------------------------------


def _with(body: dict[str, Any], key: str, value: Any) -> dict[str, Any]:
    return {**body, key: value}


def _valid_sample(**changes: Any) -> dict[str, Any]:
    return {**sample("hrv", "u-1", at(5, 31), 48.2, "ms"), **changes}


def _valid_sleep(**changes: Any) -> dict[str, Any]:
    return {**sleep_session("u-s", at(-2), at(6)), **changes}


def _valid_workout(**changes: Any) -> dict[str, Any]:
    return {**workout("u-w", "Running", at(7), at(8)), **changes}


_FUTURE = datetime.now(UTC) + timedelta(days=3)
_SCHEMA_VIOLATIONS: dict[str, dict[str, Any]] = {
    "missing schema_version": {"samples": [], "sleep": [], "workouts": [], "deleted": []},
    "schema_version as string": ios_payload(schema_version="1"),
    "samples not a list": ios_payload(samples="nope"),
    "unknown sample type": ios_payload(samples=[_valid_sample(type="blood_glucose")]),
    "sample without uuid": ios_payload(
        samples=[{k: v for k, v in _valid_sample().items() if k != "uuid"}]
    ),
    "sample value as string": ios_payload(samples=[_valid_sample(value="48.2")]),
    "sample without unit": ios_payload(
        samples=[{k: v for k, v in _valid_sample().items() if k != "unit"}]
    ),
    "empty uuid": ios_payload(samples=[_valid_sample(uuid="")]),
    "uuid of 65 chars": ios_payload(samples=[_valid_sample(uuid="u" * 65)]),
    "sleep uuid of 65 chars": ios_payload(sleeps=[_valid_sleep(uuid="u" * 65)]),
    "workout uuid of 65 chars": ios_payload(workouts=[_valid_workout(uuid="u" * 65)]),
    "deleted uuid of 65 chars": ios_payload(deleted=["u" * 65]),
    "deleted empty uuid": ios_payload(deleted=[""]),
    "invalid time": ios_payload(samples=[_valid_sample(start="not a date")]),
    "invalid end time": ios_payload(samples=[_valid_sample(end="2026-13-45T25:00:00Z")]),
    "device of 65 chars": ios_payload(device="d" * 65),
    "5001 samples": ios_payload(
        samples=[
            sample("steps", f"u-{i}", at(3) + timedelta(seconds=i), 1, "count") for i in range(5001)
        ]
    ),
    "501 sleep sessions": ios_payload(sleeps=[_valid_sleep(uuid=f"s-{i}") for i in range(501)]),
    "5001 workouts": ios_payload(workouts=[_valid_workout(uuid=f"w-{i}") for i in range(5001)]),
    "5001 deleted": ios_payload(deleted=[f"d-{i}" for i in range(5001)]),
}


@pytest.mark.parametrize("name", list(_SCHEMA_VIOLATIONS))
def test_422_on_schema_violation(
    client: TestClient, session: Session, token: str, name: str
) -> None:
    r = post_ios(client, _SCHEMA_VIOLATIONS[name])

    assert r.status_code == 422, name
    assert rows(session, Sample) == []
    assert rows(session, SleepSession) == []
    assert rows(session, Workout) == []


@pytest.mark.parametrize("version", [0, 2, 99])
def test_422_unsupported_schema_version(
    client: TestClient, session: Session, token: str, version: int
) -> None:
    r = post_ios(client, ios_payload(schema_version=version))

    assert r.status_code == 422
    assert "unsupported schema_version" in r.text


def test_invalid_row_rejects_whole_payload_without_partial_import(
    client: TestClient, session: Session, token: str
) -> None:
    body = ios_payload(
        samples=[steps("u-ok", at(10), at(10, 5), 100)],
        sleeps=[_valid_sleep(start="garbage")],
    )

    r = post_ios(client, body)

    assert r.status_code == 422
    assert rows(session, Sample) == []


@pytest.mark.parametrize(
    "ts",
    [
        "2000-01-01T00:00:00Z",
        "2000-01-01T01:00:00+01:00",
        iso(datetime.now(UTC) + timedelta(days=1)),
    ],
)
def test_plausibility_window_edges_are_accepted(
    client: TestClient, session: Session, token: str, ts: str
) -> None:
    body = ios_payload(samples=[_valid_sample(start=ts, end=ts)])

    assert post_ios(client, body).status_code == 202
    assert len(rows(session, Sample)) == 1


def test_start_equal_to_end_is_accepted(client: TestClient, session: Session, token: str) -> None:
    assert post_ios(client, ios_payload(samples=[_valid_sample()])).status_code == 202
    assert len(rows(session, Sample)) == 1


def test_uuid_length_limits_1_and_64_are_accepted(
    client: TestClient, session: Session, token: str
) -> None:
    body = ios_payload(
        samples=[
            _valid_sample(uuid="a"),
            _valid_sample(uuid="b" * 64, start=iso(at(6)), end=iso(at(6))),
        ],
        device="d" * 64,
    )

    assert post_ios(client, body).status_code == 202
    assert {s.source_id for s in rows(session, Sample)} == {"a", "b" * 64}


def test_5000_entries_per_list_are_accepted(
    client: TestClient, session: Session, token: str
) -> None:
    body = ios_payload(
        samples=[
            sample("steps", f"u-{i}", at(3) + timedelta(seconds=i), 1, "count") for i in range(5000)
        ],
        deleted=[f"d-{i}" for i in range(5000)],
    )

    assert post_ios(client, body).status_code == 202
    assert len(rows(session, Sample)) == 5000


# --- parser: all types, units, offsets -----------------------------------------------------

# (type, unit sent, value sent, stored unit, stored value)
_TYPE_CASES: list[tuple[str, str, float, str, float]] = [
    ("hrv", "ms", 48.2, "ms", 48.2),
    ("resting_hr", "count/min", 52.0, "count/min", 52.0),
    ("resting_hr", "bpm", 52.0, "count/min", 52.0),
    ("heart_rate", "count/min", 71.5, "count/min", 71.5),
    ("heart_rate", "bpm", 71.5, "count/min", 71.5),
    ("steps", "count", 1234.0, "count", 1234.0),
    ("active_energy", "kcal", 310.0, "kcal", 310.0),
    ("active_energy", "kJ", 418.4, "kcal", 100.0),  # 418.4 kJ / 4.184 = 100 kcal
    ("active_energy", "kj", 4184.0, "kcal", 1000.0),
    ("vo2max", "mL/(kg·min)", 44.3, "ml/(kg·min)", 44.3),
    ("respiratory_rate", "count/min", 14.5, "count/min", 14.5),
]


@pytest.mark.parametrize(("type_", "unit", "value", "stored_unit", "stored_value"), _TYPE_CASES)
def test_every_type_is_stored_with_normalized_unit(
    client: TestClient,
    session: Session,
    token: str,
    type_: str,
    unit: str,
    value: float,
    stored_unit: str,
    stored_value: float,
) -> None:
    body = ios_payload(samples=[sample(type_, "u-1", at(5, 31), value, unit, at(5, 36))])

    assert post_ios(client, body).status_code == 202

    s = _one_sample(session)
    assert s.metric == type_
    assert s.source == "ios"
    assert s.source_id == "u-1"
    assert s.value == pytest.approx(stored_value, abs=1e-3)
    assert (s.unit or "").lower() == stored_unit
    assert aware(s.start) == at(5, 31)
    assert aware(s.end) == at(5, 36)


@pytest.mark.parametrize(
    ("type_", "unit"),
    [
        ("hrv", "bpm"),
        ("hrv", "s"),
        ("resting_hr", "ms"),
        ("steps", "kcal"),
        ("steps", "count/min"),
        ("active_energy", "count"),
        ("vo2max", "ms"),
        ("respiratory_rate", "bpm"),
    ],
)
def test_wrong_unit_drops_only_that_row(
    client: TestClient, session: Session, token: str, type_: str, unit: str
) -> None:
    body = ios_payload(
        samples=[
            sample(type_, "u-bad", at(5, 31), 4812.123, unit),
            sample("hrv", "u-good", at(5, 40), 37.5, "ms"),
        ]
    )

    r = post_ios(client, body)

    assert r.status_code == 202
    assert [s.source_id for s in rows(session, Sample)] == ["u-good"]


def test_offsets_are_converted_to_utc(client: TestClient, session: Session, token: str) -> None:
    # 07:31 at +02:00 = 05:31 UTC; -05:00 shifts the other way.
    local = at(7, 31).strftime("%Y-%m-%dT%H:%M:%S") + "+02:00"
    west = at(1, 0).strftime("%Y-%m-%dT%H:%M:%S") + "-05:00"  # 06:00 UTC
    body = ios_payload(
        samples=[_valid_sample(start=local, end=local)],
        sleeps=[
            _valid_sleep(
                start=at(-2).strftime("%Y-%m-%dT%H:%M:%S") + "+01:00",  # 3 h before BASE+00 UTC
                end=west,
            )
        ],
        workouts=[
            _valid_workout(start=local, end=at(8, 31).strftime("%Y-%m-%dT%H:%M:%S") + "+02:00")
        ],
    )

    assert post_ios(client, body).status_code == 202

    assert aware(_one_sample(session).start) == at(5, 31)
    [sl] = rows(session, SleepSession)
    assert aware(sl.start) == at(-3)
    assert aware(sl.end) == at(6)
    [w] = rows(session, Workout)
    assert aware(w.start) == at(5, 31)
    assert aware(w.end) == at(6, 31)


def test_sleep_session_is_stored_with_all_fields(
    client: TestClient, session: Session, token: str
) -> None:
    body = ios_payload(sleeps=[sleep_session("u-s", at(-2), at(6), 412, 62, 95, 255, 18)])

    assert post_ios(client, body).status_code == 202

    [sl] = rows(session, SleepSession)
    assert (sl.source, sl.source_id) == ("ios", "u-s")
    assert (sl.asleep_min, sl.deep_min, sl.rem_min, sl.core_min, sl.awake_min) == (
        412,
        62,
        95,
        255,
        18,
    )
    assert aware(sl.start) == at(-2)
    assert aware(sl.end) == at(6)


def test_workout_is_stored_with_all_fields(
    client: TestClient, session: Session, token: str
) -> None:
    body = ios_payload(workouts=[workout("u-w", "Running", at(7), at(7, 42), 42.5, 410, 151, 7.2)])

    assert post_ios(client, body).status_code == 202

    [w] = rows(session, Workout)
    assert (w.source, w.source_id, w.type) == ("ios", "u-w", "Running")
    assert (w.duration_min, w.energy_kcal, w.avg_hr, w.distance_km) == (42.5, 410, 151, 7.2)
    assert aware(w.start) == at(7)
    assert aware(w.end) == at(7, 42)


# --- upsert --------------------------------------------------------------------------------


def test_repeated_post_is_idempotent(client: TestClient, session: Session, token: str) -> None:
    body = ios_payload(
        samples=[steps("u-1", at(10), at(10, 5), 100), sample("hrv", "u-2", at(5), 40, "ms")],
        sleeps=[sleep_session("u-s", at(-2), at(6))],
        workouts=[workout("u-w", "Running", at(7), at(8))],
    )

    for _ in range(3):
        assert post_ios(client, body).status_code == 202

    assert len(rows(session, Sample)) == 2
    assert len(rows(session, SleepSession)) == 1
    assert len(rows(session, Workout)) == 1
    assert len(rows(session, RawPayload)) == 3  # every request is kept raw
    day = summary(session, DAY)
    assert day is not None
    assert day.steps == 100


def test_same_uuid_updates_values(client: TestClient, session: Session, token: str) -> None:
    first = ios_payload(
        samples=[steps("u-1", at(10), at(10, 5), 100)],
        sleeps=[sleep_session("u-s", at(-2), at(6), asleep=400)],
        workouts=[workout("u-w", "Running", at(7), at(8), duration_min=40)],
    )
    second = ios_payload(
        samples=[steps("u-1", at(10), at(10, 5), 250)],
        sleeps=[sleep_session("u-s", at(-2), at(6), asleep=420)],
        workouts=[workout("u-w", "Running", at(7), at(8), duration_min=45)],
    )

    assert post_ios(client, first).status_code == 202
    assert post_ios(client, second).status_code == 202

    assert _one_sample(session).value == 250
    assert [r.asleep_min for r in rows(session, SleepSession)] == [420]
    assert [r.duration_min for r in rows(session, Workout)] == [45]


def test_value_update_is_reflected_in_daily_summary(
    client: TestClient, session: Session, token: str
) -> None:
    assert (
        post_ios(client, ios_payload(samples=[steps("u-1", at(10), at(11), 100)])).status_code
        == 202
    )
    first = summary(session, DAY)
    assert first is not None and first.steps == 100

    assert (
        post_ios(client, ios_payload(samples=[steps("u-1", at(10), at(11), 250)])).status_code
        == 202
    )

    updated = summary(session, DAY)
    assert updated is not None and updated.steps == 250


# --- recompute -----------------------------------------------------------------------------


def test_daily_summary_is_recomputed_for_all_row_kinds(
    client: TestClient, session: Session, token: str
) -> None:
    body = ios_payload(
        samples=[
            steps("s-1", at(8), at(8, 10), 1000),
            steps("s-2", at(12), at(12, 10), 234),
            sample("resting_hr", "r-1", at(6), 50, "count/min"),
        ],
        sleeps=[sleep_session("u-s", at(-2), at(6), asleep=420)],
        workouts=[workout("u-w", "Running", at(7), at(8), duration_min=42.5)],
    )

    assert post_ios(client, body).status_code == 202

    day = summary(session, DAY)
    assert day is not None
    assert day.steps == 1234
    assert day.rhr == 50
    assert day.sleep_h == pytest.approx(7.0)  # 420 min / 60, attributed to the wake-up day
    assert day.workout_min == pytest.approx(42.5)


def test_local_day_is_europe_berlin_not_utc(
    client: TestClient, session: Session, token: str
) -> None:
    # 23:30 UTC is 00:30 / 01:30 Berlin time, i.e. already the next local day.
    body = ios_payload(samples=[steps("u-1", at(23, 30), at(23, 40), 777)])

    assert post_ios(client, body).status_code == 202

    nxt = summary(session, DAY + timedelta(days=1))
    assert nxt is not None
    assert nxt.steps == 777
    same = summary(session, DAY)
    assert same is None or same.steps is None


def _last_october_sunday() -> datetime:
    today = datetime.now(UTC)
    for year in (today.year, today.year - 1):
        day = datetime(year, 10, 31, tzinfo=UTC)
        day -= timedelta(days=(day.weekday() + 1) % 7)  # Monday=0 ... Sunday=6
        if day < today - timedelta(days=2):
            return day
    raise AssertionError("unreachable")


def test_daylight_saving_change_day_boundaries(
    client: TestClient, session: Session, token: str
) -> None:
    # Last Sunday of October (most recent one in the past): CEST -> CET at 03:00 local, a
    # 25 hour day. Berlin midnight at <d>-1T22:00Z (start) and <d>T23:00Z (= next local day).
    d25 = _last_october_sunday()
    body = ios_payload(
        samples=[
            steps("a", d25 - timedelta(hours=2), d25 - timedelta(hours=2), 1),  # 22:00Z -> 25th
            steps(
                "b",
                d25 + timedelta(hours=22, minutes=59),
                d25 + timedelta(hours=22, minutes=59),
                10,
            ),
            steps("c", d25 + timedelta(hours=23), d25 + timedelta(hours=23), 100),  # 26th 00:00 CET
        ]
    )

    assert post_ios(client, body).status_code == 202

    day25 = summary(session, d25.date())
    day26 = summary(session, d25.date() + timedelta(days=1))
    assert day25 is not None and day25.steps == 11
    assert day26 is not None and day26.steps == 100


def test_changed_times_recompute_old_and_new_day(
    client: TestClient, session: Session, token: str
) -> None:
    assert (
        post_ios(client, ios_payload(samples=[steps("u-1", at(10), at(10, 5), 100)])).status_code
        == 202
    )
    old = summary(session, DAY - timedelta(days=0))
    assert old is not None and old.steps == 100

    moved = at(10, days=-2)
    assert (
        post_ios(client, ios_payload(samples=[steps("u-1", moved, moved, 100)])).status_code == 202
    )

    new_day = summary(session, DAY - timedelta(days=2))
    assert new_day is not None and new_day.steps == 100
    old = summary(session, DAY)
    assert old is not None and old.steps is None  # old day no longer has the row
    assert len(rows(session, Sample)) == 1


def test_changed_sleep_end_recomputes_old_day(
    client: TestClient, session: Session, token: str
) -> None:
    assert (
        post_ios(
            client, ios_payload(sleeps=[sleep_session("u-s", at(-2), at(6), asleep=420)])
        ).status_code
        == 202
    )
    first = summary(session, DAY)
    assert first is not None and first.sleep_h == pytest.approx(7.0)

    nxt = DAY + timedelta(days=1)
    moved = ios_payload(sleeps=[sleep_session("u-s", at(22), at(6, days=1), asleep=420)])
    assert post_ios(client, moved).status_code == 202

    old = summary(session, DAY)
    assert old is not None and old.sleep_h is None
    new = summary(session, nxt)
    assert new is not None and new.sleep_h == pytest.approx(7.0)


# --- deleted -------------------------------------------------------------------------------


def _seed_all(client: TestClient) -> None:
    body = ios_payload(
        samples=[steps("u-step", at(10), at(10, 5), 100), steps("u-keep", at(12), at(12, 5), 50)],
        sleeps=[sleep_session("u-sleep", at(-2), at(6), asleep=420)],
        workouts=[workout("u-work", "Running", at(7), at(8), duration_min=40)],
    )
    assert post_ios(client, body).status_code == 202


def test_deleted_removes_ios_rows_in_all_three_tables(
    client: TestClient, session: Session, token: str
) -> None:
    _seed_all(client)

    r = post_ios(client, ios_payload(deleted=["u-step", "u-sleep", "u-work"]))

    assert r.status_code == 202
    assert [s.source_id for s in rows(session, Sample)] == ["u-keep"]
    assert rows(session, SleepSession) == []
    assert rows(session, Workout) == []


def test_deleted_recomputes_affected_days(client: TestClient, session: Session, token: str) -> None:
    _seed_all(client)
    before = summary(session, DAY)
    assert before is not None
    assert (before.steps, before.sleep_h, before.workout_min) == (150, 7.0, 40.0)

    assert post_ios(client, ios_payload(deleted=["u-step", "u-sleep", "u-work"])).status_code == 202

    after = summary(session, DAY)
    assert after is not None
    assert after.steps == 50
    assert after.sleep_h is None
    assert after.workout_min == 0


def test_deleted_with_unknown_uuid_is_ignored(
    client: TestClient, session: Session, token: str
) -> None:
    _seed_all(client)

    r = post_ios(client, ios_payload(deleted=["never-seen", "also-unknown"]))

    assert r.status_code == 202
    assert len(rows(session, Sample)) == 2
    assert len(rows(session, SleepSession)) == 1
    assert len(rows(session, Workout)) == 1


def test_deleted_only_touches_source_ios(client: TestClient, session: Session, token: str) -> None:
    from app.db.models import Sample as S

    session.add(
        S(
            metric="steps",
            start=at(9),
            end=at(9),
            value=999,
            unit="count",
            source="hae",
            source_id="u-step",  # same id as an ios row, different source
        )
    )
    session.add(
        SleepSession(
            start=at(-2),
            end=at(6),
            asleep_min=300,
            source="hae",
            source_id="u-sleep",
        )
    )
    session.add(
        Workout(
            type="Running",
            start=at(15),
            end=at(16),
            duration_min=30,
            source="hae",
            source_id="u-work",
        )
    )
    session.commit()

    r = post_ios(client, ios_payload(deleted=["u-step", "u-sleep", "u-work"]))

    assert r.status_code == 202
    assert [s.value for s in rows(session, Sample, "hae")] == [999]
    assert len(rows(session, SleepSession, "hae")) == 1
    assert len(rows(session, Workout, "hae")) == 1


def test_delete_and_upsert_in_same_payload_removes_row(
    client: TestClient, session: Session, token: str
) -> None:
    _seed_all(client)
    body = ios_payload(samples=[steps("u-new", at(14), at(14, 5), 5)], deleted=["u-keep"])

    assert post_ios(client, body).status_code == 202

    assert {s.source_id for s in rows(session, Sample)} == {"u-step", "u-new"}


# --- logging -------------------------------------------------------------------------------


def test_no_values_or_uuids_in_logs(
    client: TestClient,
    session: Session,
    token: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    secrets = ["4812.123", "37.654", "9183.5", "uuid-marker-alpha", "uuid-marker-beta", "uuid-gone"]
    body = ios_payload(
        samples=[
            steps("uuid-marker-alpha", at(10), at(10, 5), 4812.123),
            sample("hrv", "uuid-marker-beta", at(5), 37.654, "ms"),
            sample("hrv", "uuid-bad-unit", at(5, 10), 9183.5, "bpm"),  # wrong unit, dropped
        ],
        sleeps=[sleep_session("uuid-marker-sleep", at(-2), at(6), asleep=9183.5)],
        workouts=[workout("uuid-marker-work", "Running", at(7), at(8))],
        deleted=["uuid-gone"],
        device="iPhone15,2",
    )

    assert post_ios(client, body).status_code == 202
    assert post_ios(client, ios_payload(deleted=["uuid-marker-alpha"])).status_code == 202

    logs = _log_text(caplog)
    assert logs  # the import does log something (counts)
    for secret in [*secrets, "uuid-bad-unit", "uuid-marker-sleep", "uuid-marker-work"]:
        assert secret not in logs


def test_no_values_in_logs_on_rejected_payload(
    client: TestClient,
    session: Session,
    token: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    body = ios_payload(samples=[_valid_sample(uuid="uuid-secret-422", value=4812.123, start="x")])

    assert post_ios(client, body).status_code == 422

    logs = _log_text(caplog)
    assert "4812.123" not in logs
    assert "uuid-secret-422" not in logs


_DROPPED_ROWS: dict[str, dict[str, Any]] = {
    "end before start": {"samples": [_valid_sample(uuid="bad", end=iso(at(5, 30)))]},
    "sleep end before start": {
        "sleep": [_valid_sleep(uuid="bad", start=iso(at(6)), end=iso(at(5)))]
    },
    "workout end before start": {
        "workouts": [_valid_workout(uuid="bad", start=iso(at(8)), end=iso(at(7)))]
    },
    "start before 2000": {
        "samples": [
            _valid_sample(uuid="bad", start="1999-12-31T23:59:59Z", end="1999-12-31T23:59:59Z")
        ]
    },
    "start more than 2 days in the future": {
        "samples": [_valid_sample(uuid="bad", start=iso(_FUTURE), end=iso(_FUTURE))]
    },
    "sleep in the future": {
        "sleep": [
            _valid_sleep(uuid="bad", start=iso(_FUTURE), end=iso(_FUTURE + timedelta(hours=8)))
        ]
    },
}


@pytest.mark.parametrize("name", list(_DROPPED_ROWS))
def test_implausible_rows_are_dropped_not_rejected(
    client: TestClient,
    session: Session,
    token: str,
    caplog: pytest.LogCaptureFixture,
    name: str,
) -> None:
    caplog.set_level(logging.DEBUG)
    bad = _DROPPED_ROWS[name]
    body = ios_payload(
        samples=[steps("good", at(10), at(10, 5), 4812.123), *bad.get("samples", [])],
        sleeps=bad.get("sleep"),
        workouts=bad.get("workouts"),
    )

    r = post_ios(client, body)

    assert r.status_code == 202, name
    assert [s.source_id for s in rows(session, Sample)] == ["good"]
    assert rows(session, SleepSession) == []
    assert rows(session, Workout) == []
    assert "4812.123" not in _log_text(caplog)
    assert "bad" not in _log_text(caplog)
