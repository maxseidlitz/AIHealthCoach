"""Chat service: context building, Anthropic tool loop, daily limit (brief §10, m4-plan).

Streaming: ``client.messages.stream(**kwargs)`` as context manager with ``.text_stream`` and
``.get_final_message()`` (anthropic 2.17.0, lib/streaming/_messages.py).
https://docs.claude.com/en/api/messages-streaming
Tool use: https://docs.claude.com/en/docs/agents-and-tools/tool-use/implement-tool-use
Prompt caching: https://docs.claude.com/en/docs/build-with-claude/prompt-caching

Nothing user- or health-related (prompts, replies, tool arguments/results) is ever logged.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterator
from datetime import datetime
from typing import Any

import anthropic
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.coach.client import final_round, request_options
from app.coach.prompts import build_system
from app.db.models import ChatMessage, CoachMemory
from app.tools._common import tz
from app.tools.registry import ToolError, call_tool, list_tools, to_anthropic_schema
from app.tools.settings import get_setting, set_setting

logger = logging.getLogger(__name__)

HISTORY_LIMIT = 20
MAX_TOOL_ROUNDS = 8
MAX_TOKENS = 1024
LLM_USAGE_KEY = "llm_usage"
DEFAULT_DAILY_LIMIT = 60
LIMIT_MESSAGE = "Für heute ist das Limit an Coach-Anfragen erreicht. Morgen geht es weiter."
ROUND_SEPARATOR = "\n\n"
TOOL_FAILURE_MESSAGE = "Das Tool ist unerwartet fehlgeschlagen."

SessionFactory = Callable[[], Session]


def _tool_definitions() -> list[dict[str, Any]]:
    tools = [to_anthropic_schema(t) for t in list_tools(include_writes=True)]
    if tools:
        tools[-1]["cache_control"] = {"type": "ephemeral"}
    return tools


def _history(session: Session) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(ChatMessage).order_by(ChatMessage.id.desc()).limit(HISTORY_LIMIT)
    ).all()
    messages = [
        {"role": row.role, "content": row.content}
        for row in reversed(rows)
        if row.role in ("user", "assistant") and row.content
    ]
    # The API expects the conversation to start with a user turn.
    while messages and messages[0]["role"] != "user":
        messages.pop(0)
    return messages


def daily_limit(session: Session) -> int:
    """Configured maximum of Anthropic calls per local day (fallback: the default)."""
    limit = get_setting(session, "llm_daily_limit")
    if isinstance(limit, bool) or not isinstance(limit, int):
        return DEFAULT_DAILY_LIMIT
    return limit


def calls_today(session: Session, now: datetime) -> int:
    """Anthropic calls counted so far for the local day of ``now``."""
    today = now.astimezone(tz()).date().isoformat()
    usage = get_setting(session, LLM_USAGE_KEY, None)
    if isinstance(usage, dict) and usage.get("date") == today:
        raw = usage.get("count")
        return raw if isinstance(raw, int) and not isinstance(raw, bool) else 0
    return 0


def reserve_call(session: Session, now: datetime) -> bool:
    """Count one Anthropic call for today (local date); False if the daily limit is reached.

    The read-modify-write counter is race-free only with a single worker process (the chat
    lock in routes.py is process-local, too).
    """
    today = now.astimezone(tz()).date().isoformat()
    limit = daily_limit(session)
    count = calls_today(session, now)
    if count >= limit:
        return False
    set_setting(session, LLM_USAGE_KEY, {"date": today, "count": count + 1})
    session.commit()
    return True


def _store(
    session: Session,
    role: str,
    content: str,
    now: datetime,
    tool_calls: list[dict[str, Any]] | None = None,
) -> None:
    session.add(
        ChatMessage(role=role, content=content, tool_calls_json=tool_calls or None, created_at=now)
    )
    session.commit()


def _assistant_blocks(message: anthropic.types.Message) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    for block in message.content:
        if block.type == "text":
            blocks.append({"type": "text", "text": block.text})
        elif block.type == "tool_use":
            blocks.append(
                {"type": "tool_use", "id": block.id, "name": block.name, "input": block.input}
            )
    return blocks


def run_chat(
    session_factory: SessionFactory,
    client: anthropic.Anthropic,
    message: str,
    now: datetime,
    model: str,
) -> Iterator[dict[str, Any]]:
    """Run one chat turn and yield SSE event dicts (``text``, ``tool``, ``done``, ``error``)."""
    session = session_factory()
    try:
        yield from _run(session, client, message, now, model)
    except anthropic.APIError as exc:
        session.rollback()
        logger.warning("coach: anthropic call failed (%s)", type(exc).__name__)
        yield {"type": "error", "code": "llm_unavailable"}
    except Exception as exc:
        session.rollback()
        logger.error("coach: internal error (%s)", type(exc).__name__)
        yield {"type": "error", "code": "internal"}
    finally:
        session.close()


def _run(
    session: Session, client: anthropic.Anthropic, message: str, now: datetime, model: str
) -> Iterator[dict[str, Any]]:
    _store(session, "user", message, now)
    memory = {row.key: row.value for row in session.scalars(select(CoachMemory)).all()}
    local_today = now.astimezone(tz()).date()
    system = build_system(memory, local_today)
    tools = _tool_definitions()
    messages = _history(session)
    executed: list[dict[str, Any]] = []
    has_text = False

    for round_no in range(MAX_TOOL_ROUNDS + 1):
        if not reserve_call(session, now):
            _store(session, "assistant", LIMIT_MESSAGE, now, executed)
            yield {"type": "text", "delta": LIMIT_MESSAGE}
            yield {"type": "done"}
            return
        kwargs: dict[str, Any] = {
            "model": model,
            "max_tokens": MAX_TOKENS,
            "system": system,
            "messages": messages,
            **request_options(),
        }
        # The API requires ``tools`` whenever messages contain tool_use/tool_result blocks. After
        # the last tool round the same tools stay (stable cache prefix) but ``tool_choice`` none
        # forces a plain answer.
        # https://docs.claude.com/en/agents-and-tools/tool-use/implement-tool-use#controlling-claudes-output
        kwargs["tools"] = tools
        if round_no >= MAX_TOOL_ROUNDS:
            final_round(kwargs)
        text_parts: list[str] = []
        with client.messages.stream(**kwargs) as stream:
            for delta in stream.text_stream:
                if has_text and not text_parts:
                    yield {"type": "text", "delta": ROUND_SEPARATOR}  # break between rounds
                text_parts.append(delta)
                yield {"type": "text", "delta": delta}
            final = stream.get_final_message()

        tool_uses = [b for b in final.content if b.type == "tool_use"]
        if final.stop_reason != "tool_use" or not tool_uses or round_no >= MAX_TOOL_ROUNDS:
            final_text = "".join(text_parts)
            if final_text.strip():
                _store(session, "assistant", final_text, now, executed)
            yield {"type": "done"}
            return

        has_text = has_text or bool("".join(text_parts).strip())
        messages.append({"role": "assistant", "content": _assistant_blocks(final)})
        results: list[dict[str, Any]] = []
        for use in tool_uses:
            yield {"type": "tool", "name": use.name}
            args = use.input if isinstance(use.input, dict) else {}
            executed.append({"name": use.name, "arguments": args})
            results.append(execute_tool(session, use.id, use.name, args, now))
        messages.append({"role": "user", "content": results})


def execute_tool(
    session: Session,
    tool_use_id: str,
    name: str,
    args: dict[str, Any],
    now: datetime,
    allow_writes: bool = True,
) -> dict[str, Any]:
    try:
        output = call_tool(session, name, args, now, allow_writes=allow_writes)
        session.commit()
        return {
            "type": "tool_result",
            "tool_use_id": tool_use_id,
            "content": json.dumps(output, ensure_ascii=False, default=str),
        }
    except ToolError as exc:
        session.rollback()
        return {
            "type": "tool_result",
            "tool_use_id": tool_use_id,
            "content": str(exc),
            "is_error": True,
        }
    except Exception as exc:
        session.rollback()
        # Toolname and exception type only: arguments and results may hold health data.
        logger.error("coach: tool %s failed (%s)", name[:64], type(exc).__name__)
        return {
            "type": "tool_result",
            "tool_use_id": tool_use_id,
            "content": TOOL_FAILURE_MESSAGE,
            "is_error": True,
        }
