"""F2/F8 (plan M6, brief §11 ``rules_hourly``/``insight_followup``).

``job_rules_hourly`` evaluates the rules (``evaluate_rules``, brief §8) and then runs the follow-up:
candidates are insights with severity >= medium, ``delivered_at IS NULL`` and ``created_at`` less
than 24 h old; per rule (the part of ``dedupe_key`` before ``:``) at most one follow-up per 6 h (the
time of the last follow-up comes from ``agent_log``); CHEAP_MODEL; success -> assistant message in
``chat_messages``, ``delivered_at = now``, push with url ``/#coach``. Without API key or at the
limit the insight title is pushed directly (no LLM) and ``delivered_at`` is set.
Hand-derived hrv_streak setup: see ``tests.agent.helpers.add_hrv_streak``.
"""

from __future__ import annotations

import contextlib
import logging
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.coach.service import calls_today
from app.db.models import Insight, Setting
from tests.agent.helpers import (
    CHEAP_MODEL,
    TODAY,
    FakeAnthropic,
    FakePush,
    add_hrv_streak,
    add_insight,
    aware,
    call_job,
    chat_rows,
    connection_error,
    fresh,
    local,
    log_blob,
    log_rows,
    prompt_text,
    text_msg,
)

JOB = "job_rules_hourly"
NOW = local(2026, 12, 3, 10, 5)
REPLY = "Deine HRV liegt seit drei Tagen unter Baseline. Heute nur 30 Minuten Zone 2 am Nachmittag."
TITLE = "HRV seit 3 Tagen unter Baseline"


def _run(factory: sessionmaker[Session], now: datetime, client: FakeAnthropic | None) -> None:
    call_job(JOB, factory, now, client=client)


def _insights(session: Session) -> dict[str, Insight]:
    fresh(session)
    return {i.dedupe_key: i for i in session.scalars(select(Insight))}


def _medium(
    session: Session,
    rule: str = "hrv_streak",
    created: datetime | None = None,
    day: date = TODAY,
) -> Insight:
    return add_insight(
        session, rule, "medium", created or local(2026, 12, 3, 8, 0), day=day, title=TITLE
    )


def _delivered_at(session: Session, key: str) -> datetime | None:
    stamp = _insights(session)[key].delivered_at
    return aware(stamp) if stamp is not None else None


# --- rules_hourly creates insights ------------------------------------------------------------


def test_rules_hourly_creates_hrv_streak_insight_from_the_rules(
    session: Session, session_factory: sessionmaker[Session], llm: FakeAnthropic, push: FakePush
) -> None:
    add_hrv_streak(session, TODAY, streak=3)
    llm.script = [text_msg(REPLY)]
    _run(session_factory, NOW, llm)
    found = _insights(session)
    assert set(found) == {"hrv_streak:2026-12-03"}  # brief §8 dedupe key
    insight = found["hrv_streak:2026-12-03"]
    assert (insight.severity, insight.title) == ("medium", TITLE)
    assert aware(insight.created_at) == NOW


def test_hrv_streak_leads_to_a_push(
    session: Session, session_factory: sessionmaker[Session], llm: FakeAnthropic, push: FakePush
) -> None:
    """Acceptance F2: the ``hrv_streak`` hint arrives as push (url -> coach)."""
    add_hrv_streak(session, TODAY, streak=3)
    llm.script = [text_msg(REPLY)]
    _run(session_factory, NOW, llm)
    assert len(push.calls) == 1
    assert push.payloads[0]["url"] == "/#coach"
    assert push.payloads[0]["body"].startswith("Deine HRV liegt seit drei Tagen")


def test_second_hourly_run_creates_nothing_new_and_costs_nothing(
    session: Session, session_factory: sessionmaker[Session], llm: FakeAnthropic, push: FakePush
) -> None:
    add_hrv_streak(session, TODAY, streak=3)
    llm.script = [text_msg(REPLY), text_msg("DARF NICHT KOMMEN")]
    _run(session_factory, NOW, llm)
    _run(session_factory, NOW + timedelta(hours=1), llm)
    assert len(_insights(session)) == 1
    assert len(llm.calls) == 1
    assert len(push.calls) == 1
    assert len(chat_rows(session)) == 1


def test_low_severity_insights_are_created_but_not_followed_up(
    session: Session, session_factory: sessionmaker[Session], llm: FakeAnthropic, push: FakePush
) -> None:
    now = local(2026, 12, 3, 19, 5)  # missing_checkin (low) fires from 19:00
    _run(session_factory, now, llm)
    found = _insights(session)
    assert set(found) == {"missing_checkin:2026-12-03"}
    assert found["missing_checkin:2026-12-03"].severity == "low"
    assert found["missing_checkin:2026-12-03"].delivered_at is None
    assert llm.calls == []
    assert push.calls == []
    assert chat_rows(session) == []


# --- follow-up ------------------------------------------------------------------------------------


def test_followup_uses_cheap_model_writes_chat_message_and_marks_delivered(
    session: Session, session_factory: sessionmaker[Session], llm: FakeAnthropic, push: FakePush
) -> None:
    insight = _medium(session)
    llm.script = [text_msg(REPLY)]
    _run(session_factory, NOW, llm)

    assert len(llm.calls) == 1
    assert llm.calls[0]["model"] == CHEAP_MODEL
    assert TITLE in prompt_text(llm.calls[0])  # insight title is passed as data
    assert "Synthetischer Insight-Text." in prompt_text(llm.calls[0])

    rows = chat_rows(session)
    assert [(r.role, r.content) for r in rows] == [("assistant", REPLY)]
    assert aware(rows[0].created_at) == NOW
    assert _delivered_at(session, insight.dedupe_key) == NOW
    assert len(push.calls) == 1
    assert push.payloads[0]["url"] == "/#coach"
    assert push.payloads[0]["body"].startswith("Deine HRV liegt seit drei Tagen")
    assert calls_today(fresh(session), NOW) == 1


@pytest.mark.parametrize("severity", ["medium", "high"])
def test_medium_and_high_are_followed_up(
    session: Session,
    session_factory: sessionmaker[Session],
    llm: FakeAnthropic,
    push: FakePush,
    severity: str,
) -> None:
    add_insight(session, "sleep_debt", severity, local(2026, 12, 3, 8, 0))
    llm.script = [text_msg(REPLY)]
    _run(session_factory, NOW, llm)
    assert len(llm.calls) == 1


@pytest.mark.parametrize("severity", ["low", "info", ""])
def test_below_medium_is_not_followed_up(
    session: Session,
    session_factory: sessionmaker[Session],
    llm: FakeAnthropic,
    push: FakePush,
    severity: str,
) -> None:
    add_insight(session, "missing_checkin", severity, local(2026, 12, 3, 8, 0))
    _run(session_factory, NOW, llm)
    assert llm.calls == []
    assert push.calls == []


@pytest.mark.parametrize(
    ("age", "followed"),
    [
        (timedelta(hours=23, minutes=59, seconds=59), True),
        (timedelta(hours=24), False),  # "< 24 h": exactly 24 h is too old
        (timedelta(hours=24, seconds=1), False),
        (timedelta(days=3), False),
    ],
)
def test_only_insights_younger_than_24_hours(
    session: Session,
    session_factory: sessionmaker[Session],
    llm: FakeAnthropic,
    push: FakePush,
    age: timedelta,
    followed: bool,
) -> None:
    insight = add_insight(session, "hrv_streak", "medium", NOW - age, day=TODAY - timedelta(days=1))
    llm.script = [text_msg(REPLY)]
    _run(session_factory, NOW, llm)
    assert len(llm.calls) == (1 if followed else 0)
    assert (_insights(session)[insight.dedupe_key].delivered_at is not None) is followed


def test_already_delivered_insights_are_skipped(
    session: Session, session_factory: sessionmaker[Session], llm: FakeAnthropic, push: FakePush
) -> None:
    insight = _medium(session)
    insight.delivered_at = local(2026, 12, 3, 9, 0)
    session.commit()
    _run(session_factory, NOW, llm)
    assert llm.calls == []
    assert push.calls == []


# --- cooldown 6 h per rule ------------------------------------------------------------------------


def test_one_followup_per_rule_per_run(
    session: Session, session_factory: sessionmaker[Session], llm: FakeAnthropic, push: FakePush
) -> None:
    _medium(session, "hrv_streak", local(2026, 12, 2, 20, 0), day=TODAY - timedelta(days=1))
    _medium(session, "hrv_streak", local(2026, 12, 3, 8, 0), day=TODAY)
    llm.script = [text_msg(REPLY), text_msg("DARF NICHT KOMMEN")]
    _run(session_factory, NOW, llm)
    assert len(llm.calls) == 1
    assert len(push.calls) == 1
    delivered = [i for i in _insights(session).values() if i.delivered_at is not None]
    assert len(delivered) == 1


def test_cooldown_is_six_hours_inclusive_of_the_boundary(
    session: Session, session_factory: sessionmaker[Session], llm: FakeAnthropic, push: FakePush
) -> None:
    _medium(session, "hrv_streak", local(2026, 12, 2, 20, 0), day=TODAY - timedelta(days=1))
    _medium(session, "hrv_streak", local(2026, 12, 3, 8, 0), day=TODAY)
    llm.script = [text_msg(REPLY), text_msg("Zweite Nachricht zur gleichen Regel.")]
    _run(session_factory, NOW, llm)  # 10:05: first follow-up
    assert len(llm.calls) == 1

    _run(session_factory, NOW + timedelta(hours=5, minutes=59, seconds=59), llm)  # 16:04:59
    assert len(llm.calls) == 1  # still cooling down
    assert len(push.calls) == 1

    _run(session_factory, NOW + timedelta(hours=6), llm)  # 16:05:00 exactly
    assert len(llm.calls) == 2
    assert len(push.calls) == 2
    assert all(i.delivered_at is not None for i in _insights(session).values())


def test_cooldown_is_per_rule(
    session: Session, session_factory: sessionmaker[Session], llm: FakeAnthropic, push: FakePush
) -> None:
    _medium(session, "hrv_streak")
    _medium(session, "sleep_debt")
    llm.script = [text_msg(REPLY), text_msg("Schlafdefizit: heute früh ins Bett.")]
    _run(session_factory, NOW, llm)
    assert len(llm.calls) == 2  # a different rule is not blocked by the first one's cooldown
    assert len(push.calls) == 2
    assert {r.role for r in chat_rows(session)} == {"assistant"}
    assert len(chat_rows(session)) == 2


def test_cooldown_does_not_depend_on_a_restart(
    session: Session, session_factory: sessionmaker[Session], llm: FakeAnthropic, push: FakePush
) -> None:
    """State is in ``agent_log`` (plan), so a fresh process sees the same cooldown."""
    _medium(session, "hrv_streak", local(2026, 12, 2, 20, 0), day=TODAY - timedelta(days=1))
    _medium(session, "hrv_streak", local(2026, 12, 3, 8, 0), day=TODAY)
    llm.script = [text_msg(REPLY), text_msg("DARF NICHT KOMMEN")]
    _run(session_factory, NOW, llm)
    assert log_rows(session, "followup"), "the follow-up is recorded in agent_log"
    session.expire_all()
    _run(session_factory, NOW + timedelta(hours=1), llm)
    assert len(llm.calls) == 1


# --- no key / limit / errors ----------------------------------------------------------------------


def test_without_api_key_the_title_is_pushed_directly(
    session: Session, session_factory: sessionmaker[Session], push: FakePush
) -> None:
    insight = _medium(session)
    _run(session_factory, NOW, None)
    assert len(push.calls) == 1
    payload = push.payloads[0]
    assert TITLE in payload["title"] + " " + payload["body"]
    assert payload["url"] == "/#coach"
    assert _delivered_at(session, insight.dedupe_key) == NOW
    assert chat_rows(session) == []  # no LLM -> no coach message


def test_at_the_limit_the_title_is_pushed_directly_without_an_llm_call(
    session: Session, session_factory: sessionmaker[Session], llm: FakeAnthropic, push: FakePush
) -> None:
    insight = _medium(session)
    session.add(Setting(key="llm_daily_limit", value=4))
    session.add(Setting(key="llm_usage", value={"date": "2026-12-03", "count": 4}))
    session.commit()
    _run(session_factory, NOW, llm)
    assert llm.calls == []
    assert len(push.calls) == 1
    assert TITLE in push.payloads[0]["title"] + " " + push.payloads[0]["body"]
    assert _insights(session)[insight.dedupe_key].delivered_at is not None
    assert calls_today(fresh(session), NOW) == 4  # nothing was counted
    assert log_rows(session, "followup"), "the skip/fallback is logged"


def test_llm_failure_leaves_the_insight_undelivered_for_the_next_run(
    session: Session, session_factory: sessionmaker[Session], llm: FakeAnthropic, push: FakePush
) -> None:
    insight = _medium(session)
    llm.script = [connection_error(), text_msg(REPLY)]
    with contextlib.suppress(Exception):  # APScheduler would swallow a failing job
        _run(session_factory, NOW, llm)
    assert _insights(session)[insight.dedupe_key].delivered_at is None
    assert push.calls == []
    assert chat_rows(session) == []
    _run(session_factory, NOW + timedelta(hours=1), llm)
    assert _insights(session)[insight.dedupe_key].delivered_at is not None
    assert len(push.calls) == 1


def test_delivery_is_recorded_even_without_any_push_channel(
    session: Session, session_factory: sessionmaker[Session], llm: FakeAnthropic
) -> None:
    insight = _medium(session)
    llm.script = [text_msg(REPLY)]
    _run(session_factory, NOW, llm)  # no VAPID, no ntfy -> nothing to send, chat message remains
    assert _insights(session)[insight.dedupe_key].delivered_at is not None
    assert [r.content for r in chat_rows(session)] == [REPLY]


# --- logging --------------------------------------------------------------------------------------


def test_agent_log_and_logs_contain_no_insight_or_reply_text(
    session: Session,
    session_factory: sessionmaker[Session],
    llm: FakeAnthropic,
    push: FakePush,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    add_insight(
        session,
        "hrv_streak",
        "medium",
        local(2026, 12, 3, 8, 0),
        title="GEHEIMER-TITEL-4711",
        body="GEHEIMER-TEXT-0815",
    )
    llm.script = [text_msg("GEHEIME-ANTWORT-1234 Zone 2 heute.")]
    _run(session_factory, NOW, llm)
    blob = log_blob(session) + caplog.text
    for secret in ("GEHEIMER", "GEHEIME-ANTWORT", "SECRETPATH", "test-anthropic-key"):
        assert secret not in blob
