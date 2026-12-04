"""LLM task runner for background jobs (brief §11, docs/loop/m6-plan.md).

Reuses ``build_system``, ``reserve_call`` and ``execute_tool`` of the chat service. Streaming
API as in ``app.coach.service`` (anthropic 2.17.0): ``client.messages.stream(**kwargs)`` with
``get_final_message()``. Tool use: https://docs.claude.com/en/docs/agents-and-tools/tool-use/implement-tool-use
Every Anthropic call counts against ``llm_daily_limit``. Nothing user- or health-related
(prompts, answers, tool arguments/results) is logged.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

import anthropic
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.coach.prompts import build_system
from app.coach.service import MAX_TOKENS, execute_tool, reserve_call
from app.db.models import CoachMemory
from app.tools._common import tz
from app.tools.registry import list_tools, to_anthropic_schema

logger = logging.getLogger(__name__)


class LimitReached(Exception):
    """The daily LLM call limit is reached."""


class AgentError(Exception):
    """The task failed (LLM failure or empty answer)."""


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
) -> str:
    """Run one agent task and return the final text.

    Up to ``max_rounds`` tool rounds; afterwards one closing call with the same tools and
    ``tool_choice`` none (the API requires ``tools`` while messages hold tool blocks).
    Raises ``LimitReached`` / ``AgentError``.
    """
    memory = {row.key: row.value for row in session.scalars(select(CoachMemory)).all()}
    system = build_system(memory, now.astimezone(tz()).date())
    system.append({"type": "text", "text": task})
    tools = [to_anthropic_schema(t) for t in list_tools(include_writes=allow_writes)]
    if tools:
        tools[-1]["cache_control"] = {"type": "ephemeral"}
    messages: list[dict[str, Any]] = [{"role": "user", "content": user_prompt}]
    try:
        for round_no in range(max_rounds + 1):
            if not reserve_call(session, now):
                raise LimitReached
            kwargs: dict[str, Any] = {
                "model": model,
                "max_tokens": MAX_TOKENS,
                "system": system,
                "messages": messages,
                "tools": tools,
            }
            # https://docs.claude.com/en/agents-and-tools/tool-use/implement-tool-use#controlling-claudes-output
            if round_no >= max_rounds:
                kwargs["tool_choice"] = {"type": "none"}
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
                execute_tool(
                    session,
                    use.id,
                    use.name,
                    use.input if isinstance(use.input, dict) else {},
                    now,
                    allow_writes=allow_writes,
                )
                for use in uses
            ]
            messages.append({"role": "user", "content": results})
    except anthropic.APIError as exc:
        session.rollback()
        logger.warning("agent: anthropic call failed (%s)", type(exc).__name__)
        raise AgentError("llm unavailable") from None
    raise AgentError("no answer")  # pragma: no cover - the loop always returns or raises
