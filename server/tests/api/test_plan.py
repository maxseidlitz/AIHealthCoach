"""E2 (plan M5 "Pläne", brief §9 get_plan, §12.1): plan endpoints.

Contract: ``GET /api/plan?from=&to=`` (default today-7 .. today+30) ->
``[{id,date,time,title,minutes,type,note,done,created_by}]`` sorted; ``PATCH /api/plan/{id}
{done:bool}`` -> 200 object; ``DELETE /api/plan/{id}`` -> 204. Seed (brief §14): 2 items today
(17:30 Training 30 min with note, 18:15 Wellness 1 min), +2, +3, +4, +5 days.
"""

from __future__ import annotations

from datetime import date, time, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.db.models import PlanItem, Setting
from tests.api.conftest import local_today

KEYS = {"id", "date", "time", "title", "minutes", "type", "note", "done", "created_by"}


def _add(session: Session, day: date, title: str = "Test", at: time | None = time(9, 0)) -> int:
    item = PlanItem(
        date=day, time=at, title=title, minutes=20, type="Wellness", created_by="user", done=False
    )
    session.add(item)
    session.commit()
    return item.id


def test_plan_default_range_seeded(api: TestClient) -> None:
    today = local_today()
    resp = api.get("/api/plan")
    assert resp.status_code == 200
    items = resp.json()
    assert len(items) == 6
    for item in items:
        assert set(item) == KEYS
        assert isinstance(item["id"], int)
        assert isinstance(item["done"], bool)
        assert item["type"] in {"Training", "Wellness"}
        assert item["created_by"] == "coach"
        assert item["done"] is False
    assert [i["date"] for i in items] == [
        (today + timedelta(days=d)).isoformat() for d in (0, 0, 2, 3, 4, 5)
    ]
    first = items[0]
    assert first["title"] == "Lockerer Lauf, Zone 2"
    assert first["time"].startswith("17:30")
    assert first["minutes"] == 30
    assert first["type"] == "Training"
    assert first["note"] == "Ersetzt die Intervalle \u2013 HRV unter Baseline"
    assert items[1]["time"].startswith("18:15")
    assert items[1]["type"] == "Wellness"
    assert items[2]["note"] is None


def test_plan_sorted_by_date_then_time(empty_api: TestClient, session: Session) -> None:
    today = local_today()
    _add(session, today + timedelta(days=1), "c", time(18, 0))
    _add(session, today + timedelta(days=1), "b", time(7, 30))
    _add(session, today, "z", time(23, 0))
    _add(session, today - timedelta(days=1), "a", time(12, 0))
    titles = [i["title"] for i in empty_api.get("/api/plan").json()]
    assert titles == ["a", "z", "b", "c"]


def test_plan_default_range_boundaries(empty_api: TestClient, session: Session) -> None:
    today = local_today()
    for offset in (-8, -7, 30, 31):
        _add(session, today + timedelta(days=offset), f"d{offset}")
    titles = {i["title"] for i in empty_api.get("/api/plan").json()}
    assert titles == {"d-7", "d30"}  # today-7 .. today+30 inclusive


def test_plan_from_to_filter_inclusive(api: TestClient) -> None:
    today = local_today()
    resp = api.get(
        "/api/plan",
        params={
            "from": (today + timedelta(days=3)).isoformat(),
            "to": (today + timedelta(days=4)).isoformat(),
        },
    )
    assert [i["title"] for i in resp.json()] == [
        "Intervalle 6 \u00d7 3 Min",
        "Bildschirm-Stopp, Lesen",
    ]
    only_today = api.get(
        "/api/plan", params={"from": today.isoformat(), "to": today.isoformat()}
    ).json()
    assert len(only_today) == 2


def test_plan_outside_explicit_range_excluded(api: TestClient) -> None:
    far = (local_today() + timedelta(days=100)).isoformat()
    assert api.get("/api/plan", params={"from": far, "to": far}).json() == []


@pytest.mark.parametrize("params", [{"from": "morgen"}, {"to": "2026-13-40"}, {"from": "26-1-1"}])
def test_plan_invalid_dates_422(api: TestClient, params: dict[str, Any]) -> None:
    assert api.get("/api/plan", params=params).status_code == 422


def test_plan_empty_database(empty_api: TestClient) -> None:
    assert empty_api.get("/api/plan").json() == []


def test_patch_done_roundtrip(api: TestClient) -> None:
    item = api.get("/api/plan").json()[0]
    resp = api.patch(f"/api/plan/{item['id']}", json={"done": True})
    assert resp.status_code == 200
    body = resp.json()
    assert set(body) == KEYS
    assert body["id"] == item["id"]
    assert body["done"] is True
    assert {k: v for k, v in body.items() if k != "done"} == {
        k: v for k, v in item.items() if k != "done"
    }
    assert api.get("/api/plan").json()[0]["done"] is True
    assert api.patch(f"/api/plan/{item['id']}", json={"done": False}).json()["done"] is False
    assert api.get("/api/plan").json()[0]["done"] is False


def test_patch_only_changes_that_item(api: TestClient) -> None:
    items = api.get("/api/plan").json()
    api.patch(f"/api/plan/{items[2]['id']}", json={"done": True})
    assert [i["done"] for i in api.get("/api/plan").json()] == [
        False,
        False,
        True,
        False,
        False,
        False,
    ]


def test_patch_unknown_id_404(api: TestClient) -> None:
    resp = api.patch("/api/plan/99999", json={"done": True})
    assert resp.status_code == 404
    assert isinstance(resp.json()["detail"], str)


@pytest.mark.parametrize("body", [{}, {"done": "nope"}, {"done": None}, {"done": [True]}])
def test_patch_invalid_body_422(api: TestClient, body: dict[str, Any]) -> None:
    item_id = api.get("/api/plan").json()[0]["id"]
    assert api.patch(f"/api/plan/{item_id}", json=body).status_code == 422


def test_patch_invalid_id_422(api: TestClient) -> None:
    assert api.patch("/api/plan/abc", json={"done": True}).status_code == 422


def test_delete_plan_item(api: TestClient, session: Session) -> None:
    items = api.get("/api/plan").json()
    target = items[1]["id"]
    resp = api.delete(f"/api/plan/{target}")
    assert resp.status_code == 204
    assert resp.content == b""
    assert [i["id"] for i in api.get("/api/plan").json()] == [
        i["id"] for i in items if i["id"] != target
    ]
    session.expire_all()
    assert session.get(PlanItem, target) is None
    assert api.delete(f"/api/plan/{target}").status_code == 404


def test_delete_unknown_id_404(api: TestClient) -> None:
    assert api.delete("/api/plan/99999").status_code == 404


def test_plan_not_blocked_by_share_daily_data_false(api: TestClient, session: Session) -> None:
    session.add(Setting(key="share_daily_data", value=False))
    session.commit()
    assert len(api.get("/api/plan").json()) == 6
