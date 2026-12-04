"""H3 (plan M8, ADR 0007): ``DELETE /api/data`` with ``{"confirm": "DELETE ALL DATA"}``.

Clears all user data tables; settings and push subscriptions are kept (ADR 0007).
Cookie auth needs the CSRF header like every unsafe method.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.base import Base
from app.db.models import (
    AgentLog,
    ChatMessage,
    CoachMemory,
    Insight,
    PushSubscription,
    RawPayload,
    Setting,
)
from tests.api.conftest import cookie_header, login_token

CONFIRM = {"confirm": "DELETE ALL DATA"}
KEPT = {"push_subscriptions"}


def _count(session: Session, table_name: str) -> int:
    table = Base.metadata.tables[table_name]
    session.expire_all()
    return session.scalar(select(func.count()).select_from(table)) or 0


@pytest.fixture
def populated(session: Session, seeded: Any) -> None:
    now = datetime(2026, 12, 1, tzinfo=UTC)
    session.add(ChatMessage(role="user", content="synthetic", created_at=now))
    session.add(CoachMemory(key="goal", value="synthetic goal"))
    session.add(Insight(kind="k", severity="info", title="t", body="b", dedupe_key="d1"))
    session.add(AgentLog(at=now, job="morning", action="done"))
    session.add(RawPayload(source="hae", received_at=now, body={}))
    session.add(Setting(key="share_daily_data", value=False))
    session.add(PushSubscription(endpoint="https://push.example.test/x", keys={"auth": "a"}))
    session.commit()


def test_delete_clears_all_user_tables(api: TestClient, session: Session, populated: None) -> None:
    for name in ("samples", "sleep_sessions", "plan_items", "daily_summary", "chat_messages"):
        assert _count(session, name) > 0
    resp = api.request("DELETE", "/api/data", json=CONFIRM)
    assert resp.status_code == 200
    body = resp.json()
    assert body["deleted"]["samples"] > 0
    assert set(body["kept"]) == KEPT
    for name in Base.metadata.tables:
        if name in KEPT or name == "settings":
            continue
        expected = 1 if name == "agent_log" else 0  # the audit entry of the wipe itself
        assert _count(session, name) == expected, name


def test_delete_removes_brief_and_keeps_only_allowlisted_settings(
    api: TestClient, session: Session, populated: None
) -> None:
    session.add(Setting(key="brief", value={"date": "2026-12-01", "text": "synthetic"}))
    session.add(Setting(key="push_test_last", value="2026-12-01T00:00:00+00:00"))
    session.add(Setting(key="unknown_future_key", value=1))
    for key, value in (
        ("quiet_hours", {"start": "21:00", "end": "06:00"}),
        ("llm_daily_limit", 30),
        ("llm_usage", {"date": "2026-12-01", "count": 3}),
        ("demo_measure", True),
        ("mcp_write_tools", False),
    ):
        session.add(Setting(key=key, value=value))
    session.commit()

    body = api.request("DELETE", "/api/data", json=CONFIRM).json()

    session.expire_all()
    keys = set(session.scalars(select(Setting.key)))
    assert keys == {
        "share_daily_data",
        "quiet_hours",
        "llm_daily_limit",
        "llm_usage",
        "demo_measure",
        "mcp_write_tools",
    }
    assert body["deleted"]["settings"] == 3
    quiet = session.get(Setting, "quiet_hours")
    assert quiet is not None and quiet.value == {"start": "21:00", "end": "06:00"}
    share = session.get(Setting, "share_daily_data")
    assert share is not None and share.value is False


def test_delete_keeps_push_subscriptions(
    api: TestClient, session: Session, populated: None
) -> None:
    api.request("DELETE", "/api/data", json=CONFIRM)
    session.expire_all()
    assert session.get(PushSubscription, "https://push.example.test/x") is not None


def test_delete_leaves_only_metadata_audit_entry(
    api: TestClient, session: Session, populated: None
) -> None:
    api.request("DELETE", "/api/data", json=CONFIRM)
    session.expire_all()
    [entry] = list(session.scalars(select(AgentLog)))
    assert (entry.job, entry.action) == ("api", "delete_all_data")
    assert entry.detail is not None
    assert entry.detail.startswith("tables=")


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"confirm": ""},
        {"confirm": "delete all data"},
        {"confirm": "DELETE ALL DATA "},
        {"confirm": True},
        {"confirm": "DELETE ALL DATA", "extra": 1},
    ],
)
def test_delete_without_exact_confirmation_is_422_and_keeps_data(
    api: TestClient, session: Session, populated: None, body: dict[str, Any]
) -> None:
    before = _count(session, "samples")
    resp = api.request("DELETE", "/api/data", json=body)
    assert resp.status_code == 422
    assert _count(session, "samples") == before


def test_delete_without_body_is_422(api: TestClient, session: Session, populated: None) -> None:
    assert api.request("DELETE", "/api/data").status_code == 422
    assert _count(session, "samples") > 0


def test_delete_requires_auth(app_client: TestClient, session: Session, populated: None) -> None:
    assert app_client.request("DELETE", "/api/data", json=CONFIRM).status_code == 401
    assert _count(session, "samples") > 0


def test_delete_with_cookie_needs_csrf_header(
    app_client: TestClient, session: Session, populated: None
) -> None:
    token = login_token(app_client)
    resp = app_client.request("DELETE", "/api/data", json=CONFIRM, headers=cookie_header(token))
    assert resp.status_code == 403
    assert _count(session, "samples") > 0


def test_delete_with_cookie_and_csrf_header(
    cookie_client: TestClient, session: Session, populated: None
) -> None:
    assert cookie_client.request("DELETE", "/api/data", json=CONFIRM).status_code == 200
    assert _count(session, "samples") == 0


def test_delete_is_idempotent(api: TestClient, populated: None) -> None:
    assert api.request("DELETE", "/api/data", json=CONFIRM).status_code == 200
    again = api.request("DELETE", "/api/data", json=CONFIRM)
    assert again.status_code == 200
    assert again.json()["deleted"]["samples"] == 0
