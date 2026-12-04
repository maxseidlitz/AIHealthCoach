"""Contract test server <-> Swift encoder (plan M7 G4; docs/loop/m7-plan.md).

``server/tests/fixtures/ios/payload_v1.json`` is the source of truth for the wire format; the
Swift package keeps a byte-identical copy that the Swift tests decode/encode against
(``ios/BaselineSync/Core/Tests/Fixtures/payload_v1.json`` per the G4 row; the plan's Swift
structure also names ``Tests/BaselineCoreTests/Fixtures/``, both locations are accepted).
The fixture is synthetic (no real health data). Time format produced by the Swift encoder:
ISO-8601 UTC with ``Z`` and whole seconds; keys are snake_case.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models import Sample, SleepSession, Workout
from tests.ingest.helpers import TEST_TOKEN
from tests.ingest.ios_helpers import SERVER_FIXTURE, load_json, post_ios, rows

REPO = Path(__file__).resolve().parents[3]
SWIFT_FIXTURE_DIRS = [
    REPO / "ios" / "BaselineSync" / "Core" / "Tests" / "Fixtures",
    REPO / "ios" / "BaselineSync" / "Core" / "Tests" / "BaselineCoreTests" / "Fixtures",
]
SWIFT_FIXTURES = [d / "payload_v1.json" for d in SWIFT_FIXTURE_DIRS]

ALL_TYPES = {
    "hrv",
    "resting_hr",
    "heart_rate",
    "steps",
    "active_energy",
    "vo2max",
    "respiratory_rate",
}
TIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
SAMPLE_KEYS = {"type", "uuid", "start", "end", "value", "unit"}
SLEEP_KEYS = {"uuid", "start", "end", "asleep_min", "deep_min", "rem_min", "core_min", "awake_min"}
WORKOUT_KEYS = {
    "uuid",
    "type",
    "start",
    "end",
    "duration_min",
    "energy_kcal",
    "avg_hr",
    "distance_km",
}


@pytest.fixture
def fixture() -> dict[str, Any]:
    assert SERVER_FIXTURE.is_file(), f"missing {SERVER_FIXTURE}"
    data = load_json(SERVER_FIXTURE)
    assert isinstance(data, dict)
    return data


@pytest.fixture
def token(monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv("INGEST_TOKEN", TEST_TOKEN)
    get_settings.cache_clear()
    return TEST_TOKEN


def test_fixture_is_schema_version_1_and_covers_all_types(fixture: dict[str, Any]) -> None:
    assert fixture["schema_version"] == 1
    assert {s["type"] for s in fixture["samples"]} == ALL_TYPES
    assert len(fixture["sleep"]) >= 1
    assert len(fixture["workouts"]) >= 1
    assert len(fixture["deleted"]) >= 1


def test_fixture_uses_swift_encoder_wire_format(fixture: dict[str, Any]) -> None:
    for s in fixture["samples"]:
        assert set(s) == SAMPLE_KEYS
    for sl in fixture["sleep"]:
        assert set(sl) == SLEEP_KEYS
    for w in fixture["workouts"]:
        assert set(w) <= WORKOUT_KEYS
        assert {"uuid", "type", "start", "end", "duration_min"} <= set(w)
    times = [
        x[k]
        for x in (*fixture["samples"], *fixture["sleep"], *fixture["workouts"])
        for k in ("start", "end")
    ]
    assert times
    assert all(TIME_RE.match(t) for t in times), times


def test_fixture_uuids_are_unique_and_within_limit(fixture: dict[str, Any]) -> None:
    ids = [x["uuid"] for x in (*fixture["samples"], *fixture["sleep"], *fixture["workouts"])]
    assert len(ids) == len(set(ids))
    assert all(1 <= len(i) <= 64 for i in [*ids, *fixture["deleted"]])


def test_server_accepts_fixture_and_imports_every_row(
    client: TestClient, session: Session, token: str, fixture: dict[str, Any]
) -> None:
    deleted = set(fixture["deleted"])

    r = post_ios(client, fixture)

    assert r.status_code == 202
    expected_samples = {s["uuid"] for s in fixture["samples"]} - deleted
    expected_sleep = {s["uuid"] for s in fixture["sleep"]} - deleted
    expected_workouts = {w["uuid"] for w in fixture["workouts"]} - deleted
    assert {s.source_id for s in rows(session, Sample, "ios")} == expected_samples
    assert {s.source_id for s in rows(session, SleepSession, "ios")} == expected_sleep
    assert {w.source_id for w in rows(session, Workout, "ios")} == expected_workouts
    # No row of the fixture may be dropped for a wrong unit.
    assert {s.metric for s in rows(session, Sample, "ios")} == {
        s["type"] for s in fixture["samples"] if s["uuid"] not in deleted
    }


def test_fixture_import_is_idempotent(
    client: TestClient, session: Session, token: str, fixture: dict[str, Any]
) -> None:
    assert post_ios(client, fixture).status_code == 202
    counts = (
        len(rows(session, Sample)),
        len(rows(session, SleepSession)),
        len(rows(session, Workout)),
    )

    assert post_ios(client, fixture).status_code == 202

    assert counts == (
        len(rows(session, Sample)),
        len(rows(session, SleepSession)),
        len(rows(session, Workout)),
    )


def test_swift_fixture_exists() -> None:
    existing = [p for p in SWIFT_FIXTURES if p.is_file()]
    assert existing, f"Swift fixture missing, expected one of {[str(p) for p in SWIFT_FIXTURES]}"


def test_swift_fixture_is_byte_identical_to_server_fixture() -> None:
    existing = [p for p in SWIFT_FIXTURES if p.is_file()]
    assert existing, "Swift fixture missing"
    server_bytes = SERVER_FIXTURE.read_bytes()
    for path in existing:
        assert path.read_bytes() == server_bytes, f"{path} differs from {SERVER_FIXTURE}"


def test_swift_fixture_is_accepted_by_the_server(
    client: TestClient, session: Session, token: str
) -> None:
    existing = [p for p in SWIFT_FIXTURES if p.is_file()]
    assert existing, "Swift fixture missing"

    r = post_ios(client, load_json(existing[0]))

    assert r.status_code == 202
    assert len(rows(session, Sample, "ios")) > 0
