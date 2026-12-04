"""The fake client enforces the API rule: tool_use/tool_result blocks require ``tools``."""

from __future__ import annotations

import pytest

from tests.coach.helpers import FakeAnthropic, text_msg

BLOCKS = [
    {"role": "user", "content": "hi"},
    {
        "role": "assistant",
        "content": [{"type": "tool_use", "id": "toolu_1", "name": "get_overview", "input": {}}],
    },
    {
        "role": "user",
        "content": [{"type": "tool_result", "tool_use_id": "toolu_1", "content": "{}"}],
    },
]


def test_tool_blocks_without_tools_are_rejected() -> None:
    fake = FakeAnthropic([text_msg("x")])
    with pytest.raises(AssertionError, match="without `tools`"):
        fake.messages.stream(model="m", max_tokens=1, system=[], messages=BLOCKS)


def test_tool_blocks_with_tools_are_accepted() -> None:
    fake = FakeAnthropic([text_msg("x")])
    tools = [{"name": "get_overview", "description": "d", "input_schema": {"type": "object"}}]
    fake.messages.stream(model="m", max_tokens=1, system=[], messages=BLOCKS, tools=tools)


def test_plain_messages_need_no_tools() -> None:
    fake = FakeAnthropic([text_msg("x")])
    fake.messages.stream(model="m", max_tokens=1, system=[], messages=BLOCKS[:1])
