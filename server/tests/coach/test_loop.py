"""D3 (brief §10): tool loop on the server, at most 8 tool rounds per answer.

Plan M4 "Tool-Loop": handlers via ``call_tool(..., allow_writes=True)``; ``ToolError`` ->
``tool_result`` with ``is_error=true`` and ``str(error)``; unexpected exception -> generic error
text, log only tool name + exception type; after 8 rounds one last call with the same ``tools`` and ``tool_choice`` none;
write tools are committed after each successful tool round; ``tool_calls_json`` of the stored
assistant message holds ``[{"name", "arguments"}]`` only.
"""

from __future__ import annotations

import dataclasses
import logging
from typing import Any

import anthropic
import httpx2
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.coach.service import run_chat
from app.db.models import ChatMessage, CoachMemory
from app.tools.registry import REGISTRY
from tests.coach.helpers import (
    MODEL,
    NOW,
    FakeAnthropic,
    as_client,
    deltas,
    result_text,
    text_msg,
    tool_msg,
    tool_results,
)

SECRET = "GEHEIM-0815-synthetic"  # noqa: S105


def _chat(
    factory: sessionmaker[Session], fake: FakeAnthropic, message: str = "Hallo"
) -> list[dict[str, Any]]:
    return list(run_chat(factory, as_client(fake), message, NOW, MODEL))


def _overview_round() -> Any:
    return tool_msg(("get_overview", {}))


def test_eight_tool_rounds_then_final_call_with_tool_choice_none(
    seeded: Session, session_factory: sessionmaker[Session], fake: FakeAnthropic
) -> None:
    fake.script = [_overview_round() for _ in range(8)] + [text_msg("Zusammenfassung.")]
    events = _chat(session_factory, fake)

    assert len(fake.calls) == 9
    assert all("tools" in c and c["tools"] for c in fake.calls[:8])
    assert fake.calls[8]["tools"] == fake.calls[0]["tools"]  # API needs tools next to tool blocks
    assert fake.calls[8]["tool_choice"] == {"type": "none"}
    assert all("tool_choice" not in c for c in fake.calls[:8])
    assert fake.calls[8].get("system")  # ...but keeps the system prompt
    assert [e["type"] for e in events].count("tool") == 8
    assert deltas(events) == "Zusammenfassung."
    assert events[-1] == {"type": "done"}


def test_seven_tool_rounds_keep_tools_on_the_answering_call(
    seeded: Session, session_factory: sessionmaker[Session], fake: FakeAnthropic
) -> None:
    fake.script = [_overview_round() for _ in range(7)] + [text_msg("Fertig.")]
    events = _chat(session_factory, fake)
    assert len(fake.calls) == 8
    assert all(c.get("tools") for c in fake.calls)  # the model could still have used a tool
    assert all("tool_choice" not in c for c in fake.calls)
    assert [e["type"] for e in events].count("tool") == 7


def test_model_ignoring_the_tool_ban_is_not_executed_and_loop_ends(
    seeded: Session, session_factory: sessionmaker[Session], fake: FakeAnthropic
) -> None:
    fake.script = [_overview_round() for _ in range(8)] + [
        tool_msg(("remember", {"key": "goal", "value": "neunte Runde"}), text="Letzter Text")
    ]
    events = _chat(session_factory, fake)

    assert len(fake.calls) == 9  # no tenth call
    assert [e["type"] for e in events].count("tool") == 8  # ninth tool_use never announced
    assert events[-1] == {"type": "done"}
    seeded.expire_all()
    assert seeded.get(CoachMemory, "goal") is None  # and not executed


def test_tool_use_is_echoed_and_result_is_linked_by_id(
    seeded: Session, session_factory: sessionmaker[Session], fake: FakeAnthropic
) -> None:
    fake.script = [tool_msg(("get_days", {"days": 2})), text_msg("ok")]
    _chat(session_factory, fake, "Wie war die Woche?")

    messages = fake.calls[1]["messages"]
    assistant, user = messages[-2], messages[-1]
    assert assistant["role"] == "assistant"
    blocks = [b for b in assistant["content"] if _type(b) == "tool_use"]
    assert [(_get(b, "id"), _get(b, "name")) for b in blocks] == [("toolu_1", "get_days")]
    assert user["role"] == "user"
    (res,) = tool_results(fake.calls[1])
    assert res["tool_use_id"] == "toolu_1"
    assert not res.get("is_error")
    assert result_text(res)  # real tool output (seed data), not empty
    assert "date" in result_text(res)


def test_several_tool_uses_in_one_round_count_once_and_share_one_user_message(
    seeded: Session, session_factory: sessionmaker[Session], fake: FakeAnthropic
) -> None:
    fake.script = [
        tool_msg(("get_overview", {}), ("get_days", {"days": 1}), ("get_plan", {})),
        text_msg("ok"),
    ]
    events = _chat(session_factory, fake)
    results = tool_results(fake.calls[1])
    assert [r["tool_use_id"] for r in results] == ["toolu_1", "toolu_2", "toolu_3"]
    assert [e["name"] for e in events if e["type"] == "tool"] == [
        "get_overview",
        "get_days",
        "get_plan",
    ]
    assert len(fake.calls) == 2


def test_tool_error_becomes_error_result_and_loop_continues(
    seeded: Session, session_factory: sessionmaker[Session], fake: FakeAnthropic
) -> None:
    fake.script = [
        tool_msg(("does_not_exist", {}), ("get_days", {"days": 99})),
        text_msg("Entschuldigung."),
    ]
    events = _chat(session_factory, fake)
    unknown, invalid = tool_results(fake.calls[1])
    assert unknown["is_error"] is True and "does_not_exist" in result_text(unknown)
    assert invalid["is_error"] is True and "days" in result_text(invalid)
    assert events[-1] == {"type": "done"}


def test_unexpected_exception_gives_generic_error_and_logs_only_type_and_tool(
    seeded: Session,
    session_factory: sessionmaker[Session],
    fake: FakeAnthropic,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def boom(*_a: Any, **_k: Any) -> dict[str, Any]:
        raise RuntimeError(f"HRV 47.3 {SECRET}")

    monkeypatch.setitem(
        REGISTRY, "get_overview", dataclasses.replace(REGISTRY["get_overview"], handler=boom)
    )
    fake.script = [_overview_round(), text_msg("Das hat nicht geklappt.")]
    caplog.set_level(logging.DEBUG)
    events = _chat(session_factory, fake)

    (res,) = tool_results(fake.calls[1])
    assert res["is_error"] is True
    text = result_text(res)
    assert text and SECRET not in text and "47.3" not in text and "Traceback" not in text
    assert SECRET not in caplog.text and "47.3" not in caplog.text
    assert "get_overview" in caplog.text and "RuntimeError" in caplog.text
    assert events[-1] == {"type": "done"}


def test_tool_event_is_emitted_before_the_tool_runs(
    seeded: Session, session_factory: sessionmaker[Session], fake: FakeAnthropic
) -> None:
    fake.script = [
        tool_msg(("remember", {"key": "goal", "value": "Halbmarathon"})),
        text_msg("Gemerkt."),
    ]
    gen = run_chat(session_factory, as_client(fake), "Merk dir das", NOW, MODEL)
    first = next(gen)
    assert first == {"type": "tool", "name": "remember"}
    with session_factory() as other:
        assert other.get(CoachMemory, "goal") is None  # not executed yet
    rest = list(gen)
    assert rest[-1] == {"type": "done"}
    with session_factory() as other:
        row = other.get(CoachMemory, "goal")
        assert row is not None and row.value == "Halbmarathon"


def test_write_tool_is_committed_before_a_later_round_fails(
    seeded: Session, session_factory: sessionmaker[Session], fake: FakeAnthropic
) -> None:
    error = anthropic.APIConnectionError(request=httpx2.Request("POST", "https://api.invalid/"))
    fake.script = [tool_msg(("remember", {"key": "injury", "value": "Knie links"})), error]
    events = _chat(session_factory, fake)
    assert events[-1] == {"type": "error", "code": "llm_unavailable"}
    with session_factory() as other:
        row = other.get(CoachMemory, "injury")
        assert row is not None and row.value == "Knie links"


def test_stored_assistant_message_has_final_text_and_calls_without_results(
    seeded: Session, session_factory: sessionmaker[Session], fake: FakeAnthropic
) -> None:
    remember_args = {"key": "goal", "value": "10 km unter 50 Minuten"}
    fake.script = [
        tool_msg(("get_days", {"days": 3}), text="Moment."),
        tool_msg(("remember", remember_args)),
        text_msg("Gespeichert."),
    ]
    _chat(session_factory, fake, "Ziel 10 km")

    with session_factory() as other:
        rows = other.scalars(select(ChatMessage).order_by(ChatMessage.id)).all()
    assert [(r.role, r.content) for r in rows] == [
        ("user", "Ziel 10 km"),
        ("assistant", "Gespeichert."),
    ]
    assert rows[0].tool_calls_json is None
    calls = rows[1].tool_calls_json
    assert calls == [
        {"name": "get_days", "arguments": {"days": 3}},
        {"name": "remember", "arguments": remember_args},
    ]


def test_answer_without_tools_stores_no_tool_calls(
    session_factory: sessionmaker[Session], fake: FakeAnthropic
) -> None:
    fake.script = [text_msg("Hallo!")]
    _chat(session_factory, fake)
    with session_factory() as other:
        row = other.scalars(select(ChatMessage).where(ChatMessage.role == "assistant")).one()
    assert row.tool_calls_json in (None, [])


def test_text_deltas_concatenate_to_the_answer(
    session_factory: sessionmaker[Session], fake: FakeAnthropic
) -> None:
    fake.script = [text_msg("Ein längerer Satz mit Umlauten: Ruhepuls, Größe.")]
    events = _chat(session_factory, fake)
    assert deltas(events) == "Ein längerer Satz mit Umlauten: Ruhepuls, Größe."
    assert sum(e["type"] == "text" for e in events) >= 2  # streamed, not one blob


def _type(block: Any) -> str:
    return str(block["type"] if isinstance(block, dict) else block.type)


def _get(block: Any, key: str) -> Any:
    return block[key] if isinstance(block, dict) else getattr(block, key)
