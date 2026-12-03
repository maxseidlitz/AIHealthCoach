"""D1: one registry for all 10 tools of brief §9 (docs/loop/m3-plan.md "Festlegungen").

Also D2 (schema validation, unknown arguments rejected) and the "no duplicated
analytics logic" rule (plan: logic is only *called*, never copied from app.analytics).
"""

from __future__ import annotations

import dataclasses
import re
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app.tools.registry import REGISTRY, Tool, ToolError, call_tool, list_tools, to_anthropic_schema
from tests.tools.conftest import NOW, ToolCaller

ALL_TOOLS = {
    "get_overview",
    "get_days",
    "get_trend",
    "get_calendar",
    "get_patterns",
    "get_checkins",
    "get_plan",
    "save_plan",
    "request_health_check",
    "remember",
}
WRITE_TOOLS = {"save_plan", "request_health_check", "remember"}

# Smallest valid arguments per tool (used to prove that *extra* arguments are the only error).
MINIMAL_ARGS: dict[str, dict[str, Any]] = {
    "get_overview": {},
    "get_days": {"days": 3},
    "get_trend": {"metric": "hrv", "days": 7},
    "get_calendar": {"days": 3},
    "get_patterns": {},
    "get_checkins": {"days": 3},
    "get_plan": {"from": "2026-12-03", "to": "2026-12-05"},
    "save_plan": {"items": [], "replace_from": "2027-06-01"},
    "request_health_check": {
        "kind": "checkin",
        "due_at": "2026-12-04T08:00:00+01:00",
        "reason": "Test",
    },
    "remember": {"key": "k", "value": "v"},
}


def test_registry_has_exactly_the_ten_tools() -> None:
    assert set(REGISTRY) == ALL_TOOLS
    assert len(REGISTRY) == 10


def test_registry_keys_match_tool_names() -> None:
    for key, tool in REGISTRY.items():
        assert tool.name == key


@pytest.mark.parametrize("name", sorted(ALL_TOOLS))
def test_writes_flag(name: str) -> None:
    assert REGISTRY[name].writes is (name in WRITE_TOOLS)


def test_list_tools_filters_writes() -> None:
    assert {t.name for t in list_tools(include_writes=True)} == ALL_TOOLS
    assert {t.name for t in list_tools(include_writes=False)} == ALL_TOOLS - WRITE_TOOLS
    assert len(list_tools(include_writes=False)) == 7


def test_tool_is_frozen() -> None:
    tool = REGISTRY["get_overview"]
    with pytest.raises(dataclasses.FrozenInstanceError):
        tool.name = "x"  # type: ignore[misc]


@pytest.mark.parametrize("name", sorted(ALL_TOOLS))
def test_tool_has_description_schema_and_handler(name: str) -> None:
    tool: Tool = REGISTRY[name]
    assert tool.description.strip()
    assert callable(tool.handler)
    schema = tool.input_model.model_json_schema()
    assert schema["type"] == "object"
    assert isinstance(schema.get("properties", {}), dict)


@pytest.mark.parametrize("name", sorted(ALL_TOOLS))
def test_anthropic_schema_format(name: str) -> None:
    """Anthropic tool format: name, description, input_schema (JSON schema object)."""
    spec = to_anthropic_schema(REGISTRY[name])
    assert spec["name"] == name
    assert spec["description"].strip()
    assert spec["input_schema"]["type"] == "object"


@pytest.mark.parametrize("name", sorted(ALL_TOOLS))
def test_extra_arguments_are_rejected(session: Session, name: str) -> None:
    args = {**MINIMAL_ARGS[name], "bogus_argument": 1}
    with pytest.raises(ToolError):
        call_tool(session, name, args, NOW, True)


@pytest.mark.parametrize("name", sorted(ALL_TOOLS - {"get_overview", "get_patterns"}))
def test_wrong_argument_type_is_a_tool_error(session: Session, name: str) -> None:
    bad: dict[str, Any]
    if name == "get_days" or name == "get_checkins" or name == "get_calendar":
        bad = {"days": "many"}
    elif name == "get_trend":
        bad = {"metric": "hrv", "days": "many"}
    elif name == "get_plan":
        bad = {"from": "not-a-date"}
    elif name == "save_plan":
        bad = {"items": "nope", "replace_from": "2026-12-03"}
    elif name == "request_health_check":
        bad = {"kind": 5, "due_at": "x", "reason": "r"}
    else:
        bad = {"key": 5, "value": "v"}
    with pytest.raises(ToolError):
        call_tool(session, name, bad, NOW, True)


def test_missing_required_arguments_are_a_tool_error(session: Session) -> None:
    for name in ("get_trend", "save_plan", "request_health_check", "remember"):
        with pytest.raises(ToolError):
            call_tool(session, name, {}, NOW, True)


def test_unknown_tool_is_a_tool_error(session: Session) -> None:
    with pytest.raises(ToolError):
        call_tool(session, "delete_everything", {}, NOW, True)


@pytest.mark.parametrize("name", sorted(WRITE_TOOLS))
def test_write_tool_refused_without_allow_writes(session: Session, name: str) -> None:
    """D5 on registry level: allow_writes=False makes write tools uncallable."""
    with pytest.raises(ToolError):
        call_tool(session, name, MINIMAL_ARGS[name], NOW, False)


def test_write_tool_refused_does_not_touch_db(session: Session) -> None:
    from sqlalchemy import func, select

    from app.db.models import CoachMemory

    with pytest.raises(ToolError):
        call_tool(session, "remember", {"key": "goal", "value": "x"}, NOW, False)
    assert session.scalar(select(func.count()).select_from(CoachMemory)) == 0


@pytest.mark.parametrize("name", sorted(ALL_TOOLS - WRITE_TOOLS))
def test_read_tools_work_without_allow_writes(seeded: Session, call: ToolCaller, name: str) -> None:
    result = call(name, MINIMAL_ARGS[name], allow_writes=False)
    assert isinstance(result, dict)


def test_tool_error_message_is_str_and_has_no_health_values(seeded: Session) -> None:
    """Seed today: HRV 41 ms. Errors for bad input must not leak values from the DB."""
    with pytest.raises(ToolError) as exc:
        call_tool(seeded, "get_trend", {"metric": "weight", "days": 7}, NOW, True)
    assert isinstance(str(exc.value), str)
    assert not re.search(r"(?<![\d.])41(?![\d.])", str(exc.value))


def test_analytics_logic_not_duplicated_in_tools() -> None:
    """Plan: tools call app.analytics.*; the readiness formula constants (brief §8) must
    not reappear in app/tools."""
    tools_dir = Path(__file__).resolve().parents[2] / "app" / "tools"
    sources = {p.name: p.read_text(encoding="utf-8") for p in tools_dir.glob("*.py")}
    assert "overview.py" in sources
    assert "app.analytics" in sources["overview.py"]
    forbidden = re.compile(r"\b7\.4\b|\b62\.0\b|\*\s*1\.6\b|\b2\.5\s*\)|\b7\.5\b")
    for name, src in sources.items():
        # Strip comments/docstring-free check: only look at code-ish lines.
        code = "\n".join(
            line for line in src.splitlines() if not line.lstrip().startswith(("#", '"', "'"))
        )
        assert not forbidden.search(code), f"formula constant duplicated in tools/{name}"
