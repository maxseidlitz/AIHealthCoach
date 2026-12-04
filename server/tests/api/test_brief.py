"""E2 (plan M5 "Heute", brief §10, §11): ``POST /api/brief`` with the fake Anthropic client.

Contract: ``POST /api/brief`` -> 200 ``{text, created_at}``; generated with the coach model, read
tools only, one tool round like the chat, ~90 words in the prompt; counts against
``llm_daily_limit``; stored under setting ``brief`` = ``{date, text, created_at}``; 503 without
``ANTHROPIC_API_KEY``; 429 at the limit. ``overview.brief`` is only set if ``date`` == today.
No network: the client is ``tests.coach.helpers.FakeAnthropic``.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

import anthropic
import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models import Setting
from app.tools.registry import REGISTRY
from tests.api.conftest import local_today
from tests.coach.helpers import FakeAnthropic, system_text, text_msg, tool_msg

TEXT = "Heute etwas ruhiger: 1) 17:30 lockerer Lauf. 2) 21:30 Bildschirm-Stopp. 3) Früh schlafen."


def _usage(session: Session) -> Any:
    session.expire_all()
    row = session.get(Setting, "llm_usage")
    return None if row is None else row.value


def _stored_brief(session: Session) -> Any:
    session.expire_all()
    row = session.get(Setting, "brief")
    return None if row is None else row.value


def _age_brief(session: Session, seconds: int = 120) -> None:
    """Move the stored briefing's ``created_at`` into the past (beyond the 60 s cooldown)."""
    session.expire_all()
    row = session.get(Setting, "brief")
    assert row is not None
    value = dict(row.value)
    older = datetime.now(UTC) - timedelta(seconds=seconds)
    value["created_at"] = older.strftime("%Y-%m-%dT%H:%M:%SZ")
    row.value = value
    session.commit()


def test_brief_returns_text_and_created_at(api: TestClient, llm: FakeAnthropic) -> None:
    llm.script = [text_msg(TEXT)]
    before = datetime.now(UTC)
    resp = api.post("/api/brief")
    assert resp.status_code == 200
    body = resp.json()
    assert set(body) == {"text", "created_at"}
    assert body["text"] == TEXT
    assert body["created_at"].endswith("Z")
    created = datetime.fromisoformat(body["created_at"].replace("Z", "+00:00"))
    assert before - timedelta(seconds=2) <= created <= datetime.now(UTC) + timedelta(seconds=2)
    assert len(llm.calls) == 1


def test_brief_uses_coach_model_and_prompt(api: TestClient, llm: FakeAnthropic) -> None:
    llm.script = [text_msg(TEXT)]
    api.post("/api/brief")
    call = llm.calls[0]
    assert call["model"] == get_settings().coach_model
    assert "90" in system_text(call)  # brief: "max ~90 Wörter" lives in the prompt


def test_brief_offers_read_tools_only(api: TestClient, llm: FakeAnthropic) -> None:
    llm.script = [text_msg(TEXT)]
    api.post("/api/brief")
    offered = {t["name"] for t in llm.calls[0].get("tools", [])}
    writes = {name for name, tool in REGISTRY.items() if tool.writes}
    assert writes  # save_plan, request_health_check, remember
    assert offered
    assert not offered & writes
    assert offered <= set(REGISTRY)


def test_brief_tool_round_then_answer(
    api: TestClient, llm: FakeAnthropic, session: Session
) -> None:
    llm.script = [tool_msg(("get_overview", {})), text_msg(TEXT)]
    resp = api.post("/api/brief")
    assert resp.status_code == 200
    assert resp.json()["text"] == TEXT
    assert len(llm.calls) == 2
    # The answering call keeps the tools (API rule) but forbids using them.
    assert llm.calls[1]["tools"] == llm.calls[0]["tools"]
    assert llm.calls[1]["tool_choice"] == {"type": "none"}
    assert "tool_choice" not in llm.calls[0]
    last = llm.calls[1]["messages"][-1]
    assert last["role"] == "user"
    assert any(b.get("type") == "tool_result" for b in last["content"])
    assert _usage(session) == {"date": local_today().isoformat(), "count": 2}  # every call counts


def test_brief_counts_against_daily_limit(
    api: TestClient, llm: FakeAnthropic, session: Session
) -> None:
    llm.script = [text_msg(TEXT)]
    api.post("/api/brief")
    assert _usage(session) == {"date": local_today().isoformat(), "count": 1}
    assert api.get("/api/settings").json()["llm_calls_today"] == 1


def test_brief_429_at_limit_without_llm_call(
    api: TestClient, llm: FakeAnthropic, session: Session
) -> None:
    today = local_today().isoformat()
    session.add(Setting(key="llm_daily_limit", value=3))
    session.add(Setting(key="llm_usage", value={"date": today, "count": 3}))
    session.commit()
    resp = api.post("/api/brief")
    assert resp.status_code == 429
    assert isinstance(resp.json()["detail"], str)
    assert llm.calls == []
    assert _stored_brief(session) is None


def test_brief_last_allowed_call_on_the_threshold(
    api: TestClient, llm: FakeAnthropic, session: Session
) -> None:
    today = local_today().isoformat()
    session.add(Setting(key="llm_daily_limit", value=3))
    session.add(Setting(key="llm_usage", value={"date": today, "count": 2}))
    session.commit()
    llm.script = [text_msg(TEXT)]
    assert api.post("/api/brief").status_code == 200
    _age_brief(session)  # beyond the cooldown, so the limit decides
    llm.script = [text_msg(TEXT)]
    assert api.post("/api/brief").status_code == 429
    assert len(llm.calls) == 1


def test_brief_limit_of_yesterday_does_not_block(
    api: TestClient, llm: FakeAnthropic, session: Session
) -> None:
    yesterday = (local_today() - timedelta(days=1)).isoformat()
    session.add(Setting(key="llm_daily_limit", value=1))
    session.add(Setting(key="llm_usage", value={"date": yesterday, "count": 1}))
    session.commit()
    llm.script = [text_msg(TEXT)]
    assert api.post("/api/brief").status_code == 200


def test_brief_503_without_api_key(api: TestClient) -> None:
    resp = api.post("/api/brief")
    assert resp.status_code == 503
    assert isinstance(resp.json()["detail"], str)


def test_brief_503_does_not_count_or_store(api: TestClient, session: Session) -> None:
    api.post("/api/brief")
    assert _usage(session) is None
    assert _stored_brief(session) is None


def test_brief_stored_for_today_and_shown_in_overview(
    api: TestClient, llm: FakeAnthropic, session: Session
) -> None:
    assert api.get("/api/overview").json()["brief"] is None
    llm.script = [text_msg(TEXT)]
    body = api.post("/api/brief").json()
    stored = _stored_brief(session)
    assert stored == {
        "date": local_today().isoformat(),
        "text": TEXT,
        "created_at": stored["created_at"],
    }
    assert api.get("/api/overview").json()["brief"] == {
        "text": TEXT,
        "created_at": body["created_at"],
    }


def test_overview_ignores_brief_of_another_day(api: TestClient, session: Session) -> None:
    yesterday = (local_today() - timedelta(days=1)).isoformat()
    session.add(
        Setting(
            key="brief",
            value={"date": yesterday, "text": "gestern", "created_at": "2026-01-01T07:00:00Z"},
        )
    )
    session.commit()
    assert api.get("/api/overview").json()["brief"] is None


def test_overview_shows_stored_brief_of_today(api: TestClient, session: Session) -> None:
    session.add(
        Setting(
            key="brief",
            value={
                "date": local_today().isoformat(),
                "text": "heute",
                "created_at": "2026-12-03T06:30:00Z",
            },
        )
    )
    session.commit()
    assert api.get("/api/overview").json()["brief"] == {
        "text": "heute",
        "created_at": "2026-12-03T06:30:00Z",
    }


def test_new_brief_replaces_old_one(api: TestClient, llm: FakeAnthropic, session: Session) -> None:
    llm.script = [text_msg("erstes"), text_msg("zweites")]
    api.post("/api/brief")
    _age_brief(session)
    api.post("/api/brief")
    assert _stored_brief(session)["text"] == "zweites"
    assert api.get("/api/overview").json()["brief"]["text"] == "zweites"


def test_brief_works_with_share_daily_data_false(
    api: TestClient, llm: FakeAnthropic, session: Session
) -> None:
    session.add(Setting(key="share_daily_data", value=False))
    session.commit()
    llm.script = [text_msg(TEXT)]
    assert api.post("/api/brief").status_code == 200  # tools answer "locked", the call itself works


def test_brief_llm_failure_is_a_clean_5xx(
    api: TestClient, llm: FakeAnthropic, session: Session
) -> None:
    error = anthropic.APIConnectionError(
        request=httpx2.Request("POST", "https://api.invalid/v1/messages")
    )
    llm.script = [error]
    resp = api.post("/api/brief")
    assert resp.status_code in (502, 503, 504)
    assert isinstance(resp.json()["detail"], str)
    assert _stored_brief(session) is None


def test_brief_text_not_logged(
    api: TestClient, llm: FakeAnthropic, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    llm.script = [tool_msg(("get_overview", {})), text_msg(TEXT)]
    api.post("/api/brief")
    assert TEXT not in caplog.text


def test_brief_cooldown_returns_stored_brief_without_llm_call(
    api: TestClient, llm: FakeAnthropic, session: Session
) -> None:
    llm.script = [text_msg(TEXT)]
    first = api.post("/api/brief").json()
    second = api.post("/api/brief")
    assert second.status_code == 200
    assert second.json() == first
    assert len(llm.calls) == 1
    assert _usage(session) == {"date": local_today().isoformat(), "count": 1}


def test_brief_cooldown_also_applies_at_the_daily_limit(
    api: TestClient, llm: FakeAnthropic, session: Session
) -> None:
    llm.script = [text_msg(TEXT)]
    session.add(Setting(key="llm_daily_limit", value=1))
    session.commit()
    first = api.post("/api/brief").json()
    again = api.post("/api/brief")
    assert again.status_code == 200
    assert again.json() == first


def test_brief_after_cooldown_generates_a_new_one(
    api: TestClient, llm: FakeAnthropic, session: Session
) -> None:
    llm.script = [text_msg("erstes"), text_msg("zweites")]
    api.post("/api/brief")
    _age_brief(session, seconds=61)
    assert api.post("/api/brief").json()["text"] == "zweites"
    assert len(llm.calls) == 2


def test_brief_cooldown_ignores_a_brief_of_another_day(
    api: TestClient, llm: FakeAnthropic, session: Session
) -> None:
    yesterday = (local_today() - timedelta(days=1)).isoformat()
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    session.add(Setting(key="brief", value={"date": yesterday, "text": "alt", "created_at": now}))
    session.commit()
    llm.script = [text_msg(TEXT)]
    assert api.post("/api/brief").json()["text"] == TEXT


def test_brief_409_while_chat_lock_is_held(api: TestClient, llm: FakeAnthropic) -> None:
    from app.coach import routes

    assert routes.try_acquire_chat()
    try:
        assert api.post("/api/brief").status_code == 409
    finally:
        routes.release_chat()
    assert llm.calls == []


def test_brief_502_when_the_model_returns_nothing(api: TestClient, llm: FakeAnthropic) -> None:
    llm.script = [text_msg("   ")]
    resp = api.post("/api/brief")
    assert resp.status_code == 502
    assert resp.json()["detail"] == "briefing unavailable"
