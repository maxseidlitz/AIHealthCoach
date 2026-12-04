"""F8 (plan M6 "Agent-Task-Runner"): ``run_agent_task`` and ``build_client_or_none``.

``run_agent_task(session, client, *, task, user_prompt, model, allow_writes, now, max_rounds=4) ->
str`` reuses the coach building blocks; every Anthropic call counts against ``llm_daily_limit``
(shared with the chat); after ``max_rounds`` tool rounds one final call is made with ``tools``
*and* ``tool_choice: none`` (API invariant: tool_use/tool_result blocks require ``tools``, see
``tests.coach.helpers``); ``LimitReached``/``AgentError`` signal limit and failure.
"""

from __future__ import annotations

import logging
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.runner import AgentError, LimitReached, run_agent_task
from app.coach.client import build_client_or_none
from app.coach.service import calls_today
from app.config import get_settings
from app.db.models import PlanItem, Setting
from app.tools.registry import list_tools
from tests.agent.helpers import (
    COACH_MODEL,
    FakeAnthropic,
    connection_error,
    fresh,
    local,
    text_msg,
    tool_msg,
)
from tests.coach.helpers import as_client, message_text, result_text, system_text, tool_results

NOW = local(2026, 12, 3, 7, 15)
TASK = "Aufgabe: SYNTHETISCHE-AUFGABE-4711."
PROMPT = "SYNTHETISCHER-NUTZERPROMPT-0815"


def _run(
    session: Session,
    fake: FakeAnthropic,
    *,
    allow_writes: bool = False,
    max_rounds: int | None = None,
) -> str:
    kwargs: dict[str, Any] = {}
    if max_rounds is not None:
        kwargs["max_rounds"] = max_rounds
    return run_agent_task(
        session,
        as_client(fake),
        task=TASK,
        user_prompt=PROMPT,
        model=COACH_MODEL,
        allow_writes=allow_writes,
        now=NOW,
        **kwargs,
    )


def test_single_round_returns_text_and_sends_task_prompt_model_and_tools(session: Session) -> None:
    fake = FakeAnthropic([text_msg("Antwort.")])
    assert _run(session, fake) == "Antwort."
    (call,) = fake.calls
    assert call["model"] == COACH_MODEL
    assert "SYNTHETISCHE-AUFGABE-4711" in system_text(call)
    assert "Heute ist 2026-12-03" in system_text(call)
    assert PROMPT in message_text(call["messages"][0])
    assert call["messages"][0]["role"] == "user"
    assert call["tools"], "tools are always sent"
    assert "tool_choice" not in call or call["tool_choice"] != {"type": "none"}
    assert call["max_tokens"] > 0


def test_read_only_tool_set_without_writes(session: Session) -> None:
    fake = FakeAnthropic([text_msg("ok")])
    _run(session, fake, allow_writes=False)
    sent = {t["name"] for t in fake.calls[0]["tools"]}
    assert sent == {t.name for t in list_tools(include_writes=False)}
    assert "save_plan" not in sent


def test_write_tool_set_with_writes(session: Session) -> None:
    fake = FakeAnthropic([text_msg("ok")])
    _run(session, fake, allow_writes=True)
    sent = {t["name"] for t in fake.calls[0]["tools"]}
    assert sent == {t.name for t in list_tools(include_writes=True)}
    assert {"save_plan", "request_health_check"} <= sent


def test_write_tool_call_is_refused_when_writes_are_not_allowed(session: Session) -> None:
    args = {
        "items": [
            {"date": "2026-12-03", "time": "17:30", "title": "X", "minutes": 30, "type": "Training"}
        ],
        "replace_from": "2026-12-03",
    }
    fake = FakeAnthropic([tool_msg(("save_plan", args)), text_msg("fertig")])
    assert _run(session, fake, allow_writes=False) == "fertig"
    (block,) = tool_results(fake.calls[1])
    assert block.get("is_error") is True
    assert list(fresh(session).scalars(select(PlanItem))) == []


def test_tool_loop_feeds_results_back_and_keeps_tools(session: Session) -> None:
    fake = FakeAnthropic([tool_msg(("get_overview", {})), text_msg("Lage ist ruhig.")])
    assert _run(session, fake) == "Lage ist ruhig."
    assert len(fake.calls) == 2
    (block,) = tool_results(fake.calls[1])
    assert block["tool_use_id"] == "toolu_1"
    assert result_text(block)
    assert fake.calls[1]["tools"]  # FakeAnthropic would raise otherwise (tool blocks need tools)


def test_after_max_rounds_a_final_call_forbids_tools_but_still_sends_them(session: Session) -> None:
    def model(kwargs: dict[str, Any]) -> Any:
        if kwargs.get("tool_choice") == {"type": "none"}:
            return text_msg("Abschluss.")
        return tool_msg(("get_overview", {}))

    fake = FakeAnthropic([model] * 10)
    assert _run(session, fake, max_rounds=2) == "Abschluss."
    assert 2 <= len(fake.calls) <= 3
    last = fake.calls[-1]
    assert last["tool_choice"] == {"type": "none"}
    assert last["tools"]
    assert all(c.get("tool_choice") != {"type": "none"} for c in fake.calls[:-1])
    assert calls_today(fresh(session), NOW) == len(fake.calls)  # every call is counted


def test_default_max_rounds_is_four(session: Session) -> None:
    def model(kwargs: dict[str, Any]) -> Any:
        if kwargs.get("tool_choice") == {"type": "none"}:
            return text_msg("Abschluss.")
        return tool_msg(("get_overview", {}))

    fake = FakeAnthropic([model] * 20)
    assert _run(session, fake) == "Abschluss."
    assert 4 <= len(fake.calls) <= 5


def test_every_call_is_counted(session: Session) -> None:
    fake = FakeAnthropic([tool_msg(("get_overview", {})), text_msg("ok")])
    _run(session, fake)
    assert calls_today(fresh(session), NOW) == 2


def test_limit_reached_before_the_first_call(session: Session) -> None:
    session.add(Setting(key="llm_daily_limit", value=2))
    session.add(Setting(key="llm_usage", value={"date": "2026-12-03", "count": 2}))
    session.commit()
    fake = FakeAnthropic([text_msg("nie")])
    with pytest.raises(LimitReached):
        _run(session, fake)
    assert fake.calls == []
    assert calls_today(fresh(session), NOW) == 2


def test_limit_reached_in_the_middle(session: Session) -> None:
    session.add(Setting(key="llm_daily_limit", value=1))
    session.commit()
    fake = FakeAnthropic([tool_msg(("get_overview", {})), text_msg("nie")])
    with pytest.raises(LimitReached):
        _run(session, fake)
    assert len(fake.calls) == 1
    assert calls_today(fresh(session), NOW) == 1


def test_limit_boundary_exactly_at_the_limit_allows_the_last_call(session: Session) -> None:
    session.add(Setting(key="llm_daily_limit", value=3))
    session.add(Setting(key="llm_usage", value={"date": "2026-12-03", "count": 2}))
    session.commit()
    fake = FakeAnthropic([text_msg("letzte")])
    assert _run(session, fake) == "letzte"
    assert calls_today(fresh(session), NOW) == 3


def test_api_error_becomes_agent_error(session: Session) -> None:
    fake = FakeAnthropic([connection_error()])
    with pytest.raises(AgentError):
        _run(session, fake)


def test_empty_answer_is_an_error(session: Session) -> None:
    fake = FakeAnthropic([text_msg("   ")])
    with pytest.raises(AgentError):
        _run(session, fake)


def test_nothing_of_the_conversation_is_logged(
    session: Session, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    fake = FakeAnthropic([tool_msg(("get_overview", {})), text_msg("GEHEIME-ANTWORT-1234")])
    _run(session, fake)
    for secret in ("SYNTHETISCHE-AUFGABE", PROMPT, "GEHEIME-ANTWORT"):
        assert secret not in caplog.text


# --- build_client_or_none -------------------------------------------------------------------------


def test_build_client_or_none_without_key_is_none() -> None:
    assert build_client_or_none() is None


def test_build_client_or_none_with_blank_key_is_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    get_settings.cache_clear()
    assert build_client_or_none() is None


def test_build_client_or_none_with_key_returns_a_client(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-anthropic-key-not-a-secret")
    get_settings.cache_clear()
    client = build_client_or_none()
    assert client is not None
    assert hasattr(client, "messages")
