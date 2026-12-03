"""M4 fix round: chat lock lifetime, limit bookkeeping, separator, memory budget, DELETE 409."""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.coach import routes
from app.coach.prompts import MEMORY_TOTAL_MAX_CHARS, MEMORY_TRUNCATED_NOTE, build_system
from app.coach.service import run_chat
from app.db.models import ChatMessage
from app.tools.settings import set_setting
from tests.coach.conftest import AUTH
from tests.coach.helpers import (
    MODEL,
    NOW,
    TODAY,
    FakeAnthropic,
    as_client,
    deltas,
    text_msg,
    tool_msg,
)


def _chat(factory: sessionmaker[Session], fake: FakeAnthropic) -> list[dict[str, Any]]:
    return list(run_chat(factory, as_client(fake), "Hallo", NOW, MODEL))


def _wait(predicate: Any, timeout: float = 5.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.01)
    return bool(predicate())


def test_lock_is_held_until_the_worker_ends_after_client_disconnect() -> None:
    gate = threading.Event()
    closed = threading.Event()

    def events() -> Iterator[dict[str, Any]]:
        try:
            yield {"type": "text", "delta": "a"}
            assert gate.wait(timeout=10)  # worker is busy (e.g. inside the Anthropic call)
            yield {"type": "text", "delta": "b"}
            yield {"type": "text", "delta": "never sent"}
        finally:
            closed.set()

    assert routes._chat_lock.acquire(blocking=False)
    out, cancel = routes._start_worker(events())
    sse = routes._sse(out, cancel)
    assert next(sse).startswith("data: ")
    sse.close()  # client disconnects
    assert cancel.is_set()
    assert routes._chat_lock.locked()  # worker still runs: no second chat may start
    assert not routes._chat_lock.acquire(blocking=False)

    gate.set()
    assert _wait(lambda: not routes._chat_lock.locked())
    assert closed.is_set()  # the run was closed cleanly after the current step


def test_lock_is_released_when_the_stream_fails() -> None:
    def events() -> Iterator[dict[str, Any]]:
        yield {"type": "text", "delta": "a"}
        raise RuntimeError("boom")

    assert routes._chat_lock.acquire(blocking=False)
    out, cancel = routes._start_worker(events())
    assert len(list(routes._sse(out, cancel))) == 1
    assert not routes._chat_lock.locked()


def test_delete_during_running_chat_is_409_and_works_afterwards(
    chat_client: TestClient, fake: FakeAnthropic
) -> None:
    assert routes._chat_lock.acquire(blocking=False)
    try:
        assert chat_client.delete("/api/chat", headers=AUTH).status_code == 409
    finally:
        routes._chat_lock.release()
    assert chat_client.delete("/api/chat", headers=AUTH).status_code == 204


def test_limit_in_later_round_stores_executed_tool_calls(
    seeded: Session, session_factory: sessionmaker[Session], fake: FakeAnthropic
) -> None:
    set_setting(seeded, "llm_daily_limit", 1)
    seeded.commit()
    fake.script = [tool_msg(("get_days", {"days": 2}))]
    events = _chat(session_factory, fake)
    assert events[-1] == {"type": "done"}
    with session_factory() as s:
        row = s.scalars(select(ChatMessage).where(ChatMessage.role == "assistant")).one()
    assert row.tool_calls_json == [{"name": "get_days", "arguments": {"days": 2}}]


def test_rounds_with_text_are_separated_by_a_paragraph_break(
    seeded: Session, session_factory: sessionmaker[Session], fake: FakeAnthropic
) -> None:
    fake.script = [
        tool_msg(("get_overview", {}), text="Moment."),
        tool_msg(("get_days", {"days": 2})),  # no text: no separator
        text_msg("Fertig."),
    ]
    events = _chat(session_factory, fake)
    assert deltas(events) == "Moment.\n\nFertig."
    with session_factory() as s:
        row = s.scalars(select(ChatMessage).where(ChatMessage.role == "assistant")).one()
    assert row.content == "Fertig."


def test_empty_final_text_is_not_stored(
    session_factory: sessionmaker[Session], fake: FakeAnthropic
) -> None:
    fake.script = [text_msg("")]
    events = _chat(session_factory, fake)
    assert events[-1] == {"type": "done"}
    with session_factory() as s:
        assert s.scalars(select(ChatMessage).where(ChatMessage.role == "assistant")).all() == []


def test_memory_block_is_capped_in_total_in_key_order() -> None:
    memory = {f"k{i:02d}": "x" * 500 for i in range(20)}
    block = build_system(memory, TODAY)[1]["text"]
    assert block.count("x" * 500) <= MEMORY_TOTAL_MAX_CHARS // 500
    assert "k00:" in block
    assert "k19:" not in block
    assert MEMORY_TRUNCATED_NOTE in block
    assert block.index("k00:") < block.index(MEMORY_TRUNCATED_NOTE)


def test_small_memory_is_complete_without_note() -> None:
    block = build_system({"goal": "10 km", "a": "b"}, TODAY)[1]["text"]
    assert "goal: 10 km" in block and "a: b" in block
    assert MEMORY_TRUNCATED_NOTE not in block


def test_post_chat_still_streams_and_releases_the_lock(
    chat_client: TestClient, fake: FakeAnthropic
) -> None:
    fake.script = [text_msg("Hi")]
    resp = chat_client.post("/api/chat", json={"message": "Hallo"}, headers=AUTH)
    assert resp.status_code == 200 and '"done"' in resp.text
    assert _wait(lambda: not routes._chat_lock.locked())
