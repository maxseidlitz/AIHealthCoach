"""D6 (brief §10 "Kostenbremse"): daily limit on LLM calls, friendly message afterwards.

Plan M4 "Modell/Limits": counter in the ``settings`` table under ``llm_usage`` =
``{"date": "YYYY-MM-DD" (local day), "count": int}``; limit from ``llm_daily_limit`` (default
60 in ``app.tools.settings.DEFAULTS``); checked before EVERY Anthropic call (tool rounds count),
incremented before the call; at the limit: ``text`` event with the fixed message + ``done``, no
API call, the assistant message is stored.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import anthropic
import httpx2
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.coach.service import run_chat
from app.db.models import ChatMessage, Setting
from app.tools.settings import DEFAULTS, get_setting, set_setting
from tests.coach.conftest import AUTH
from tests.coach.helpers import (
    LIMIT_MESSAGE,
    MODEL,
    NOW,
    FakeAnthropic,
    as_client,
    deltas,
    text_msg,
    tool_msg,
)

TODAY_ISO = "2026-12-03"


def _chat(
    factory: sessionmaker[Session],
    fake: FakeAnthropic,
    message: str = "Hallo",
    now: datetime = NOW,
) -> list[dict[str, Any]]:
    return list(run_chat(factory, as_client(fake), message, now, MODEL))


def _usage(factory: sessionmaker[Session]) -> Any:
    with factory() as s:
        row = s.get(Setting, "llm_usage")
        return None if row is None else row.value


def _configure(session: Session, limit: int | None, usage: dict[str, Any] | None) -> None:
    if limit is not None:
        set_setting(session, "llm_daily_limit", limit)
    if usage is not None:
        set_setting(session, "llm_usage", usage)
    session.commit()


def test_default_limit_is_60() -> None:
    assert DEFAULTS["llm_daily_limit"] == 60


def test_default_limit_applies_without_setting(
    session: Session, session_factory: sessionmaker[Session], fake: FakeAnthropic
) -> None:
    assert get_setting(session, "llm_daily_limit") == 60
    _configure(session, None, {"date": TODAY_ISO, "count": 59})
    fake.script = [text_msg("letzte erlaubte")]
    events = _chat(session_factory, fake)
    assert deltas(events) == "letzte erlaubte"
    assert _usage(session_factory) == {"date": TODAY_ISO, "count": 60}

    events = _chat(session_factory, fake, "noch eine")
    assert deltas(events) == LIMIT_MESSAGE
    assert len(fake.calls) == 1


def test_first_call_creates_the_counter(
    session_factory: sessionmaker[Session], fake: FakeAnthropic
) -> None:
    fake.script = [text_msg("ok")]
    _chat(session_factory, fake)
    assert _usage(session_factory) == {"date": TODAY_ISO, "count": 1}


def test_every_anthropic_call_counts_including_tool_rounds(
    seeded: Session, session_factory: sessionmaker[Session], fake: FakeAnthropic
) -> None:
    fake.script = [
        tool_msg(("get_overview", {})),
        tool_msg(("get_days", {"days": 2})),
        text_msg("fertig"),
    ]
    _chat(session_factory, fake)
    assert _usage(session_factory) == {"date": TODAY_ISO, "count": 3}


def test_at_the_limit_no_api_call_and_friendly_message(
    session: Session, session_factory: sessionmaker[Session], fake: FakeAnthropic
) -> None:
    _configure(session, 3, {"date": TODAY_ISO, "count": 3})
    events = _chat(session_factory, fake, "Frage am Limit")  # empty script: any call fails
    assert events == [{"type": "text", "delta": LIMIT_MESSAGE}, {"type": "done"}]
    assert fake.calls == []
    assert _usage(session_factory) == {"date": TODAY_ISO, "count": 3}  # blocked call not counted
    with session_factory() as other:
        rows = other.scalars(select(ChatMessage).order_by(ChatMessage.id)).all()
    assert [(r.role, r.content) for r in rows] == [
        ("user", "Frage am Limit"),
        ("assistant", LIMIT_MESSAGE),
    ]


def test_one_below_the_limit_is_still_allowed(
    session: Session, session_factory: sessionmaker[Session], fake: FakeAnthropic
) -> None:
    _configure(session, 3, {"date": TODAY_ISO, "count": 2})
    fake.script = [text_msg("noch erlaubt")]
    events = _chat(session_factory, fake)
    assert deltas(events) == "noch erlaubt"
    assert _usage(session_factory) == {"date": TODAY_ISO, "count": 3}


def test_limit_zero_blocks_everything(
    session: Session, session_factory: sessionmaker[Session], fake: FakeAnthropic
) -> None:
    _configure(session, 0, None)
    events = _chat(session_factory, fake)
    assert deltas(events) == LIMIT_MESSAGE and events[-1] == {"type": "done"}
    assert fake.calls == []


def test_limit_is_checked_before_each_tool_round(
    seeded: Session, session_factory: sessionmaker[Session], fake: FakeAnthropic
) -> None:
    _configure(seeded, 2, None)
    fake.script = [tool_msg(("get_overview", {})), tool_msg(("get_days", {"days": 1}))]
    events = _chat(session_factory, fake)

    assert len(fake.calls) == 2  # third call is blocked
    assert [e["name"] for e in events if e["type"] == "tool"] == ["get_overview", "get_days"]
    assert LIMIT_MESSAGE in deltas(events)
    assert events[-1] == {"type": "done"}
    assert _usage(session_factory) == {"date": TODAY_ISO, "count": 2}
    with session_factory() as other:
        last = other.scalars(select(ChatMessage).order_by(ChatMessage.id.desc())).first()
    assert last is not None and last.role == "assistant" and LIMIT_MESSAGE in last.content


def test_counter_is_incremented_before_the_call(
    session_factory: sessionmaker[Session], fake: FakeAnthropic
) -> None:
    error = anthropic.APIConnectionError(request=httpx2.Request("POST", "https://api.invalid/"))
    fake.script = [error]
    events = _chat(session_factory, fake)
    assert events[-1] == {"type": "error", "code": "llm_unavailable"}
    assert _usage(session_factory) == {"date": TODAY_ISO, "count": 1}


def test_new_local_day_resets_the_counter(
    session: Session, session_factory: sessionmaker[Session], fake: FakeAnthropic
) -> None:
    _configure(session, 3, {"date": "2026-12-02", "count": 3})
    fake.script = [text_msg("neuer Tag")]
    events = _chat(session_factory, fake)
    assert deltas(events) == "neuer Tag"
    assert _usage(session_factory) == {"date": TODAY_ISO, "count": 1}


def test_day_boundary_is_local_berlin_midnight(
    session: Session, session_factory: sessionmaker[Session], fake: FakeAnthropic
) -> None:
    _configure(session, 3, {"date": "2026-12-03", "count": 3})
    # 22:59 UTC = 23:59 Berlin -> still 2026-12-03 -> blocked
    late = datetime(2026, 12, 3, 22, 59, tzinfo=UTC)
    assert deltas(_chat(session_factory, fake, now=late)) == LIMIT_MESSAGE
    assert fake.calls == []
    # 23:00 UTC = 00:00 Berlin on 2026-12-04 -> new day -> allowed
    fake.script = [text_msg("Mitternacht vorbei")]
    midnight = datetime(2026, 12, 3, 23, 0, tzinfo=UTC)
    assert deltas(_chat(session_factory, fake, now=midnight)) == "Mitternacht vorbei"
    assert _usage(session_factory) == {"date": "2026-12-04", "count": 1}


def test_day_boundary_in_summer_time(
    session: Session, session_factory: sessionmaker[Session], fake: FakeAnthropic
) -> None:
    _configure(session, 1, {"date": "2026-07-01", "count": 1})
    # 22:00 UTC = 00:00 CEST on 2026-07-01 -> same local day as the counter -> blocked
    after = datetime(2026, 6, 30, 22, 0, tzinfo=UTC)
    assert deltas(_chat(session_factory, fake, now=after)) == LIMIT_MESSAGE
    assert fake.calls == []
    # 21:59 UTC = 23:59 CEST on 2026-06-30 -> different local day -> allowed
    before = datetime(2026, 6, 30, 21, 59, tzinfo=UTC)
    fake.script = [text_msg("noch gestern")]
    assert deltas(_chat(session_factory, fake, now=before)) == "noch gestern"
    assert _usage(session_factory) == {"date": "2026-06-30", "count": 1}


def test_limit_over_http_is_a_normal_stream_not_an_error_status(
    chat_client: TestClient, session: Session, fake: FakeAnthropic
) -> None:
    _configure(session, 0, None)
    resp = chat_client.post("/api/chat", json={"message": "Hallo"}, headers=AUTH)
    assert resp.status_code == 200
    events = [json.loads(b[len("data: ") :]) for b in resp.text.split("\n\n") if b.strip()]
    assert events == [{"type": "text", "delta": LIMIT_MESSAGE}, {"type": "done"}]
    assert fake.calls == []
