"""E2 (plan M5 "Daten", brief §6 settings/coach_memory, §12.1, §13): settings, memory, status.

Contract: ``GET /api/settings`` -> ``{share_daily_data, goal, demo_measure, llm_daily_limit,
llm_calls_today}``; ``PUT /api/settings`` partial (``share_daily_data``, ``goal`` <= 120 ->
``coach_memory["goal"]``, ``demo_measure``) -> new state. ``GET /api/memory`` -> ``[{key,value}]``;
``PUT /api/memory/{key} {value<=500}``; ``DELETE /api/memory/{key}`` -> 204 (key
``^[a-z0-9_]{1,64}$``). ``GET /api/status`` -> ``{sources:[{id,label,last_at,count}],
agent_log:[{at,job,action,detail}] (12 newest)}``. ``share_daily_data=false`` locks the AI only.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import AgentLog, CalendarEvent, Checkin, CoachMemory, Setting
from tests.api.conftest import local_today

SETTINGS_KEYS = {
    "share_daily_data",
    "goal",
    "demo_measure",
    "quiet_hours",
    "llm_daily_limit",
    "llm_calls_today",
}


# --- settings ------------------------------------------------------------------------------


def test_settings_defaults(empty_api: TestClient) -> None:
    resp = empty_api.get("/api/settings")
    assert resp.status_code == 200
    assert resp.json() == {
        "share_daily_data": True,
        "goal": "",
        "demo_measure": False,
        "llm_daily_limit": 60,  # brief §10: default 60
        "quiet_hours": {"start": "22:00", "end": "07:00"},
        "llm_calls_today": 0,
    }


def test_settings_llm_counters(empty_api: TestClient, session: Session) -> None:
    today = local_today().isoformat()
    session.add(Setting(key="llm_usage", value={"date": today, "count": 7}))
    session.add(Setting(key="llm_daily_limit", value=30))
    session.commit()
    body = empty_api.get("/api/settings").json()
    assert body["llm_calls_today"] == 7
    assert body["llm_daily_limit"] == 30


def test_settings_llm_calls_of_yesterday_do_not_count(
    empty_api: TestClient, session: Session
) -> None:
    yesterday = (local_today() - timedelta(days=1)).isoformat()
    session.add(Setting(key="llm_usage", value={"date": yesterday, "count": 59}))
    session.commit()
    assert empty_api.get("/api/settings").json()["llm_calls_today"] == 0


def test_settings_put_share_daily_data(empty_api: TestClient, session: Session) -> None:
    resp = empty_api.put("/api/settings", json={"share_daily_data": False})
    assert resp.status_code == 200
    body = resp.json()
    assert set(body) == SETTINGS_KEYS
    assert body["share_daily_data"] is False
    assert empty_api.get("/api/settings").json()["share_daily_data"] is False
    session.expire_all()
    row = session.get(Setting, "share_daily_data")
    assert row is not None
    assert row.value is False  # real JSON boolean (the AI side fails closed on anything else)
    assert (
        empty_api.put("/api/settings", json={"share_daily_data": True}).json()["share_daily_data"]
        is True
    )


def test_settings_put_demo_measure(empty_api: TestClient) -> None:
    body = empty_api.put("/api/settings", json={"demo_measure": True}).json()
    assert body["demo_measure"] is True
    assert body["share_daily_data"] is True  # partial update leaves the rest alone
    assert empty_api.get("/api/settings").json()["demo_measure"] is True


def test_settings_put_goal_goes_to_coach_memory(empty_api: TestClient, session: Session) -> None:
    body = empty_api.put("/api/settings", json={"goal": "Halbmarathon unter 2 h"}).json()
    assert body["goal"] == "Halbmarathon unter 2 h"
    session.expire_all()
    row = session.get(CoachMemory, "goal")
    assert row is not None
    assert row.value == "Halbmarathon unter 2 h"
    assert {"key": "goal", "value": "Halbmarathon unter 2 h"} in empty_api.get("/api/memory").json()
    assert empty_api.get("/api/overview").json()["goal"] == "Halbmarathon unter 2 h"


def test_settings_goal_length_boundary(empty_api: TestClient) -> None:
    assert empty_api.put("/api/settings", json={"goal": "x" * 120}).status_code == 200
    assert empty_api.put("/api/settings", json={"goal": "x" * 121}).status_code == 422
    assert empty_api.get("/api/settings").json()["goal"] == "x" * 120


def test_settings_goal_from_memory_is_reflected(empty_api: TestClient, session: Session) -> None:
    session.add(CoachMemory(key="goal", value="Ziel aus dem Coach"))
    session.commit()
    assert empty_api.get("/api/settings").json()["goal"] == "Ziel aus dem Coach"


def test_settings_partial_put_keeps_other_values(empty_api: TestClient) -> None:
    empty_api.put("/api/settings", json={"goal": "A", "demo_measure": True})
    empty_api.put("/api/settings", json={"share_daily_data": False})
    body = empty_api.get("/api/settings").json()
    assert (body["goal"], body["demo_measure"], body["share_daily_data"]) == ("A", True, False)


def test_settings_empty_put_changes_nothing(empty_api: TestClient) -> None:
    before = empty_api.get("/api/settings").json()
    resp = empty_api.put("/api/settings", json={})
    assert resp.status_code == 200
    assert resp.json() == before


@pytest.mark.parametrize(
    "body",
    [
        {"share_daily_data": "maybe"},
        {"share_daily_data": []},
        {"demo_measure": {"a": 1}},
        {"goal": 5},
        {"goal": ["x"]},
    ],
)
def test_settings_invalid_types_422(empty_api: TestClient, body: dict[str, Any]) -> None:
    assert empty_api.put("/api/settings", json=body).status_code == 422
    assert empty_api.get("/api/settings").json()["share_daily_data"] is True


def test_share_daily_data_false_does_not_lock_ui_endpoints(api: TestClient) -> None:
    """Brief §9/E2: the lock applies to the AI only, never to the user's own UI."""
    api.put("/api/settings", json={"share_daily_data": False})
    overview = api.get("/api/overview")
    assert overview.status_code == 200
    assert overview.json()["hrv_ms"] == pytest.approx(41.0, abs=0.05)
    assert overview.json()["readiness"] is not None
    trend = api.get("/api/trend", params={"metric": "hrv", "days": 14})
    assert trend.status_code == 200
    assert trend.json()["points"][-1]["value"] == pytest.approx(41.0, abs=0.05)
    assert api.get("/api/patterns").status_code == 200
    assert api.get("/api/checkins").status_code == 200
    assert api.get("/api/plan").status_code == 200
    assert api.get("/api/calendar").status_code == 200
    assert api.get("/api/workouts").status_code == 200
    assert api.get("/api/status").status_code == 200


# --- quiet hours (M6 F9, brief §11) ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("start", "end"),
    [
        ("21:30", "06:45"),  # over midnight
        ("07:00", "22:00"),  # same day
        ("00:00", "23:59"),
        ("23:59", "00:00"),
        ("00:00", "00:01"),
    ],
)
def test_quiet_hours_put_and_get(
    empty_api: TestClient, session: Session, start: str, end: str
) -> None:
    resp = empty_api.put("/api/settings", json={"quiet_hours": {"start": start, "end": end}})
    assert resp.status_code == 200
    assert resp.json()["quiet_hours"] == {"start": start, "end": end}
    assert set(resp.json()) == SETTINGS_KEYS
    assert empty_api.get("/api/settings").json()["quiet_hours"] == {"start": start, "end": end}
    session.expire_all()
    row = session.get(Setting, "quiet_hours")  # the key the notifier reads (plan "Notify-API")
    assert row is not None
    assert row.value == {"start": start, "end": end}


@pytest.mark.parametrize(
    "value",
    [
        {"start": "22:00", "end": "22:00"},  # start must differ from end
        {"start": "00:00", "end": "00:00"},
        {"start": "7:00", "end": "22:00"},  # HH:MM with two digits
        {"start": "07:00", "end": "9:30"},
        {"start": "24:00", "end": "07:00"},
        {"start": "22:60", "end": "07:00"},
        {"start": "22:00:00", "end": "07:00"},
        {"start": "22.00", "end": "07:00"},
        {"start": "ab:cd", "end": "07:00"},
        {"start": "", "end": "07:00"},
        {"start": "22:00", "end": ""},
        {"start": "22:00"},
        {"end": "07:00"},
        {},
        {"start": 2200, "end": 700},
        {"start": None, "end": None},
        "22:00-07:00",
        ["22:00", "07:00"],
        5,
    ],
)
def test_quiet_hours_invalid_422_and_unchanged(empty_api: TestClient, value: Any) -> None:
    empty_api.put("/api/settings", json={"quiet_hours": {"start": "21:00", "end": "06:00"}})
    resp = empty_api.put("/api/settings", json={"quiet_hours": value})
    assert resp.status_code == 422
    assert empty_api.get("/api/settings").json()["quiet_hours"] == {
        "start": "21:00",
        "end": "06:00",
    }


def test_quiet_hours_untouched_by_other_puts(empty_api: TestClient) -> None:
    empty_api.put("/api/settings", json={"quiet_hours": {"start": "21:00", "end": "06:00"}})
    empty_api.put("/api/settings", json={"goal": "Halbmarathon", "demo_measure": True})
    empty_api.put("/api/settings", json={})
    body = empty_api.get("/api/settings").json()
    assert body["quiet_hours"] == {"start": "21:00", "end": "06:00"}
    assert body["goal"] == "Halbmarathon"


def test_quiet_hours_put_does_not_reset_other_settings(empty_api: TestClient) -> None:
    empty_api.put("/api/settings", json={"share_daily_data": False, "goal": "A"})
    empty_api.put("/api/settings", json={"quiet_hours": {"start": "21:00", "end": "06:00"}})
    body = empty_api.get("/api/settings").json()
    assert (body["share_daily_data"], body["goal"]) == (False, "A")


def test_quiet_hours_corrupt_stored_value_reads_as_default(
    empty_api: TestClient, session: Session
) -> None:
    session.add(Setting(key="quiet_hours", value="kaputt"))
    session.commit()
    resp = empty_api.get("/api/settings")
    assert resp.status_code == 200
    assert resp.json()["quiet_hours"] == {"start": "22:00", "end": "07:00"}


# --- memory --------------------------------------------------------------------------------


def test_memory_empty(empty_api: TestClient) -> None:
    assert empty_api.get("/api/memory").json() == []


def test_memory_put_get_delete(empty_api: TestClient, session: Session) -> None:
    resp = empty_api.put("/api/memory/knie", json={"value": "Linkes Knie schonen"})
    assert resp.status_code in (200, 204)
    assert empty_api.get("/api/memory").json() == [{"key": "knie", "value": "Linkes Knie schonen"}]
    empty_api.put("/api/memory/knie", json={"value": "geheilt"})  # overwrite
    assert empty_api.get("/api/memory").json() == [{"key": "knie", "value": "geheilt"}]
    deleted = empty_api.delete("/api/memory/knie")
    assert deleted.status_code == 204
    assert deleted.content == b""
    assert empty_api.get("/api/memory").json() == []
    session.expire_all()
    assert session.scalar(select(func.count()).select_from(CoachMemory)) == 0


@pytest.mark.parametrize("key", ["a", "a1_b2", "0", "_", "k" * 64])
def test_memory_valid_keys(empty_api: TestClient, key: str) -> None:
    assert empty_api.put(f"/api/memory/{key}", json={"value": "v"}).status_code in (200, 204)
    assert {"key": key, "value": "v"} in empty_api.get("/api/memory").json()


@pytest.mark.parametrize("key", ["Goal", "k" * 65, "a-b", "a.b", "ä", "a b", "KNIE"])
def test_memory_invalid_keys_rejected(empty_api: TestClient, key: str) -> None:
    resp = empty_api.put(f"/api/memory/{key}", json={"value": "v"})
    assert resp.status_code in (404, 422)
    assert empty_api.get("/api/memory").json() == []


def test_memory_value_length_boundary(empty_api: TestClient) -> None:
    assert empty_api.put("/api/memory/k", json={"value": "x" * 500}).status_code in (200, 204)
    assert empty_api.put("/api/memory/k", json={"value": "x" * 501}).status_code == 422
    assert empty_api.get("/api/memory").json() == [{"key": "k", "value": "x" * 500}]


@pytest.mark.parametrize("body", [{}, {"value": 5}, {"value": None}, {"wert": "x"}])
def test_memory_invalid_body_422(empty_api: TestClient, body: dict[str, Any]) -> None:
    assert empty_api.put("/api/memory/k", json=body).status_code == 422


def test_memory_delete_missing_key(empty_api: TestClient) -> None:
    assert empty_api.delete("/api/memory/nicht_da").status_code in (204, 404)


def test_memory_delete_invalid_key(empty_api: TestClient) -> None:
    assert empty_api.delete("/api/memory/BAD-KEY").status_code in (404, 422)


def test_memory_listing_has_all_keys(empty_api: TestClient) -> None:
    for key in ("b", "a", "c"):
        empty_api.put(f"/api/memory/{key}", json={"value": key.upper()})
    items = empty_api.get("/api/memory").json()
    assert {i["key"]: i["value"] for i in items} == {"a": "A", "b": "B", "c": "C"}
    assert all(set(i) == {"key", "value"} for i in items)


# --- status --------------------------------------------------------------------------------


def test_status_empty_database(empty_api: TestClient) -> None:
    body = empty_api.get("/api/status").json()
    assert set(body) == {"sources", "agent_log"}
    assert {s["id"] for s in body["sources"]} == {"hae", "calendar", "checkins", "mcp"}
    for source in body["sources"]:
        assert set(source) == {"id", "label", "last_at", "count"}
        assert isinstance(source["label"], str)
        assert source["label"]
        assert source["last_at"] is None
        assert source["count"] == 0
    assert body["agent_log"] == []


def test_status_seeded_sources(api: TestClient, session: Session) -> None:
    body = api.get("/api/status").json()
    sources = {s["id"]: s for s in body["sources"]}
    assert set(sources) == {"hae", "calendar", "checkins", "mcp"}
    assert sources["calendar"]["count"] == session.scalar(
        select(func.count()).select_from(CalendarEvent)
    )
    assert sources["calendar"]["last_at"] is not None
    assert sources["calendar"]["last_at"].endswith("Z")
    assert sources["checkins"]["count"] == session.scalar(select(func.count()).select_from(Checkin))
    latest = session.scalar(select(func.max(Checkin.at)))
    assert latest is not None
    last_at = datetime.fromisoformat(sources["checkins"]["last_at"].replace("Z", "+00:00"))
    assert last_at == latest.replace(tzinfo=UTC)
    for source in sources.values():
        assert isinstance(source["count"], int)


def test_status_agent_log_twelve_newest_first(empty_api: TestClient, session: Session) -> None:
    base = datetime.now(UTC) - timedelta(hours=1)
    for n in range(15):
        session.add(
            AgentLog(
                at=base + timedelta(minutes=n), job="recompute", action=f"a{n}", detail=f"d{n}"
            )
        )
    session.commit()
    log = empty_api.get("/api/status").json()["agent_log"]
    assert len(log) == 12
    assert [e["action"] for e in log] == [f"a{n}" for n in range(14, 2, -1)]
    assert set(log[0]) == {"at", "job", "action", "detail"}
    assert log[0]["job"] == "recompute"
    assert log[0]["detail"] == "d14"
    assert log[0]["at"].endswith("Z")


def test_status_agent_log_exactly_twelve(empty_api: TestClient, session: Session) -> None:
    now = datetime.now(UTC)
    for n in range(12):
        session.add(AgentLog(at=now - timedelta(minutes=n), job="j", action=f"a{n}", detail=None))
    session.commit()
    log = empty_api.get("/api/status").json()["agent_log"]
    assert len(log) == 12
    assert log[0]["detail"] is None


# --- logging -------------------------------------------------------------------------------


def test_no_user_content_in_logs(empty_api: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    secret_goal = "GEHEIM-ZIEL-4711-synthetic"  # noqa: S105
    secret_memory = "GEHEIM-NOTIZ-0815-synthetic"  # noqa: S105
    empty_api.put("/api/settings", json={"goal": secret_goal})
    empty_api.put("/api/memory/notiz", json={"value": secret_memory})
    empty_api.post("/api/checkins", json={"stress": 3, "energy": 3, "note": secret_memory})
    empty_api.get("/api/overview")
    empty_api.delete("/api/memory/notiz")
    assert secret_goal not in caplog.text
    assert secret_memory not in caplog.text
