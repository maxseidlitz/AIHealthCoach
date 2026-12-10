"""LLM task runner for background jobs (brief §11, docs/loop/m6-plan.md).

Reuses ``build_system``, ``reserve_call`` and ``execute_tool`` of the chat service. Streaming
API as in ``app.coach.service`` (anthropic 2.17.0): ``client.messages.stream(**kwargs)`` with
``get_final_message()``. Tool use: https://docs.claude.com/en/docs/agents-and-tools/tool-use/implement-tool-use
Every Anthropic call counts against ``llm_daily_limit``. Nothing user- or health-related
(prompts, answers, tool arguments/results) is logged.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any

import anthropic
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.coach.client import final_round, request_options
from app.coach.prompts import build_system
from app.coach.service import MAX_TOKENS, execute_tool, reserve_call
from app.db.models import CoachMemory
from app.tools._common import tz
from app.tools.registry import REGISTRY, list_tools, to_anthropic_schema

logger = logging.getLogger(__name__)


DEADLINE_SECONDS = 180.0
# Write tools of autonomous jobs (prompt-injection hardening, ADR 0005): never ``remember``.
JOB_WRITE_TOOLS = frozenset({"save_plan", "request_health_check"})


class LimitReached(Exception):
    """The daily LLM call limit is reached."""


class AgentError(Exception):
    """The task failed (LLM failure or empty answer)."""


def _execute(
    session: Session,
    tool_use_id: str,
    name: str,
    args: dict[str, Any],
    now: datetime,
    *,
    allow_writes: bool,
    offered_names: set[str],
) -> dict[str, Any]:
    """Execute a tool call, refusing write tools that were not offered to the model."""
    tool = REGISTRY.get(name)
    if tool is not None and tool.writes and name not in offered_names:
        return {
            "type": "tool_result",
            "tool_use_id": tool_use_id,
            "content": f"Tool {name[:64]} ist in diesem Auftrag nicht erlaubt.",
            "is_error": True,
        }
    return execute_tool(session, tool_use_id, name, args, now, allow_writes=allow_writes)


def run_agent_task(
    session: Session,
    client: anthropic.Anthropic,
    *,
    task: str,
    user_prompt: str,
    model: str,
    allow_writes: bool,
    now: datetime,
    max_rounds: int = 4,
    write_tools: frozenset[str] | None = None,
    deadline_seconds: float = DEADLINE_SECONDS,
    monotonic: Callable[[], float] = time.monotonic,
) -> str:
    """Run one agent task and return the final text.

    Up to ``max_rounds`` tool rounds; afterwards one closing call with the same tools and
    ``tool_choice`` none (the API requires ``tools`` while messages hold tool blocks).
    ``write_tools`` restricts the write tools offered (and executed) when ``allow_writes`` is
    set; ``None`` means all. Between rounds the task aborts with ``AgentError`` once
    ``deadline_seconds`` have passed. Raises ``LimitReached`` / ``AgentError``.
    """
    started = monotonic()
    memory = {row.key: row.value for row in session.scalars(select(CoachMemory)).all()}
    system = build_system(memory, now.astimezone(tz()).date())
    system.append({"type": "text", "text": task})
    offered = [
        t
        for t in list_tools(include_writes=allow_writes)
        if not t.writes or write_tools is None or t.name in write_tools
    ]
    tools = [to_anthropic_schema(t) for t in offered]
    offered_names = {t.name for t in offered}
    if tools:
        tools[-1]["cache_control"] = {"type": "ephemeral"}
    messages: list[dict[str, Any]] = [{"role": "user", "content": user_prompt}]
    try:
        for round_no in range(max_rounds + 1):
            if round_no > 0 and monotonic() - started > deadline_seconds:
                raise AgentError("deadline exceeded")
            if not reserve_call(session, now):
                raise LimitReached
            kwargs: dict[str, Any] = {
                "model": model,
                "max_tokens": MAX_TOKENS,
                "system": system,
                "messages": messages,
                "tools": tools,
                **request_options(),
            }
            # https://docs.claude.com/en/agents-and-tools/tool-use/implement-tool-use#controlling-claudes-output
            if round_no >= max_rounds:
                final_round(kwargs)
            with client.messages.stream(**kwargs) as stream:
                final = stream.get_final_message()
            uses = [b for b in final.content if b.type == "tool_use"]
            if final.stop_reason != "tool_use" or not uses or round_no >= max_rounds:
                text = "\n\n".join(
                    b.text.strip() for b in final.content if b.type == "text" and b.text.strip()
                )
                if not text:
                    raise AgentError("empty answer")
                return text
            messages.append(
                {
                    "role": "assistant",
                    "content": [
                        {"type": "text", "text": b.text}
                        if b.type == "text"
                        else {"type": "tool_use", "id": b.id, "name": b.name, "input": b.input}
                        for b in final.content
                        if b.type in ("text", "tool_use")
                    ],
                }
            )
            results = [
                _execute(
                    session,
                    use.id,
                    use.name,
                    use.input if isinstance(use.input, dict) else {},
                    now,
                    allow_writes=allow_writes,
                    offered_names=offered_names,
                )
                for use in uses
            ]
            messages.append({"role": "user", "content": results})
    except anthropic.APIError as exc:
        session.rollback()
        logger.warning("agent: anthropic call failed (%s)", type(exc).__name__)
        raise AgentError("llm unavailable") from None
    raise AgentError("no answer")  # pragma: no cover - the loop always returns or raises
