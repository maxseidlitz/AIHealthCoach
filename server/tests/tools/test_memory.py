"""remember (brief §9; plan): upsert into coach_memory, key [a-z0-9_]{1,64}, value <= 2000."""

from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import CoachMemory
from app.tools.registry import ToolError
from tests.tools.conftest import ToolCaller


def memory(session: Session) -> dict[str, str]:
    return {m.key: m.value for m in session.scalars(select(CoachMemory))}


def test_creates_entry(session: Session, call: ToolCaller) -> None:
    call("remember", {"key": "goal", "value": "Halbmarathon im Herbst"})
    assert memory(session) == {"goal": "Halbmarathon im Herbst"}


def test_upsert_overwrites_same_key(session: Session, call: ToolCaller) -> None:
    call("remember", {"key": "goal", "value": "eins"})
    call("remember", {"key": "injury", "value": "Knie"})
    call("remember", {"key": "goal", "value": "zwei"})
    assert memory(session) == {"goal": "zwei", "injury": "Knie"}


@pytest.mark.parametrize("key", ["a", "goal_2027", "0", "_", "a" * 64])
def test_valid_keys(session: Session, call: ToolCaller, key: str) -> None:
    call("remember", {"key": key, "value": "x"})
    assert key in memory(session)


@pytest.mark.parametrize(
    "key", ["", "a" * 65, "Goal", "my-key", "a b", "ziel.eins", "größe", "key\n", "../x"]
)
def test_invalid_keys(session: Session, call: ToolCaller, key: str) -> None:
    with pytest.raises(ToolError):
        call("remember", {"key": key, "value": "x"})
    assert memory(session) == {}


def test_value_length_boundary(session: Session, call: ToolCaller) -> None:
    call("remember", {"key": "k", "value": "x" * 2000})
    assert len(memory(session)["k"]) == 2000
    with pytest.raises(ToolError):
        call("remember", {"key": "k", "value": "x" * 2001})
    assert len(memory(session)["k"]) == 2000  # unchanged


def test_value_is_required(session: Session, call: ToolCaller) -> None:
    with pytest.raises(ToolError):
        call("remember", {"key": "k"})


def test_remembered_goal_shows_in_overview(session: Session, call: ToolCaller) -> None:
    """Plan: get_overview's goal comes from coach_memory['goal']."""
    call("remember", {"key": "goal", "value": "10 km unter 50 Minuten"})
    assert call("get_overview")["goal"] == "10 km unter 50 Minuten"


def test_at_most_100_keys_but_updates_still_work(session: Session, call: ToolCaller) -> None:
    for i in range(100):
        call("remember", {"key": f"k{i}", "value": "v"})
    with pytest.raises(ToolError):
        call("remember", {"key": "one_too_many", "value": "v"})
    assert len(memory(session)) == 100
    assert "one_too_many" not in memory(session)
    call("remember", {"key": "k5", "value": "neu"})  # update of an existing key
    assert memory(session)["k5"] == "neu"
    assert len(memory(session)) == 100
