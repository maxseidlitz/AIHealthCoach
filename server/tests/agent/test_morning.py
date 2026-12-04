"""F1/F8 (plan M6, brief §11 ``morning_briefing``): trigger window, once per day, writes, push.

Plan "Jobs & Zeiten": ``morning_briefing_check`` runs every 15 min between 04:00 and 12:00 local;
trigger = a sleep session with ``end`` today (local) >= 04:00 exists and no briefing of today is
stored; at 08:00 it runs even without sleep data. COACH_MODEL; may call the write tools
(``save_plan``, ``request_health_check``); stores ``settings["brief"] = {date, text, created_at}``
(like ``POST /api/brief``) and pushes the first sentence with url ``/#heute``. Without API key or at
the daily limit: nothing is generated, ``agent_log`` gets ``skipped`` (F8). Hand-derived time facts:
Berlin = UTC+1 until 2027-03-28 03:00 local, UTC+2 afterwards.
"""

from __future__ import annotations

import contextlib
import logging
from datetime import datetime

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.coach.service import calls_today, reserve_call
from app.db.models import HealthCheck, PlanItem, Setting
from tests.agent.helpers import (
    CHEAP_MODEL,
    COACH_MODEL,
    FakeAnthropic,
    FakePush,
    add_sleep,
    aware,
    call_job,
    connection_error,
    fresh,
    local,
    log_blob,
    log_rows,
    prompt_text,
    stored_brief,
    text_msg,
    tool_msg,
    utc,
)
from tests.coach.helpers import system_text

JOB = "job_morning_briefing"
FIRST = "Erholung ist solide, heute passt lockeres Zone-2-Training."
TEXT = f"{FIRST}\n- 07:30 Frühstück\n- 17:30 Zone 2\n- 22:30 Licht aus"
NOW = local(2026, 12, 3, 7, 15)  # Thursday, CET


def _run(factory: sessionmaker[Session], now: datetime, client: FakeAnthropic | None) -> None:
    call_job(JOB, factory, now, client=client)


def _sleep_ended_today(session: Session, hour: int = 6, minute: int = 30) -> None:
    add_sleep(session, local(2026, 12, 3, hour, minute))


# --- happy path ----------------------------------------------------------------------------


def test_briefing_generated_stored_and_pushed(
    session: Session, session_factory: sessionmaker[Session], llm: FakeAnthropic, push: FakePush
) -> None:
    _sleep_ended_today(session)
    llm.script = [text_msg(TEXT)]
    _run(session_factory, NOW, llm)

    assert len(llm.calls) == 1
    assert llm.calls[0]["model"] == COACH_MODEL
    assert llm.calls[0]["model"] != CHEAP_MODEL
    assert "briefing" in prompt_text(llm.calls[0]).lower()

    brief = stored_brief(session)
    assert brief["date"] == "2026-12-03"
    assert brief["text"] == TEXT
    assert aware(datetime.fromisoformat(brief["created_at"])) == NOW

    assert len(push.calls) == 1
    payload = push.payloads[0]
    assert payload["url"] == "/#heute"
    assert payload["body"].rstrip(".") == FIRST.rstrip(".")  # first sentence only
    assert "17:30" not in payload["body"]
    assert len(payload["title"]) <= 60 and len(payload["body"]) <= 160


def test_briefing_is_visible_to_the_overview_contract(
    session: Session, session_factory: sessionmaker[Session], llm: FakeAnthropic, push: FakePush
) -> None:
    """Same stored shape as ``POST /api/brief`` so the "Heute" screen shows it."""
    from app.api.overview import get_ui_overview

    _sleep_ended_today(session)
    llm.script = [text_msg(TEXT)]
    _run(session_factory, NOW, llm)
    assert get_ui_overview(fresh(session), NOW)["brief"]["text"] == TEXT


def test_tools_include_the_write_tools_and_plan_and_check_are_created(
    session: Session, session_factory: sessionmaker[Session], llm: FakeAnthropic, push: FakePush
) -> None:
    _sleep_ended_today(session)
    llm.script = [
        tool_msg(
            (
                "save_plan",
                {
                    "items": [
                        {
                            "date": "2026-12-03",
                            "time": "17:30",
                            "title": "Zone 2",
                            "minutes": 45,
                            "type": "Training",
                        }
                    ],
                    "replace_from": "2026-12-03",
                },
            ),
            (
                "request_health_check",
                {
                    "kind": "breathing_1min",
                    "due_at": "2026-12-04T07:30:00+01:00",
                    "reason": "Kontrollmessung nach kurzer Nacht",
                },
            ),
        ),
        text_msg(TEXT),
    ]
    _run(session_factory, NOW, llm)

    names = {t["name"] for t in llm.calls[0]["tools"]}
    assert {"save_plan", "request_health_check", "get_overview"} <= names
    assert all(c["model"] == COACH_MODEL for c in llm.calls)

    fresh(session)
    items = list(session.scalars(select(PlanItem)))
    assert [(i.title, i.created_by, i.minutes, i.type) for i in items] == [
        ("Zone 2", "coach", 45, "Training")
    ]
    assert items[0].date.isoformat() == "2026-12-03"
    checks = list(session.scalars(select(HealthCheck)))
    assert [(c.kind, c.status) for c in checks] == [("breathing_1min", "open")]
    assert aware(checks[0].due_at) == local(2026, 12, 4, 7, 30)
    assert stored_brief(session)["text"] == TEXT
    assert len(push.calls) == 1


def test_every_llm_call_counts_against_the_shared_daily_counter(
    session: Session, session_factory: sessionmaker[Session], llm: FakeAnthropic, push: FakePush
) -> None:
    _sleep_ended_today(session)
    llm.script = [tool_msg(("get_overview", {})), text_msg(TEXT)]
    _run(session_factory, NOW, llm)
    assert len(llm.calls) == 2
    assert calls_today(fresh(session), NOW) == 2  # same ``llm_usage`` counter as the chat


# --- trigger window --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("now", "sleep_end", "runs"),
    [
        # sleep today: end must be >= 04:00 local
        (local(2026, 12, 3, 4, 0), local(2026, 12, 3, 4, 0), True),  # end exactly 04:00
        (local(2026, 12, 3, 4, 15), local(2026, 12, 3, 3, 59, 59), False),  # one second early
        (local(2026, 12, 3, 4, 0), local(2026, 12, 3, 3, 40), False),
        (local(2026, 12, 3, 7, 15), local(2026, 12, 3, 6, 30), True),
        (local(2026, 12, 3, 7, 45), local(2026, 12, 3, 7, 40), True),
        # check before 04:00 never runs, even if a (very early) sleep exists
        (local(2026, 12, 3, 3, 45), local(2026, 12, 3, 3, 40), False),
        (local(2026, 12, 3, 3, 59, 59), local(2026, 12, 3, 3, 30), False),
        # sleep that ended yesterday evening/afternoon is not "today's sleep data"
        (local(2026, 12, 3, 7, 15), local(2026, 12, 2, 23, 30), False),
        (local(2026, 12, 3, 7, 15), local(2026, 12, 2, 7, 0), False),
    ],
)
def test_trigger_needs_sleep_ending_today_at_or_after_0400(
    session: Session,
    session_factory: sessionmaker[Session],
    llm: FakeAnthropic,
    push: FakePush,
    now: datetime,
    sleep_end: datetime,
    runs: bool,
) -> None:
    add_sleep(session, sleep_end)
    llm.script = [text_msg(TEXT)]
    _run(session_factory, now, llm)
    assert len(llm.calls) == (1 if runs else 0)
    assert (stored_brief(session) is not None) is runs


@pytest.mark.parametrize(
    ("now", "runs"),
    [
        (local(2026, 12, 3, 4, 0), False),
        (local(2026, 12, 3, 7, 45), False),
        (local(2026, 12, 3, 7, 59, 59), False),
        (local(2026, 12, 3, 8, 0), True),  # at 08:00 it runs even without sleep data
    ],
)
def test_without_sleep_data_the_briefing_waits_until_0800(
    session: Session,
    session_factory: sessionmaker[Session],
    llm: FakeAnthropic,
    push: FakePush,
    now: datetime,
    runs: bool,
) -> None:
    llm.script = [text_msg(TEXT)]
    _run(session_factory, now, llm)
    assert len(llm.calls) == (1 if runs else 0)
    assert (stored_brief(session) is not None) is runs


@pytest.mark.parametrize(
    ("now", "sleep_end", "runs"),
    [
        # 2027-03-28: CET -> CEST at 02:00 local (01:00 UTC). 04:00 local = 02:00 UTC.
        (utc(2027, 3, 28, 2, 30), utc(2027, 3, 28, 2, 0), True),  # end 04:00 CEST exactly
        (utc(2027, 3, 28, 2, 30), utc(2027, 3, 28, 1, 59, 59), False),  # 03:59:59 CEST
        (
            utc(2027, 3, 28, 3, 0),
            utc(2027, 3, 28, 2, 30),
            True,
        ),  # 04:30 CEST (would be 03:30 w/ +1)
        # "today" is decided by the local date: 23:30 CET on the 27th is 22:30 UTC
        (utc(2027, 3, 28, 3, 0), utc(2027, 3, 27, 22, 30), False),
        # 08:00 CEST = 06:00 UTC: no sleep data, still runs; one second earlier it does not
        (utc(2027, 3, 28, 6, 0), None, True),
        (utc(2027, 3, 28, 5, 59, 59), None, False),
        # Winter day for contrast: 02:30 UTC is 03:30 CET -> before 04:00, no trigger
        (utc(2026, 12, 3, 3, 0), utc(2026, 12, 3, 2, 30), False),
        # Fall back 2027-10-31 (03:00 CEST -> 02:00 CET, 01:00 UTC): 04:00 CET = 03:00 UTC
        (utc(2027, 10, 31, 3, 30), utc(2027, 10, 31, 3, 0), True),
        (utc(2027, 10, 31, 3, 30), utc(2027, 10, 31, 2, 59, 59), False),
        (utc(2027, 10, 31, 7, 0), None, True),  # 08:00 CET
        (utc(2027, 10, 31, 6, 59, 59), None, False),
    ],
)
def test_trigger_uses_local_time_across_dst_changes(
    session: Session,
    session_factory: sessionmaker[Session],
    llm: FakeAnthropic,
    push: FakePush,
    now: datetime,
    sleep_end: datetime | None,
    runs: bool,
) -> None:
    if sleep_end is not None:
        add_sleep(session, sleep_end)
    llm.script = [text_msg(TEXT)]
    _run(session_factory, now, llm)
    assert len(llm.calls) == (1 if runs else 0)


# --- exactly once per day ----------------------------------------------------------------------


def test_runs_exactly_once_per_day(
    session: Session, session_factory: sessionmaker[Session], llm: FakeAnthropic, push: FakePush
) -> None:
    _sleep_ended_today(session)
    llm.script = [text_msg(TEXT), text_msg("ZWEITES BRIEFING")]
    for now in (local(2026, 12, 3, 7, 15), local(2026, 12, 3, 7, 30), local(2026, 12, 3, 8, 0)):
        _run(session_factory, now, llm)
    assert len(llm.calls) == 1
    assert len(push.calls) == 1
    assert stored_brief(session)["text"] == TEXT


def test_a_briefing_requested_in_the_app_counts_as_todays_briefing(
    session: Session, session_factory: sessionmaker[Session], llm: FakeAnthropic, push: FakePush
) -> None:
    _sleep_ended_today(session)
    session.add(
        Setting(
            key="brief",
            value={"date": "2026-12-03", "text": "Manuell", "created_at": "2026-12-03T05:50:00Z"},
        )
    )
    session.commit()
    llm.script = [text_msg(TEXT)]
    _run(session_factory, NOW, llm)
    assert llm.calls == []
    assert push.calls == []
    assert stored_brief(session)["text"] == "Manuell"


def test_yesterdays_briefing_does_not_block_today(
    session: Session, session_factory: sessionmaker[Session], llm: FakeAnthropic, push: FakePush
) -> None:
    _sleep_ended_today(session)
    session.add(
        Setting(
            key="brief",
            value={"date": "2026-12-02", "text": "Gestern", "created_at": "2026-12-02T05:50:00Z"},
        )
    )
    session.commit()
    llm.script = [text_msg(TEXT)]
    _run(session_factory, NOW, llm)
    assert len(llm.calls) == 1
    assert stored_brief(session)["date"] == "2026-12-03"


def test_next_day_runs_again(
    session: Session, session_factory: sessionmaker[Session], llm: FakeAnthropic, push: FakePush
) -> None:
    _sleep_ended_today(session)
    llm.script = [text_msg(TEXT), text_msg("Zweiter Tag ist ruhiger. - 08:00 Spaziergang")]
    _run(session_factory, NOW, llm)
    add_sleep(session, local(2026, 12, 4, 6, 45))
    _run(session_factory, local(2026, 12, 4, 7, 15), llm)
    assert len(llm.calls) == 2
    assert stored_brief(session)["date"] == "2026-12-04"
    assert len(push.calls) == 2


def test_failed_generation_is_retried_by_the_next_check(
    session: Session, session_factory: sessionmaker[Session], llm: FakeAnthropic, push: FakePush
) -> None:
    """Missed runs are made up by the 15-minute check (plan "Scheduler statt Job-Store")."""
    _sleep_ended_today(session)
    llm.script = [connection_error(), text_msg(TEXT)]
    with contextlib.suppress(Exception):  # the scheduler would swallow it; the state counts
        _run(session_factory, local(2026, 12, 3, 7, 15), llm)
    assert stored_brief(session) is None
    assert push.calls == []
    _run(session_factory, local(2026, 12, 3, 7, 30), llm)
    assert stored_brief(session)["text"] == TEXT
    assert len(push.calls) == 1


# --- no key / limit (F8) -------------------------------------------------------------------------


def test_without_api_key_the_job_skips_and_logs_skipped(
    session: Session, session_factory: sessionmaker[Session], push: FakePush
) -> None:
    _sleep_ended_today(session)
    _run(session_factory, NOW, None)  # no ANTHROPIC_API_KEY -> build_client_or_none() is None
    assert stored_brief(session) is None
    assert push.calls == []
    rows = log_rows(session, "morning")
    assert [r.action for r in rows] == ["skipped"]


def test_at_the_daily_limit_the_job_skips_and_logs_skipped(
    session: Session, session_factory: sessionmaker[Session], llm: FakeAnthropic, push: FakePush
) -> None:
    _sleep_ended_today(session)
    session.add(Setting(key="llm_daily_limit", value=3))
    session.add(Setting(key="llm_usage", value={"date": "2026-12-03", "count": 3}))
    session.commit()
    llm.script = [text_msg(TEXT)]
    _run(session_factory, NOW, llm)
    assert llm.calls == []
    assert stored_brief(session) is None
    assert push.calls == []
    assert [r.action for r in log_rows(session, "morning")] == ["skipped"]


def test_limit_counter_is_shared_with_the_chat(
    session: Session, session_factory: sessionmaker[Session], llm: FakeAnthropic, push: FakePush
) -> None:
    _sleep_ended_today(session)
    # Spec change (fix round 1): jobs keep a chat reserve of 20 calls, so the job runs at 79/100.
    session.add(Setting(key="llm_daily_limit", value=100))
    session.add(Setting(key="llm_usage", value={"date": "2026-12-03", "count": 79}))  # chat: 79
    session.commit()
    llm.script = [text_msg(TEXT)]
    _run(session_factory, NOW, llm)
    assert len(llm.calls) == 1
    assert calls_today(fresh(session), NOW) == 80
    assert reserve_call(session, NOW) is True  # the chat still has its reserve


def test_usage_of_yesterday_does_not_block_today(
    session: Session, session_factory: sessionmaker[Session], llm: FakeAnthropic, push: FakePush
) -> None:
    _sleep_ended_today(session)
    session.add(Setting(key="llm_daily_limit", value=1))
    session.add(Setting(key="llm_usage", value={"date": "2026-12-02", "count": 1}))
    session.commit()
    llm.script = [text_msg(TEXT)]
    _run(session_factory, NOW, llm)
    assert len(llm.calls) == 1


# --- logging --------------------------------------------------------------------------------------


def test_agent_log_has_metadata_only(
    session: Session, session_factory: sessionmaker[Session], llm: FakeAnthropic, push: FakePush
) -> None:
    _sleep_ended_today(session)
    llm.script = [
        tool_msg(
            (
                "request_health_check",
                {
                    "kind": "checkin",
                    "due_at": "2026-12-03T20:00:00+01:00",
                    "reason": "GEHEIMER-GRUND-4711",
                },
            )
        ),
        text_msg(TEXT),
    ]
    _run(session_factory, NOW, llm)
    assert log_rows(session, "morning"), "every agent step is logged"
    blob = log_blob(session)
    for secret in ("Zone-2-Training", "Zone 2", "Frühstück", "GEHEIMER-GRUND-4711", "SECRETPATH"):
        assert secret not in blob


def test_logs_do_not_contain_briefing_text_or_prompts(
    session: Session,
    session_factory: sessionmaker[Session],
    llm: FakeAnthropic,
    push: FakePush,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    _sleep_ended_today(session)
    llm.script = [text_msg(TEXT)]
    _run(session_factory, NOW, llm)
    for secret in ("Zone-2-Training", "Frühstück", "SECRETPATH", "test-anthropic-key"):
        assert secret not in caplog.text


def test_prompt_marks_write_permissions_and_uses_german_du_form(
    session: Session, session_factory: sessionmaker[Session], llm: FakeAnthropic, push: FakePush
) -> None:
    """Plan "Prompts": briefing task + hint to use the tools when a measurement/plan is missing."""
    _sleep_ended_today(session)
    llm.script = [text_msg(TEXT)]
    _run(session_factory, NOW, llm)
    text = prompt_text(llm.calls[0])
    assert "briefing" in text.lower()
    assert "Tools" in text or "Tool" in text
    assert "Heute ist 2026-12-03" in system_text(llm.calls[0])  # injected clock, not wall clock
