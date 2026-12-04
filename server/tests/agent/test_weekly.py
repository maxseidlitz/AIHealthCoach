"""F5/F8 (plan M6, brief §11 ``weekly_review``): Sunday 18:00 review + plan for next week.

Plan: ``weekly_review`` (So 18:00, trigger registration is covered in ``test_scheduler.py``):
weekly review (<= 150 words, in the prompt) and plan for the next week via ``save_plan``; the
text lands as assistant message in the chat and as push (url ``/#coach``). Without key / at the
limit the job is skipped and logged.
2026-12-06 is a Sunday; next week starts Monday 2026-12-07.
"""

from __future__ import annotations

import contextlib
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.coach.service import calls_today
from app.db.models import PlanItem, Setting
from tests.agent.helpers import (
    FakeAnthropic,
    FakePush,
    call_job,
    chat_rows,
    connection_error,
    fresh,
    local,
    log_blob,
    log_rows,
    prompt_text,
    text_msg,
    tool_msg,
)

JOB = "job_weekly_review"
SUNDAY = local(2026, 12, 6, 18, 0)
FIRST = "Die Woche war solide, vier Einheiten und ein stabiler HRV-Trend."
REVIEW = f"{FIRST} Nächste Woche bleibt der Schwerpunkt auf Zone 2."
NEXT_WEEK_PLAN = (
    "save_plan",
    {
        "items": [
            {
                "date": "2026-12-08",
                "time": "17:30",
                "title": "Zone 2",
                "minutes": 45,
                "type": "Training",
            },
            {
                "date": "2026-12-10",
                "time": "18:00",
                "title": "Mobility",
                "minutes": 20,
                "type": "Wellness",
            },
        ],
        "replace_from": "2026-12-07",
    },
)


def _run(factory: sessionmaker[Session], now: datetime, client: FakeAnthropic | None) -> None:
    call_job(JOB, factory, now, client=client)


def test_review_plan_chat_message_and_push(
    session: Session, session_factory: sessionmaker[Session], llm: FakeAnthropic, push: FakePush
) -> None:
    llm.script = [tool_msg(NEXT_WEEK_PLAN), text_msg(REVIEW)]
    _run(session_factory, SUNDAY, llm)

    assert len(llm.calls) == 2
    names = {t["name"] for t in llm.calls[0]["tools"]}
    assert "save_plan" in names  # writes allowed
    text = prompt_text(llm.calls[0])
    assert "save_plan" in text
    assert "150" in text  # word limit of the review

    fresh(session)
    items = list(session.scalars(select(PlanItem).order_by(PlanItem.date)))
    assert [(i.date.isoformat(), i.title, i.created_by) for i in items] == [
        ("2026-12-08", "Zone 2", "coach"),
        ("2026-12-10", "Mobility", "coach"),
    ]

    rows = chat_rows(session)
    assert [(r.role, r.content) for r in rows] == [("assistant", REVIEW)]

    assert len(push.calls) == 1
    assert push.payloads[0]["url"] == "/#coach"
    assert push.payloads[0]["body"].startswith("Die Woche war solide")
    assert len(push.payloads[0]["body"]) <= 160


def test_calls_count_against_the_shared_limit(
    session: Session, session_factory: sessionmaker[Session], llm: FakeAnthropic, push: FakePush
) -> None:
    llm.script = [tool_msg(NEXT_WEEK_PLAN), text_msg(REVIEW)]
    _run(session_factory, SUNDAY, llm)
    assert calls_today(fresh(session), SUNDAY) == 2


def test_without_api_key_skipped_and_logged(
    session: Session, session_factory: sessionmaker[Session], push: FakePush
) -> None:
    _run(session_factory, SUNDAY, None)
    assert chat_rows(session) == []
    assert push.calls == []
    assert list(session.scalars(select(PlanItem))) == []
    assert [r.action for r in log_rows(session, "weekly")] == ["skipped"]


def test_at_the_limit_skipped_and_logged(
    session: Session, session_factory: sessionmaker[Session], llm: FakeAnthropic, push: FakePush
) -> None:
    session.add(Setting(key="llm_daily_limit", value=10))
    session.add(Setting(key="llm_usage", value={"date": "2026-12-06", "count": 10}))
    session.commit()
    llm.script = [text_msg(REVIEW)]
    _run(session_factory, SUNDAY, llm)
    assert llm.calls == []
    assert chat_rows(session) == []
    assert push.calls == []
    assert [r.action for r in log_rows(session, "weekly")] == ["skipped"]


def test_llm_failure_stores_nothing(
    session: Session, session_factory: sessionmaker[Session], llm: FakeAnthropic, push: FakePush
) -> None:
    llm.script = [connection_error()]
    with contextlib.suppress(Exception):
        _run(session_factory, SUNDAY, llm)
    assert chat_rows(session) == []
    assert push.calls == []


def test_agent_log_has_metadata_only(
    session: Session, session_factory: sessionmaker[Session], llm: FakeAnthropic, push: FakePush
) -> None:
    llm.script = [tool_msg(NEXT_WEEK_PLAN), text_msg(REVIEW)]
    _run(session_factory, SUNDAY, llm)
    assert log_rows(session, "weekly")
    blob = log_blob(session)
    for secret in ("Zone 2", "Mobility", "solide", "HRV-Trend", "SECRETPATH"):
        assert secret not in blob
