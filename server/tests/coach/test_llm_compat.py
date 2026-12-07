"""Anthropic-compatible local servers (Ollama): timeout, thinking switch, final-round note.

Ollama's ``/v1/messages`` ignores ``tool_choice`` and has no ``cache_control``
(https://docs.ollama.com/api/anthropic-compatibility), so the final round of every tool loop
also tells the model in words to stop calling tools. ``LLM_DISABLE_THINKING`` sends
``thinking: disabled``; ``LLM_TIMEOUT_SECONDS`` sets the client timeout.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy.orm import Session, sessionmaker

from app.coach.client import FINAL_ROUND_NOTE, build_client_or_none, final_round
from app.coach.service import run_chat
from app.config import get_settings
from tests.coach.helpers import (
    MODEL,
    NOW,
    FakeAnthropic,
    ScriptEntry,
    as_client,
    text_msg,
    tool_msg,
)


@pytest.fixture(autouse=True)
def _fresh_settings() -> Iterator[None]:
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _texts(message: dict[str, Any]) -> list[str]:
    content = message["content"]
    if isinstance(content, str):
        return [content]
    return [b["text"] for b in content if b.get("type") == "text"]


def test_final_round_appends_note_and_keeps_callers_messages() -> None:
    results: list[dict[str, Any]] = [{"type": "tool_result", "tool_use_id": "t1", "content": "x"}]
    messages: list[dict[str, Any]] = [
        {"role": "user", "content": "Hallo"},
        {"role": "user", "content": results},
    ]
    kwargs: dict[str, Any] = {"messages": messages}
    final_round(kwargs)

    assert kwargs["tool_choice"] == {"type": "none"}
    last = kwargs["messages"][-1]
    assert last["content"][0] == results[0]
    assert last["content"][-1] == {"type": "text", "text": FINAL_ROUND_NOTE}
    assert messages[-1]["content"] is results and len(results) == 1  # caller's list untouched


def test_final_round_wraps_string_content() -> None:
    kwargs: dict[str, Any] = {"messages": [{"role": "user", "content": "Briefing bitte"}]}
    final_round(kwargs)
    assert _texts(kwargs["messages"][-1]) == ["Briefing bitte", FINAL_ROUND_NOTE]


def test_chat_final_round_carries_the_note_only_there(
    seeded: Session, session_factory: sessionmaker[Session], fake: FakeAnthropic
) -> None:
    script: list[ScriptEntry] = [tool_msg(("get_overview", {})) for _ in range(8)]
    fake.script = [*script, text_msg("Fertig.")]
    list(run_chat(session_factory, as_client(fake), "Hallo", NOW, MODEL))

    assert len(fake.calls) == 9
    assert FINAL_ROUND_NOTE in _texts(fake.calls[8]["messages"][-1])
    for call in fake.calls[:8]:
        assert all(FINAL_ROUND_NOTE not in _texts(m) for m in call["messages"])


def test_thinking_is_not_sent_by_default(
    seeded: Session, session_factory: sessionmaker[Session], fake: FakeAnthropic
) -> None:
    fake.script = [text_msg("Hi.")]
    list(run_chat(session_factory, as_client(fake), "Hallo", NOW, MODEL))
    assert "thinking" not in fake.calls[0]


def test_disable_thinking_is_sent_on_every_call(
    monkeypatch: pytest.MonkeyPatch,
    seeded: Session,
    session_factory: sessionmaker[Session],
    fake: FakeAnthropic,
) -> None:
    monkeypatch.setenv("LLM_DISABLE_THINKING", "true")
    get_settings.cache_clear()
    fake.script = [tool_msg(("get_overview", {})), text_msg("Hi.")]
    list(run_chat(session_factory, as_client(fake), "Hallo", NOW, MODEL))
    assert len(fake.calls) == 2
    assert all(c["thinking"] == {"type": "disabled"} for c in fake.calls)


def test_timeout_comes_from_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-anthropic-key-not-a-secret")
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "240")
    get_settings.cache_clear()
    client = build_client_or_none()
    assert client is not None
    assert client.timeout == 240


def test_default_timeout_stays_sixty_seconds(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-anthropic-key-not-a-secret")
    get_settings.cache_clear()
    client = build_client_or_none()
    assert client is not None
    assert client.timeout == 60
