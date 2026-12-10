"""Daily briefing for the PWA "Heute" screen (brief §12.1, docs/loop/m5-plan.md).

One Anthropic call with the read-only tools; if the model asks for tools, they run once and a
second call writes the text (tools are sent again, ``tool_choice`` is ``none``). Both calls
count against ``llm_daily_limit``.
Streaming API as in ``app.coach.service`` (anthropic 2.17.0). Prompt wording follows ``brief()``
in docs/prototype/index.html. Nothing user- or health-related is logged.
"""

from __future__ import annotations

import logging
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
from app.tools.registry import list_tools, to_anthropic_schema

logger = logging.getLogger(__name__)

BRIEF_TASK = (
    "Aufgabe: Erstelle das Tagesbriefing für heute. Lies get_overview und get_calendar "
    "(2 Tage). Format: 1 Satz Lage, dann 3 „- “-Punkte mit konkreten Uhrzeiten für Training, "
    "Erholung, Schlaf. Höchstens 90 Wörter. Keine Überschrift."
)


class BriefLimitError(Exception):
    """The daily LLM call limit is reached."""


class BriefError(Exception):
    """The briefing could not be produced (LLM failure or empty answer)."""


def generate_brief(session: Session, client: anthropic.Anthropic, now: datetime, model: str) -> str:
    """Return the briefing text. Raises ``BriefLimitError`` / ``BriefError``."""
    memory = {row.key: row.value for row in session.scalars(select(CoachMemory)).all()}
    system = build_system(memory, now.astimezone(tz()).date())
    system.append({"type": "text", "text": BRIEF_TASK})
    tools = [to_anthropic_schema(t) for t in list_tools(include_writes=False)]
    messages: list[dict[str, Any]] = [
        {"role": "user", "content": "Erstelle das Tagesbriefing für heute."}
    ]
    try:
        for round_no in range(2):
            if not reserve_call(session, now):
                raise BriefLimitError
            kwargs: dict[str, Any] = {
                "model": model,
                "max_tokens": MAX_TOKENS,
                "system": system,
                "messages": messages,
                **request_options(),
            }
            # The API requires ``tools`` whenever messages contain tool_use/tool_result blocks;
            # the second round sends the same tools (stable prompt-cache prefix) but forbids
            # calling them. https://docs.claude.com/en/agents-and-tools/tool-use/implement-tool-use#controlling-claudes-output
            kwargs["tools"] = tools
            if round_no == 1:
                final_round(kwargs)
            with client.messages.stream(**kwargs) as stream:
                final = stream.get_final_message()
            uses = [b for b in final.content if b.type == "tool_use"]
            if final.stop_reason != "tool_use" or not uses or round_no == 1:
                text = "".join(b.text for b in final.content if b.type == "text").strip()
                if not text:
                    raise BriefError("empty briefing")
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
                    allow_writes=False,
                )
                for use in uses
            ]
            messages.append({"role": "user", "content": results})
    except anthropic.APIError as exc:
        session.rollback()
        logger.warning("brief: anthropic call failed (%s)", type(exc).__name__)
        raise BriefError("llm unavailable") from None
    raise BriefError("no briefing")  # pragma: no cover - the loop always returns or raises
