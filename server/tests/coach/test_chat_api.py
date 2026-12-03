"""D2, D7, D8 (brief §10, plan M4 "Endpoints"): SSE chat endpoint, auth, 409, logs, history.

Contract (docs/loop/m4-plan.md): ``POST /api/chat`` body ``{"message": str}`` (1-2000 chars,
body limit 8 KB) -> ``text/event-stream`` with ``data: {json}\\n\\n`` events ``text``/``tool``/
``done``/``error``; Bearer ``API_TOKEN`` (>= 32 chars, else 503); missing ``ANTHROPIC_API_KEY``
-> 503 before the stream; running chat -> 409; ``GET /api/chat?limit=`` (default 50, max 200)
ascending ``[{role, content, created_at}]``; ``DELETE /api/chat`` -> 204.
ASSUMPTION: the 8 KB body limit answers 413 (same as the ingest endpoints).
"""

from __future__ import annotations

import dataclasses
import json
import logging
import threading
from datetime import UTC, datetime, timedelta
from typing import Any

import anthropic
import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models import ChatMessage, CoachMemory
from app.tools.registry import REGISTRY
from tests.coach.conftest import API_TOKEN, AUTH
from tests.coach.helpers import FakeAnthropic, deltas, result_text, text_msg, tool_msg, tool_results

URL = "/api/chat"
SECRET = "GEHEIM-4711-synthetic"  # noqa: S105


def _post(c: TestClient, message: str = "Hallo", headers: dict[str, str] | None = None) -> Any:
    return c.post(URL, json={"message": message}, headers=AUTH if headers is None else headers)


def _events(resp: Any) -> list[dict[str, Any]]:
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("text/event-stream")
    out: list[dict[str, Any]] = []
    for block in resp.text.split("\n\n"):
        if not block.strip():
            continue
        assert block.startswith("data: "), block
        assert "\n" not in block  # one data line per event
        out.append(json.loads(block[len("data: ") :]))
    return out


def _count(session: Session) -> int:
    session.expire_all()
    return int(session.execute(select(func.count()).select_from(ChatMessage)).scalar_one())


def _api_error(kind: type[anthropic.APIConnectionError]) -> anthropic.APIConnectionError:
    return kind(request=httpx2.Request("POST", "https://api.invalid/v1/messages"))


# --- D2: SSE -----------------------------------------------------------------------------


def test_sse_text_then_done(chat_client: TestClient, fake: FakeAnthropic) -> None:
    fake.script = [text_msg("Guten Morgen, dein Schlaf war ok.")]
    events = _events(_post(chat_client))
    assert events[-1] == {"type": "done"}
    assert all(e["type"] in {"text", "tool", "done", "error"} for e in events)
    assert [e["type"] for e in events].count("done") == 1
    assert deltas(events) == "Guten Morgen, dein Schlaf war ok."
    assert all(isinstance(e["delta"], str) for e in events if e["type"] == "text")
    assert not any(e["type"] == "error" for e in events)


def test_sse_tool_status_carries_name_before_text(
    chat_client: TestClient, fake: FakeAnthropic
) -> None:
    fake.script = [
        tool_msg(("get_days", {"days": 3})),
        text_msg("Du hast gut geschlafen."),
    ]
    events = _events(_post(chat_client))
    types = [e["type"] for e in events]
    assert events[0] == {"type": "tool", "name": "get_days"}
    assert types.index("tool") < types.index("text")
    assert types[-1] == "done"
    assert len(fake.calls) == 2


def test_sse_model_text_in_tool_round_is_streamed(
    chat_client: TestClient, fake: FakeAnthropic
) -> None:
    fake.script = [
        tool_msg(("get_overview", {}), text="Ich schaue kurz nach. "),
        text_msg("Alles im Rahmen."),
    ]
    events = _events(_post(chat_client))
    assert deltas(events).endswith("Alles im Rahmen.")
    assert deltas(events).startswith("Ich schaue kurz nach. ")


def test_sse_llm_unavailable_on_api_error(chat_client: TestClient, fake: FakeAnthropic) -> None:
    fake.script = [_api_error(anthropic.APIConnectionError)]
    events = _events(_post(chat_client))
    assert events[-1] == {"type": "error", "code": "llm_unavailable"}
    assert not any(e["type"] == "done" for e in events)


def test_sse_llm_unavailable_on_timeout(chat_client: TestClient, fake: FakeAnthropic) -> None:
    fake.script = [_api_error(anthropic.APITimeoutError)]
    events = _events(_post(chat_client))
    assert events[-1] == {"type": "error", "code": "llm_unavailable"}


def test_sse_internal_error_is_generic(chat_client: TestClient, fake: FakeAnthropic) -> None:
    fake.script = [RuntimeError(SECRET)]
    events = _events(_post(chat_client))
    assert events[-1] == {"type": "error", "code": "internal"}
    assert SECRET not in json.dumps(events)


def test_error_does_not_leave_chat_locked(chat_client: TestClient, fake: FakeAnthropic) -> None:
    fake.script = [_api_error(anthropic.APIConnectionError), text_msg("Wieder da.")]
    _events(_post(chat_client))
    assert _events(_post(chat_client))[-1] == {"type": "done"}


def test_user_message_stored_even_when_llm_fails(
    chat_client: TestClient, fake: FakeAnthropic, session: Session
) -> None:
    fake.script = [_api_error(anthropic.APIConnectionError)]
    _events(_post(chat_client, "Bleibt gespeichert"))
    session.expire_all()
    rows = session.scalars(select(ChatMessage).order_by(ChatMessage.id)).all()
    assert [(r.role, r.content) for r in rows] == [("user", "Bleibt gespeichert")]


@pytest.mark.parametrize("message", ["", 5, None])
def test_invalid_message_is_422(chat_client: TestClient, fake: FakeAnthropic, message: Any) -> None:
    resp = chat_client.post(URL, json={"message": message}, headers=AUTH)
    assert resp.status_code == 422
    assert fake.calls == []


def test_missing_message_field_is_422(chat_client: TestClient) -> None:
    assert chat_client.post(URL, json={}, headers=AUTH).status_code == 422


def test_message_length_boundary(chat_client: TestClient, fake: FakeAnthropic) -> None:
    fake.script = [text_msg("ok")]
    assert _events(_post(chat_client, "x" * 2000))[-1] == {"type": "done"}  # exactly at limit
    assert _post(chat_client, "x" * 2001).status_code == 422  # one over
    assert len(fake.calls) == 1


def test_body_over_8kb_is_rejected(chat_client: TestClient, fake: FakeAnthropic) -> None:
    resp = chat_client.post(
        URL, content=json.dumps({"message": "x", "pad": "y" * 9000}), headers=AUTH
    )
    assert resp.status_code == 413
    assert fake.calls == []


# --- D7: auth, 503, 409, logs -------------------------------------------------------------


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer wrong-token-wrong-token-wrong-token-xx"},
        {"Authorization": API_TOKEN},  # no scheme
        {"Authorization": f"Basic {API_TOKEN}"},
        {"Authorization": "Bearer "},
    ],
)
def test_wrong_or_missing_bearer_is_401(
    chat_client: TestClient, fake: FakeAnthropic, headers: dict[str, str]
) -> None:
    assert chat_client.post(URL, json={"message": "hi"}, headers=headers).status_code == 401
    assert chat_client.get(URL, headers=headers).status_code == 401
    assert chat_client.delete(URL, headers=headers).status_code == 401
    assert fake.calls == []


def test_ingest_and_mcp_tokens_do_not_open_the_chat(
    chat_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = "other-token-other-token-other-token-123456"
    monkeypatch.setenv("INGEST_TOKEN", other)
    monkeypatch.setenv("MCP_TOKEN", other)
    get_settings.cache_clear()
    assert _post(chat_client, headers={"Authorization": f"Bearer {other}"}).status_code == 401


def test_no_api_token_configured_is_503(
    chat_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("API_TOKEN")
    get_settings.cache_clear()
    assert _post(chat_client).status_code == 503
    assert _post(chat_client, headers={}).status_code == 503
    assert chat_client.get(URL, headers=AUTH).status_code == 503


@pytest.mark.parametrize("length,status", [(31, 503), (32, 200)])
def test_api_token_length_boundary(
    chat_client: TestClient,
    fake: FakeAnthropic,
    monkeypatch: pytest.MonkeyPatch,
    length: int,
    status: int,
) -> None:
    token = "t" * length
    monkeypatch.setenv("API_TOKEN", token)
    get_settings.cache_clear()
    fake.script = [text_msg("ok")]
    resp = _post(chat_client, headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == status


def test_missing_anthropic_key_is_503_before_stream(
    chat_client: TestClient, fake: FakeAnthropic, monkeypatch: pytest.MonkeyPatch, session: Session
) -> None:
    from app.coach.client import get_llm_client
    from app.main import app

    # The real dependency decides (the fixture's fake would hide a missing key).
    app.dependency_overrides.pop(get_llm_client)
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    get_settings.cache_clear()
    resp = _post(chat_client)
    assert resp.status_code == 503
    assert not resp.headers["content-type"].startswith("text/event-stream")
    assert fake.calls == []
    assert _count(session) == 0


def test_parallel_chat_gets_409_and_lock_is_released(
    chat_client: TestClient, fake: FakeAnthropic
) -> None:
    started, release = threading.Event(), threading.Event()

    def slow(_kwargs: dict[str, Any]) -> Any:
        started.set()
        assert release.wait(timeout=10)
        return text_msg("langsam")

    fake.script = [slow, text_msg("danach")]
    first: dict[str, Any] = {}

    def run_first() -> None:
        first["resp"] = _post(chat_client, "erste")

    worker = threading.Thread(target=run_first)
    worker.start()
    try:
        assert started.wait(timeout=10)
        second = _post(chat_client, "zweite")
        assert second.status_code == 409
    finally:
        release.set()
        worker.join(timeout=10)
    assert not worker.is_alive()
    assert _events(first["resp"])[-1] == {"type": "done"}
    assert len(fake.calls) == 1  # the rejected request never reached the model
    assert _events(_post(chat_client, "dritte"))[-1] == {"type": "done"}


def test_logs_contain_no_content_or_values(
    chat_client: TestClient,
    fake: FakeAnthropic,
    caplog: pytest.LogCaptureFixture,
    session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Brief §13 / plan M4: no message text, memory, tool arguments/results in any log."""
    session.add(CoachMemory(key="note", value=f"memory {SECRET}"))
    session.commit()

    tool = REGISTRY["get_overview"]

    def boom(*_a: Any, **_k: Any) -> dict[str, Any]:
        raise RuntimeError(f"hrv 47.3 {SECRET}")

    monkeypatch.setitem(REGISTRY, "get_overview", dataclasses.replace(tool, handler=boom))
    fake.script = [
        tool_msg(
            ("remember", {"key": "goal", "value": f"value {SECRET}"}),
            ("get_overview", {}),
            text=f"assistant {SECRET}",
        ),
        text_msg(f"answer {SECRET}"),
    ]
    caplog.set_level(logging.DEBUG)
    events = _events(_post(chat_client, f"user message {SECRET}"))

    assert events[-1] == {"type": "done"}
    assert SECRET not in caplog.text
    assert "47.3" not in caplog.text
    for record in caplog.records:
        assert SECRET not in record.getMessage()
    # the failing tool is visible to the model only as a generic error
    results = tool_results(fake.calls[1])
    failed = next(r for r in results if r["tool_use_id"] == "toolu_2")
    assert failed["is_error"] is True
    assert SECRET not in result_text(failed) and "RuntimeError" not in result_text(failed)


def test_logs_on_llm_failure_contain_no_content(
    chat_client: TestClient, fake: FakeAnthropic, caplog: pytest.LogCaptureFixture
) -> None:
    fake.script = [_api_error(anthropic.APIConnectionError)]
    caplog.set_level(logging.DEBUG)
    _events(_post(chat_client, f"user message {SECRET}"))
    assert SECRET not in caplog.text


# --- D8: history --------------------------------------------------------------------------


def _add_messages(session: Session, count: int) -> None:
    base = datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
    for i in range(count):
        session.add(
            ChatMessage(
                role="user" if i % 2 == 0 else "assistant",
                content=f"m{i}",
                created_at=base + timedelta(minutes=i),
            )
        )
    session.commit()


def test_history_empty(chat_client: TestClient) -> None:
    resp = chat_client.get(URL, headers=AUTH)
    assert resp.status_code == 200
    assert resp.json() == []


def test_history_after_chat_has_exact_shape(chat_client: TestClient, fake: FakeAnthropic) -> None:
    fake.script = [text_msg("Antwort")]
    _events(_post(chat_client, "Frage"))
    rows = chat_client.get(URL, headers=AUTH).json()
    assert [(r["role"], r["content"]) for r in rows] == [
        ("user", "Frage"),
        ("assistant", "Antwort"),
    ]
    assert all(set(r) == {"role", "content", "created_at"} for r in rows)
    stamps = [datetime.fromisoformat(r["created_at"]) for r in rows]
    assert all(s.tzinfo is not None for s in stamps)
    assert stamps[0] <= stamps[1]


def test_history_created_at_is_the_stored_instant(
    chat_client: TestClient, session: Session
) -> None:
    session.add(
        ChatMessage(role="user", content="x", created_at=datetime(2026, 7, 1, 10, 30, tzinfo=UTC))
    )
    session.commit()
    (row,) = chat_client.get(URL, headers=AUTH).json()
    assert datetime.fromisoformat(row["created_at"]) == datetime(2026, 7, 1, 10, 30, tzinfo=UTC)


def test_history_default_limit_50_returns_latest_ascending(
    chat_client: TestClient, session: Session
) -> None:
    _add_messages(session, 60)
    rows = chat_client.get(URL, headers=AUTH).json()
    assert [r["content"] for r in rows] == [f"m{i}" for i in range(10, 60)]


def test_history_limit_parameter(chat_client: TestClient, session: Session) -> None:
    _add_messages(session, 60)
    rows = chat_client.get(URL, params={"limit": 3}, headers=AUTH).json()
    assert [r["content"] for r in rows] == ["m57", "m58", "m59"]
    assert len(chat_client.get(URL, params={"limit": 200}, headers=AUTH).json()) == 60
    assert len(chat_client.get(URL, params={"limit": 1}, headers=AUTH).json()) == 1


@pytest.mark.parametrize("limit", [0, -1, 201, "abc"])
def test_history_limit_out_of_range_is_422(chat_client: TestClient, limit: Any) -> None:
    assert chat_client.get(URL, params={"limit": limit}, headers=AUTH).status_code == 422


def test_history_limit_200_boundary_with_many_rows(
    chat_client: TestClient, session: Session
) -> None:
    _add_messages(session, 205)
    rows = chat_client.get(URL, params={"limit": 200}, headers=AUTH).json()
    assert len(rows) == 200
    assert rows[0]["content"] == "m5" and rows[-1]["content"] == "m204"


def test_delete_clears_messages_only(chat_client: TestClient, session: Session) -> None:
    _add_messages(session, 4)
    session.add(CoachMemory(key="goal", value="synthetic goal"))
    session.commit()
    resp = chat_client.delete(URL, headers=AUTH)
    assert resp.status_code == 204
    assert resp.content == b""
    assert chat_client.get(URL, headers=AUTH).json() == []
    assert _count(session) == 0
    assert session.get(CoachMemory, "goal") is not None


def test_delete_on_empty_history_is_204(chat_client: TestClient) -> None:
    assert chat_client.delete(URL, headers=AUTH).status_code == 204


def test_delete_while_chat_running_does_not_break_next_chat(
    chat_client: TestClient, fake: FakeAnthropic
) -> None:
    fake.script = [text_msg("a"), text_msg("b")]
    _events(_post(chat_client, "eins"))
    assert chat_client.delete(URL, headers=AUTH).status_code == 204
    _events(_post(chat_client, "zwei"))
    rows = chat_client.get(URL, headers=AUTH).json()
    assert [(r["role"], r["content"]) for r in rows] == [("user", "zwei"), ("assistant", "b")]
