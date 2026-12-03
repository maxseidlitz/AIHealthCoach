"""Shared tool registry for coach, agent and MCP (brief §9, docs/loop/m3-plan.md).

Every tool has a name, description, Pydantic input model (→ JSON schema), a handler
``handler(session, args, now) -> dict`` and a ``writes`` flag. Write tools flush but
never commit; the caller owns the transaction. Error texts never contain health values.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy.orm import Session


class ToolError(Exception):
    """User-facing tool failure. ``str(error)`` is safe to show (no health values)."""


class ToolInput(BaseModel):
    """Base of all tool input models: unknown arguments are rejected."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


Handler = Callable[[Session, Any, datetime], dict[str, Any]]


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    input_model: type[BaseModel]
    handler: Handler
    writes: bool = False

    def json_schema(self) -> dict[str, Any]:
        return self.input_model.model_json_schema(by_alias=True)


REGISTRY: dict[str, Tool] = {}

_TOOL_MODULES = (
    "overview",
    "days",
    "trend",
    "calendar",
    "patterns",
    "checkins",
    "plan",
    "health_check",
    "memory",
)


def register(tool: Tool) -> Tool:
    if tool.name in REGISTRY:
        raise ValueError(f"duplicate tool name: {tool.name}")
    REGISTRY[tool.name] = tool
    return tool


def list_tools(include_writes: bool = True) -> list[Tool]:
    """Registered tools in registration order; write tools only if ``include_writes``."""
    return [t for t in REGISTRY.values() if include_writes or not t.writes]


def to_anthropic_schema(tool: Tool) -> dict[str, Any]:
    """Tool definition in the Anthropic Messages API format.

    https://docs.claude.com/en/docs/agents-and-tools/tool-use/implement-tool-use
    """
    return {
        "name": tool.name,
        "description": tool.description,
        "input_schema": tool.json_schema(),
    }


def _validation_message(error: ValidationError) -> str:
    # Only location and message: pydantic's `input` is deliberately left out.
    parts = []
    for err in error.errors(include_input=False, include_url=False, include_context=False):
        loc = ".".join(str(p) for p in err["loc"]) or "arguments"
        parts.append(f"{loc}: {err['msg']}")
    return "Ungültige Argumente: " + "; ".join(parts)


def call_tool(
    session: Session,
    name: str,
    arguments: dict[str, Any] | None,
    now: datetime,
    allow_writes: bool = True,
) -> dict[str, Any]:
    """Validate ``arguments`` and run tool ``name``. Raises ``ToolError`` on any failure."""
    tool = REGISTRY.get(name)
    if tool is None:
        raise ToolError(f"Unbekanntes Tool: {name[:64]}")
    if tool.writes and not allow_writes:
        raise ToolError(f"Tool {tool.name} ist deaktiviert (mcp_write_tools=false).")
    try:
        args = tool.input_model.model_validate(arguments or {})
    except ValidationError as exc:
        raise ToolError(_validation_message(exc)) from None
    return tool.handler(session, args, now)


def _load_tools() -> None:
    for module in _TOOL_MODULES:
        importlib.import_module(f"app.tools.{module}")


_load_tools()
