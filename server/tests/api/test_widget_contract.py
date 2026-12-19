"""W3 (docs/loop/m10-plan.md): the widget summary of the server fits the shared Swift fixture.

Fixture ``ios/BaselineSync/Core/Tests/Fixtures/widget_summary_v1.json`` is the contract example
of the plan ("Server-Vertrag GET /widget/summary"), synthetic; the Swift decoder tests
(``BaselineCore``, W4) read the same file. The schema derived from it: same keys at every level,
same JSON type per key (``number`` covers integer and fraction), ``null`` allowed for scalar
values (the contract: "Werte null, wenn nicht berechenbar"), ``next`` items shaped like the
fixture's items. Seed data: ``scripts.seed_testdata`` (brief §14). Time is frozen.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.db.models import Setting
from scripts.seed_testdata import seed
from tests.api.widget_support import (
    WIDGET_AUTH,
    WIDGET_TOKEN,
    WIDGET_URL,
    configure_widget_token,
    freeze_now,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
FIXTURE = (
    REPO_ROOT / "ios" / "BaselineSync" / "Core" / "Tests" / "Fixtures" / "widget_summary_v1.json"
)
TODAY = date(2026, 12, 4)
NOW = datetime(2026, 12, 4, 6, 42, tzinfo=UTC)  # 07:42 Berlin, like the fixture

# Keys that are never null (structure of the response, not computed values).
NON_NULL = {"schema_version", "generated_at", "date", "data_state", "plan", "next"}


def json_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int | float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    raise AssertionError(f"not a JSON value: {value!r}")


def assert_fits(schema: Any, actual: Any, path: str = "$", nullable: bool = True) -> None:
    """``actual`` has the shape of the example ``schema`` (see module docstring)."""
    expected_type = json_type(schema)
    actual_type = json_type(actual)
    if actual_type == "null":
        assert nullable, f"{path}: null not allowed"
        return
    assert actual_type == expected_type, f"{path}: {actual_type} instead of {expected_type}"
    if isinstance(schema, dict):
        assert set(actual) == set(schema), f"{path}: keys {sorted(actual)} != {sorted(schema)}"
        for key, sub in schema.items():
            child_nullable = path != "$" or key not in NON_NULL
            assert_fits(sub, actual[key], f"{path}.{key}", child_nullable)
    elif isinstance(schema, list):
        assert schema, f"{path}: example array must not be empty"
        for i, item in enumerate(actual):
            assert_fits(schema[0], item, f"{path}[{i}]", nullable=False)


def assert_formats(body: dict[str, Any]) -> None:
    assert body["schema_version"] == 1
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", body["generated_at"])
    assert re.fullmatch(r"\d{4}-\d\d-\d\d", body["date"])
    assert body["data_state"] in {"ok", "empty"}
    assert body["readiness_label"] in {None, "good", "limited", "low"}
    if body["readiness"] is not None:
        assert isinstance(body["readiness"], int)  # like /api/overview (brief §8: integer score)
    assert isinstance(body["plan"]["done"], int)
    assert isinstance(body["plan"]["total"], int)
    assert 0 <= body["plan"]["done"] <= body["plan"]["total"]
    assert len(body["next"]) <= 3
    for item in body["next"]:
        assert re.fullmatch(r"\d\d:\d\d", item["time"])
        assert item["kind"] in {"plan", "health_check"}
        assert item["type"] in {"training", "wellness"}
        assert "_" not in item["title"] or item["kind"] == "plan"


@pytest.fixture
def fixture_body() -> dict[str, Any]:
    data = json.loads(FIXTURE.read_text("utf-8"))
    assert isinstance(data, dict)
    return data


@pytest.fixture
def widget(app_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    configure_widget_token(monkeypatch, WIDGET_TOKEN)
    freeze_now(monkeypatch, NOW)
    return app_client


def test_fixture_is_the_contract_example(fixture_body: dict[str, Any]) -> None:
    assert fixture_body == {
        "schema_version": 1,
        "generated_at": "2026-12-04T06:42:00Z",
        "date": "2026-12-04",
        "data_state": "ok",
        "readiness": 26,
        "readiness_label": "low",
        "hrv_ms": 41,
        "hrv_baseline": 49,
        "rhr": 58,
        "rhr_baseline": 55,
        "sleep_h": 6.2,
        "sleep_baseline_h": 7.25,
        "brief_line": "Heute locker bleiben: Zone-2-Lauf statt Intervallen.",
        "plan": {"done": 1, "total": 2},
        "next": [
            {"time": "17:30", "title": "Lockerer Lauf, Zone 2", "kind": "plan", "type": "training"},
            {"time": "18:15", "title": "1 Min Atmung", "kind": "health_check", "type": "wellness"},
        ],
    }
    assert_formats(fixture_body)


def test_seeded_response_fits_fixture_schema(
    widget: TestClient, session: Session, fixture_body: dict[str, Any]
) -> None:
    seed(session, days=60, seed=7, today=TODAY)
    session.merge(
        Setting(
            key="brief",
            value={
                "date": TODAY.isoformat(),
                "text": "**Heute locker bleiben:** Zone-2-Lauf statt Intervallen. Mehr folgt.",
                "created_at": "2026-12-04T05:30:00Z",
            },
        )
    )
    session.commit()
    resp = widget.get(WIDGET_URL, headers=WIDGET_AUTH)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert_fits(fixture_body, body)
    assert_formats(body)
    # Seed: every value is computable, so nothing the fixture has as a value may be null here.
    for key, value in fixture_body.items():
        if value is not None:
            assert body[key] is not None, key
    assert body["next"], "seed has open items after 07:42"


def test_empty_response_fits_fixture_schema(
    widget: TestClient, fixture_body: dict[str, Any]
) -> None:
    resp = widget.get(WIDGET_URL, headers=WIDGET_AUTH)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert_fits(fixture_body, body)
    assert_formats(body)
    assert body["data_state"] == "empty"
