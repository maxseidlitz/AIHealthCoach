"""Helpers for the M6 agent tests (docs/loop/m6-plan.md, brief §11).

Job functions live in ``app.agent.jobs`` and are named ``job_<name>`` (the plan fixes only the
job names, not the signatures). ``call_job`` therefore passes arguments by *parameter name*:
``session_factory``/``session``, ``now`` (the injected clock, mandatory for every job) and,
where a job accepts one, ``client`` / ``client_factory`` (the Anthropic client or a factory for it;
``None`` = no API key). Other keyword parameters can be passed as ``extra``.
All data is synthetic.
"""

from __future__ import annotations

import importlib
import inspect
import json
from datetime import UTC, date, datetime, timedelta
from typing import Any

import anthropic
import httpx2
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import (
    AgentLog,
    ChatMessage,
    DailySummary,
    Insight,
    SleepSession,
)
from app.tools.settings import get_setting
from tests.coach.helpers import (
    BERLIN,
    TODAY,
    FakeAnthropic,
    message_text,
    system_text,
    text_msg,
    tool_msg,
)
from tests.notify.helpers import FakePush, local, utc

__all__ = [
    "BERLIN",
    "CHEAP_MODEL",
    "COACH_MODEL",
    "TODAY",
    "FakeAnthropic",
    "FakePush",
    "add_hrv_streak",
    "add_insight",
    "add_sleep",
    "aware",
    "call_job",
    "chat_rows",
    "connection_error",
    "fresh",
    "local",
    "log_blob",
    "log_rows",
    "prompt_text",
    "stored_brief",
    "text_msg",
    "tool_msg",
    "utc",
]

COACH_MODEL = "claude-test-coach"
CHEAP_MODEL = "claude-test-cheap"


def call_job(
    name: str,
    session_factory: sessionmaker[Session],
    now: datetime,
    *,
    client: FakeAnthropic | None = None,
    **extra: Any,
) -> Any:
    jobs = importlib.import_module("app.agent.jobs")
    fn = getattr(jobs, name)
    kwargs: dict[str, Any] = {}
    opened: Session | None = None
    for pname in inspect.signature(fn).parameters:
        if pname in ("session_factory", "factory"):
            kwargs[pname] = session_factory
        elif pname == "session":
            opened = session_factory()
            kwargs[pname] = opened
        elif pname == "now":
            kwargs[pname] = now
        elif pname in ("client", "llm", "anthropic_client"):
            kwargs[pname] = client
        elif pname == "client_factory":
            kwargs[pname] = lambda: client
        elif pname in extra:
            kwargs[pname] = extra[pname]
    try:
        return fn(**kwargs)
    finally:
        if opened is not None:
            opened.close()


def aware(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def fresh(session: Session) -> Session:
    session.expire_all()
    return session


def add_sleep(session: Session, end: datetime, source_id: str | None = None) -> None:
    session.add(
        SleepSession(
            start=end - timedelta(hours=8),
            end=end,
            asleep_min=420.0,
            deep_min=70.0,
            rem_min=90.0,
            core_min=260.0,
            awake_min=30.0,
            source="synthetic",
            source_id=source_id or f"sleep-{end.isoformat()}",
        )
    )
    session.commit()


def add_hrv_streak(session: Session, today: date, streak: int = 3) -> None:
    """``daily_summary`` rows giving ``hrv_streak == streak`` for ``today``.

    Days today-30 .. today-streak hold 50 ms, the last ``streak`` days 40 ms. Baseline (30 days
    before today, mean) = (50 * (31 - streak) + 40 * (streak - 1)) / 30; for streak 3 that is
    49.33 -> threshold 46.33 and 40 < 46.33; the day before the streak (50) is not below it.
    """
    for offset in range(0, 31):
        day = today - timedelta(days=offset)
        session.add(DailySummary(date=day, hrv_ms=40.0 if offset < streak else 50.0))
    session.commit()


def add_insight(
    session: Session,
    rule: str,
    severity: str,
    created_at: datetime,
    day: date = TODAY,
    title: str | None = None,
    body: str = "Synthetischer Insight-Text.",
) -> Insight:
    insight = Insight(
        created_at=created_at,
        kind=rule,
        severity=severity,
        title=title or f"Synthetischer Titel {rule}",
        body=body,
        dedupe_key=f"{rule}:{day.isoformat()}",
        delivered_at=None,
    )
    session.add(insight)
    session.commit()
    return insight


def log_rows(session: Session, needle: str) -> list[AgentLog]:
    fresh(session)
    return [r for r in session.scalars(select(AgentLog).order_by(AgentLog.id)) if needle in r.job]


def log_blob(session: Session) -> str:
    fresh(session)
    return "\n".join(f"{r.job}|{r.action}|{r.detail}" for r in session.scalars(select(AgentLog)))


def chat_rows(session: Session) -> list[ChatMessage]:
    fresh(session)
    return list(session.scalars(select(ChatMessage).order_by(ChatMessage.id)))


def stored_brief(session: Session) -> Any:
    fresh(session)
    return get_setting(session, "brief", None)


def prompt_text(call: dict[str, Any]) -> str:
    """System prompt plus every message text of one recorded Anthropic call."""
    parts = [system_text(call)]
    parts += [message_text(m) for m in call["messages"]]
    return "\n".join(parts)


def connection_error() -> anthropic.APIConnectionError:
    return anthropic.APIConnectionError(
        request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    )


def detail_json(row: AgentLog) -> dict[str, Any]:
    parsed: dict[str, Any] = json.loads(row.detail or "{}")
    return parsed
