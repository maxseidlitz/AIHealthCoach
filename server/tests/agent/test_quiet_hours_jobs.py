"""F3 (plan M6, brief §11): quiet hours at job level.

Quiet window (default 22:00-07:00 local, setting ``quiet_hours``): no push at all, but insights,
briefing and chat messages are still created; follow-up delivery (LLM call, chat message, push,
``delivered_at``) happens at the first run after the window ended ("Zustellung nach Quiet Hours").
The window arithmetic itself (midnight, DST) is covered in ``tests/notify/test_quiet_hours.py``.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.db.models import Insight, Setting
from tests.agent.helpers import (
    CHEAP_MODEL,
    TODAY,
    FakeAnthropic,
    FakePush,
    add_hrv_streak,
    add_insight,
    add_sleep,
    aware,
    call_job,
    chat_rows,
    fresh,
    local,
    log_rows,
    stored_brief,
    text_msg,
    tool_msg,
    utc,
)

REPLY = "Deine HRV liegt seit drei Tagen unter Baseline. Heute nur 30 Minuten Zone 2."
BRIEF = "Erholung ist solide, heute passt lockeres Zone-2-Training.\n- 17:30 Zone 2"


def _window(session: Session, start: str, end: str) -> None:
    session.merge(Setting(key="quiet_hours", value={"start": start, "end": end}))
    session.commit()


def _delivered(session: Session) -> list[Insight]:
    fresh(session)
    return [i for i in session.scalars(select(Insight)) if i.delivered_at is not None]


# --- rules_hourly / follow-up ---------------------------------------------------------------


def test_rules_create_insights_inside_the_window_but_nothing_is_sent(
    session: Session, session_factory: sessionmaker[Session], llm: FakeAnthropic, push: FakePush
) -> None:
    add_hrv_streak(session, TODAY, streak=3)
    llm.script = [text_msg(REPLY)]
    call_job("job_rules_hourly", session_factory, local(2026, 12, 3, 23, 5), client=llm)
    fresh(session)
    keys = {i.dedupe_key: i for i in session.scalars(select(Insight))}
    assert "hrv_streak:2026-12-03" in keys  # created although it is night
    assert all(i.delivered_at is None for i in keys.values())
    assert llm.calls == []  # no LLM cost for something that cannot be delivered
    assert push.calls == []
    assert chat_rows(session) == []


@pytest.mark.parametrize(
    ("now", "delivered"),
    [
        (local(2026, 12, 4, 6, 59, 59), False),
        (local(2026, 12, 4, 7, 0, 0), True),  # the window ends at 07:00 (exclusive)
        (local(2026, 12, 3, 22, 0, 0), False),  # and starts at 22:00 (inclusive)
        (local(2026, 12, 3, 21, 59, 59), True),
        # spring forward: 06:59:59 CEST / 07:00 CEST (a fixed +1 offset would release an hour early)
        (utc(2027, 3, 28, 4, 59, 59), False),
        (utc(2027, 3, 28, 5, 0, 0), True),
    ],
)
def test_followup_is_delivered_at_the_first_run_after_the_window(
    session: Session,
    session_factory: sessionmaker[Session],
    llm: FakeAnthropic,
    push: FakePush,
    now: datetime,
    delivered: bool,
) -> None:
    created = now - timedelta(hours=3)
    add_insight(session, "hrv_streak", "medium", created, day=created.date())
    llm.script = [text_msg(REPLY)]
    call_job("job_rules_hourly", session_factory, now, client=llm)
    assert (len(_delivered(session)) == 1) is delivered
    assert len(llm.calls) == (1 if delivered else 0)
    assert len(push.calls) == (1 if delivered else 0)
    assert len(chat_rows(session)) == (1 if delivered else 0)
    if delivered:
        assert llm.calls[0]["model"] == CHEAP_MODEL
        stamp = _delivered(session)[0].delivered_at
        assert stamp is not None
        assert aware(stamp) == now


def test_held_insight_is_retried_every_hour_until_delivered(
    session: Session, session_factory: sessionmaker[Session], llm: FakeAnthropic, push: FakePush
) -> None:
    add_insight(session, "hrv_streak", "medium", local(2026, 12, 3, 21, 0))
    llm.script = [text_msg(REPLY)]
    for hour in (22, 23):
        call_job("job_rules_hourly", session_factory, local(2026, 12, 3, hour, 5), client=llm)
    for hour in (0, 3, 6):
        call_job("job_rules_hourly", session_factory, local(2026, 12, 4, hour, 5), client=llm)
    assert llm.calls == [] and push.calls == []
    call_job("job_rules_hourly", session_factory, local(2026, 12, 4, 7, 5), client=llm)
    assert len(llm.calls) == 1
    assert len(push.calls) == 1


def test_custom_window_applies_to_the_followup(
    session: Session, session_factory: sessionmaker[Session], llm: FakeAnthropic, push: FakePush
) -> None:
    _window(session, "10:00", "12:00")
    add_insight(session, "hrv_streak", "medium", local(2026, 12, 3, 8, 0))
    llm.script = [text_msg(REPLY)]
    call_job("job_rules_hourly", session_factory, local(2026, 12, 3, 10, 5), client=llm)
    assert llm.calls == [] and push.calls == []
    call_job("job_rules_hourly", session_factory, local(2026, 12, 3, 12, 5), client=llm)
    assert len(llm.calls) == 1 and len(push.calls) == 1


# --- briefing / weekly review ---------------------------------------------------------------


def test_briefing_inside_the_window_is_stored_but_not_pushed(
    session: Session, session_factory: sessionmaker[Session], llm: FakeAnthropic, push: FakePush
) -> None:
    add_sleep(session, local(2026, 12, 3, 5, 30))
    llm.script = [text_msg(BRIEF)]
    call_job("job_morning_briefing", session_factory, local(2026, 12, 3, 5, 45), client=llm)
    assert len(llm.calls) == 1  # default window 22-07: it is 05:45
    assert stored_brief(session)["text"] == BRIEF  # still created and visible in the app
    assert push.calls == []
    assert log_rows(session, "morning"), "logged"


def test_briefing_is_not_pushed_later_either(
    session: Session, session_factory: sessionmaker[Session], llm: FakeAnthropic, push: FakePush
) -> None:
    """Plan "Briefing-Push": suppressed and stored; the once-per-day rule is not reopened."""
    add_sleep(session, local(2026, 12, 3, 5, 30))
    llm.script = [text_msg(BRIEF), text_msg("ZWEITES BRIEFING")]
    call_job("job_morning_briefing", session_factory, local(2026, 12, 3, 5, 45), client=llm)
    call_job("job_morning_briefing", session_factory, local(2026, 12, 3, 7, 15), client=llm)
    assert len(llm.calls) == 1
    assert push.calls == []


def test_briefing_with_a_window_that_ends_later_than_the_default(
    session: Session, session_factory: sessionmaker[Session], llm: FakeAnthropic, push: FakePush
) -> None:
    _window(session, "22:00", "09:00")
    add_sleep(session, local(2026, 12, 3, 6, 30))
    llm.script = [text_msg(BRIEF)]
    call_job("job_morning_briefing", session_factory, local(2026, 12, 3, 7, 15), client=llm)
    assert stored_brief(session) is not None
    assert push.calls == []


def test_briefing_after_the_window_is_pushed(
    session: Session, session_factory: sessionmaker[Session], llm: FakeAnthropic, push: FakePush
) -> None:
    add_sleep(session, local(2026, 12, 3, 6, 59))
    llm.script = [text_msg(BRIEF)]
    call_job("job_morning_briefing", session_factory, local(2026, 12, 3, 7, 0), client=llm)
    assert len(push.calls) == 1


def test_weekly_review_inside_the_window_is_stored_but_not_pushed(
    session: Session, session_factory: sessionmaker[Session], llm: FakeAnthropic, push: FakePush
) -> None:
    _window(session, "17:00", "19:00")
    llm.script = [
        tool_msg(("get_overview", {})),
        text_msg("Die Woche war solide. Nächste Woche bleibt Zone 2 im Fokus."),
    ]
    call_job("job_weekly_review", session_factory, local(2026, 12, 6, 18, 0), client=llm)
    assert [r.role for r in chat_rows(session)] == ["assistant"]
    assert push.calls == []
