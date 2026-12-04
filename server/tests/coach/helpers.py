"""Helpers for the M4 coach tests (docs/loop/m4-plan.md, brief §10).

Fake Anthropic client: ``client.messages.stream(**kwargs)`` is a context manager exposing
``.text_stream`` and ``.get_final_message()`` like the real SDK helper
(https://docs.claude.com/en/api/messages-streaming). It returns real
``anthropic.types.Message`` objects (anthropic==2.17.0), follows a script (one entry per call)
and records the keyword arguments of every call. No network access. All data is synthetic.
"""

from __future__ import annotations

import copy
from collections.abc import Callable, Iterator
from datetime import date, datetime
from types import TracebackType
from typing import Any, cast
from zoneinfo import ZoneInfo

import anthropic
from anthropic.types import ContentBlock, Message, TextBlock, ToolUseBlock, Usage

BERLIN = ZoneInfo("Europe/Berlin")
TODAY = date(2026, 12, 3)  # Thursday, same day as the M3 tool tests
NOW = datetime(2026, 12, 3, 20, 0, tzinfo=BERLIN)
MODEL = "claude-test-model"

LIMIT_MESSAGE = "Für heute ist das Limit an Coach-Anfragen erreicht. Morgen geht es weiter."

ScriptEntry = Message | Exception | Callable[[dict[str, Any]], Message]


def _message(content: list[ContentBlock], stop_reason: str) -> Message:
    return Message.model_validate(
        {
            "id": "msg_test",
            "type": "message",
            "role": "assistant",
            "model": MODEL,
            "content": [block.model_dump() for block in content],
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": Usage(input_tokens=1, output_tokens=1).model_dump(),
        }
    )


def text_msg(text: str) -> Message:
    """Final answer (``stop_reason=end_turn``)."""
    return _message([TextBlock(type="text", text=text)], "end_turn")


def tool_msg(*calls: tuple[str, dict[str, Any]], text: str | None = None) -> Message:
    """Round with ``tool_use`` blocks ``(name, input)``; ids are ``toolu_<n>`` per message."""
    blocks: list[ContentBlock] = []
    if text:
        blocks.append(TextBlock(type="text", text=text))
    for n, (name, arguments) in enumerate(calls, start=1):
        blocks.append(ToolUseBlock(type="tool_use", id=f"toolu_{n}", name=name, input=arguments))
    return _message(blocks, "tool_use")


class FakeStream:
    def __init__(self, message: Message) -> None:
        self._message = message

    def __enter__(self) -> FakeStream:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        return None

    @property
    def text_stream(self) -> Iterator[str]:
        for block in self._message.content:
            if isinstance(block, TextBlock) and block.text:
                half = max(1, len(block.text) // 2)
                yield block.text[:half]
                if block.text[half:]:
                    yield block.text[half:]

    def get_final_message(self) -> Message:
        return self._message


def _has_tool_blocks(messages: list[dict[str, Any]]) -> bool:
    for message in messages:
        content = message.get("content")
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") in ("tool_use", "tool_result"):
                    return True
    return False


def _assert_tools_present_for_tool_blocks(kwargs: dict[str, Any]) -> None:
    """API invariant: messages with tool_use/tool_result blocks require ``tools`` (else HTTP 400).

    https://docs.claude.com/en/agents-and-tools/tool-use/implement-tool-use
    """
    if _has_tool_blocks(kwargs.get("messages", [])) and not kwargs.get("tools"):
        raise AssertionError("FakeAnthropic: tool_use/tool_result blocks without `tools`")


class _Messages:
    def __init__(self, owner: FakeAnthropic) -> None:
        self._owner = owner

    def stream(self, **kwargs: Any) -> FakeStream:
        owner = self._owner
        _assert_tools_present_for_tool_blocks(kwargs)
        # Snapshot: the service keeps appending to its messages list between rounds.
        owner.calls.append(copy.deepcopy(kwargs))
        if not owner.script:
            raise AssertionError("FakeAnthropic: script exhausted (unexpected extra API call)")
        entry = owner.script.pop(0)
        if isinstance(entry, Exception):
            raise entry
        if callable(entry):
            return FakeStream(entry(kwargs))
        return FakeStream(entry)


class FakeAnthropic:
    """Scripted stand-in for ``anthropic.Anthropic``; one script entry per API call."""

    def __init__(self, script: list[ScriptEntry] | None = None) -> None:
        self.script: list[ScriptEntry] = list(script or [])
        self.calls: list[dict[str, Any]] = []
        self.messages = _Messages(self)


def tool_results(call: dict[str, Any]) -> list[dict[str, Any]]:
    """``tool_result`` blocks of the last user message of a recorded call."""
    last = call["messages"][-1]
    assert last["role"] == "user"
    content = last["content"]
    assert isinstance(content, list)
    return [b for b in content if isinstance(b, dict) and b.get("type") == "tool_result"]


def result_text(block: dict[str, Any]) -> str:
    """Text of a ``tool_result`` block whether content is a string or a list of text blocks."""
    content = block["content"]
    if isinstance(content, str):
        return content
    return " ".join(str(part.get("text", "")) for part in content)


def message_text(message: dict[str, Any]) -> str:
    """Plain text of an API message (string content or text blocks)."""
    content = message["content"]
    if isinstance(content, str):
        return content
    parts: list[str] = []
    for block in content:
        if isinstance(block, dict):
            parts.append(str(block.get("text", "")))
        else:
            parts.append(str(getattr(block, "text", "")))
    return " ".join(parts)


def system_text(call: dict[str, Any]) -> str:
    system = call["system"]
    if isinstance(system, str):
        return system
    return "\n".join(str(block["text"]) for block in system)


def deltas(events: list[dict[str, Any]]) -> str:
    return "".join(e["delta"] for e in events if e["type"] == "text")


def as_client(fake: FakeAnthropic) -> anthropic.Anthropic:
    """The fake typed as the SDK client (duck typing: only ``messages.stream`` is used)."""
    return cast("anthropic.Anthropic", fake)
