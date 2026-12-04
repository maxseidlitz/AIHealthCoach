"""Agent jobs as pure functions (brief §11, docs/loop/m6-plan.md).

Every job takes ``session_factory`` and ``now`` (and, for LLM jobs, ``client_factory``), so
tests inject time and a fake client; the scheduler only calls them thinly. Each run writes one
``agent_log`` row (``job``, ``action``, JSON ``detail`` with counts/flags only - never briefing,
chat or insight text and never health values). An exception inside a job is logged (exception
type only) and recorded as ``action="error"``; it never propagates.

Quiet hours: LLM-free work (rules, insights, briefing) happens anyway; only pushes are held back.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from typing import Any

import anthropic
from sqlalchemy import func, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.agent.prompts import (
    BRIEFING_TASK,
    BRIEFING_USER,
    FOLLOWUP_TASK,
    WEEKLY_TASK,
    WEEKLY_USER,
    followup_user,
)
from app.agent.runner import JOB_WRITE_TOOLS, AgentError, LimitReached, run_agent_task
from app.analytics.rules import evaluate_rules
from app.analytics.timeutil import day_bounds
from app.api.common import iso_z
from app.api.health_checks import expire_checks
from app.coach import routes as coach_routes
from app.coach.service import calls_today, daily_limit
from app.config import get_settings
from app.db.models import AgentLog, ChatMessage, HealthCheck, Insight, SleepSession
from app.ingest.caldav_sync import default_client_factory, sync_calendars
from app.ingest.hae import purge_raw_payloads
from app.notify.dispatch import send_notification
from app.notify.quiet import is_quiet
from app.tools._common import today_of, tz
from app.tools.settings import get_setting, set_setting

logger = logging.getLogger(__name__)

SessionFactory = Callable[[], Session]
ClientFactory = Callable[[], anthropic.Anthropic | None]

MORNING_EARLIEST = time(4, 0)
MORNING_FORCE_HOUR = 8
FOLLOWUP_MIN_SEVERITIES = ("medium", "high")
FOLLOWUP_MAX_AGE = timedelta(hours=24)
FOLLOWUP_COOLDOWN = timedelta(hours=6)
CHECK_EXPIRY = timedelta(hours=24)
BACKUP_KEEP = 14
BACKUP_PATTERN = "baseline-????????.db"
MAX_ERRORS_PER_DAY = 2  # failed LLM attempts per job (and rule) and local day
AGENT_CHAT_RESERVE = 20  # daily LLM calls kept free for the chat
QUIET_ACTIONS = frozenset({"waiting", "already_done", "noop"})  # not written to agent_log

JOB_MORNING = "morning_briefing"
JOB_RULES = "rules_hourly"
JOB_FOLLOWUP = "insight_followup"
JOB_WEEKLY = "weekly_review"
JOB_EXPIRE = "expire_checks"
JOB_BACKUP = "backup"
JOB_CALDAV = "caldav_sync"
JOB_PURGE = "purge_raw"

Outcome = tuple[str, dict[str, Any]]


def log_agent(
    session: Session, job: str, action: str, now: datetime, detail: dict[str, Any] | None = None
) -> None:
    """Append one ``agent_log`` row (metadata only) and commit."""
    session.add(
        AgentLog(
            at=now,
            job=job,
            action=action,
            detail=json.dumps(detail, sort_keys=True) if detail else None,
        )
    )
    session.commit()


def _run(
    session_factory: SessionFactory,
    job: str,
    now: datetime,
    body: Callable[[Session], Outcome],
) -> str:
    """Run ``body`` in its own session, log the outcome, swallow errors. Returns the action."""
    action = "error"
    detail: dict[str, Any] = {}
    session = session_factory()
    try:
        try:
            action, detail = body(session)
        except Exception as exc:
            session.rollback()
            logger.error("agent: job %s failed (%s)", job, type(exc).__name__)
            detail = {"error": type(exc).__name__}
        try:
            # Idle runs would crowd real events out of the (12-row) data view.
            if action not in QUIET_ACTIONS:
                log_agent(session, job, action, now, detail)
        except Exception as exc:
            session.rollback()
            logger.error("agent: job %s could not write agent_log (%s)", job, type(exc).__name__)
    finally:
        session.close()
    return action


@contextmanager
def _coach_lock() -> Iterator[bool]:
    """The process-wide coach lock (chat, briefing and jobs share the call counter)."""
    got = coach_routes.try_acquire_chat()
    try:
        yield got
    finally:
        if got:
            coach_routes.release_chat()


def _chat_reserve_hit(session: Session, now: datetime) -> bool:
    """True if agent jobs must leave the remaining daily calls to the chat."""
    limit = daily_limit(session)
    reserve = AGENT_CHAT_RESERVE if limit > AGENT_CHAT_RESERVE else limit // 2
    return calls_today(session, now) >= limit - reserve


def _errors_today(session: Session, job: str, now: datetime, rule: str | None = None) -> int:
    """Failed LLM attempts (``AgentError``) of ``job`` (and ``rule``) on the local day."""
    start, end = day_bounds(now.astimezone(tz()).date(), tz())
    rows = session.scalars(
        select(AgentLog.detail).where(
            AgentLog.job == job,
            AgentLog.action == "error",
            AgentLog.at >= start,
            AgentLog.at < end,
        )
    ).all()
    count = 0
    for raw in rows:
        try:
            data = json.loads(raw) if raw else {}
        except ValueError:
            continue
        if not isinstance(data, dict) or data.get("error") != "AgentError":
            continue
        if rule is None or data.get("rule") == rule:
            count += 1
    return count


def first_sentence(text: str) -> str:
    """First sentence of the first non-empty line (for push bodies)."""
    for line in text.splitlines():
        line = line.strip()
        if line:
            return re.split(r"(?<=[.!?])\s+", line, maxsplit=1)[0]
    return ""


def _push(
    session: Session, *, title: str, body: str, url: str, now: datetime, kind: str
) -> dict[str, Any]:
    """Send a notification; a failure is logged (type only) and reported in the detail."""
    try:
        result = send_notification(session, title=title, body=body, url=url, now=now, kind=kind)
    except Exception as exc:
        session.rollback()
        logger.error("agent: push %s failed (%s)", kind, type(exc).__name__)
        return {"push": "error"}
    return {
        "push_webpush": result.sent_webpush,
        "push_ntfy": result.sent_ntfy,
        "push_suppressed_quiet": result.suppressed_quiet,
    }


def _has_brief_today(session: Session, now: datetime) -> bool:
    stored = get_setting(session, "brief", None)
    return isinstance(stored, dict) and stored.get("date") == today_of(now).isoformat()


def _sleep_since_morning(session: Session, now: datetime) -> bool:
    zone = tz()
    local_now = now.astimezone(zone)
    earliest = datetime.combine(local_now.date(), MORNING_EARLIEST, tzinfo=zone)
    found = session.scalar(
        select(func.count())
        .select_from(SleepSession)
        .where(SleepSession.end >= earliest, SleepSession.end <= now)
    )
    return bool(found)


def job_morning_briefing(
    session_factory: SessionFactory,
    now: datetime,
    client_factory: ClientFactory,
    *,
    model: str | None = None,
) -> str:
    """Morning briefing once per local day (see m6-plan.md F1). Returns the logged action."""

    def body(session: Session) -> Outcome:
        local_now = now.astimezone(tz())
        if local_now.time() < MORNING_EARLIEST:
            return "waiting", {"reason": "too_early"}
        if _has_brief_today(session, now):
            return "already_done", {}
        if local_now.hour < MORNING_FORCE_HOUR and not _sleep_since_morning(session, now):
            return "waiting", {"reason": "no_sleep_data"}
        if _errors_today(session, JOB_MORNING, now) >= MAX_ERRORS_PER_DAY:
            return "skipped", {"reason": "error_cooldown"}
        client = client_factory()
        if client is None:
            return "skipped", {"reason": "no_key"}
        if _chat_reserve_hit(session, now):
            return "skipped", {"reason": "chat_reserve"}
        with _coach_lock() as got:
            if not got:
                return "skipped", {"reason": "busy"}
            try:
                text = run_agent_task(
                    session,
                    client,
                    write_tools=JOB_WRITE_TOOLS,
                    task=BRIEFING_TASK,
                    user_prompt=BRIEFING_USER,
                    model=model or get_settings().coach_model,
                    allow_writes=True,
                    now=now,
                )
            except LimitReached:
                return "skipped", {"reason": "limit"}
            except AgentError:
                return "error", {"error": "AgentError"}
        set_setting(
            session,
            "brief",
            {"date": today_of(now).isoformat(), "text": text, "created_at": iso_z(now)},
        )
        session.commit()
        detail: dict[str, Any] = {"chars": len(text)}
        detail.update(
            _push(
                session,
                title="Guten Morgen",
                body=first_sentence(text),
                url="/#heute",
                now=now,
                kind="morning_briefing",
            )
        )
        return "done", detail

    return _run(session_factory, JOB_MORNING, now, body)


def _rule_of(dedupe_key: str) -> str:
    return dedupe_key.split(":", 1)[0]


def _recent_followup_rules(session: Session, now: datetime) -> set[str]:
    """Rules with a follow-up inside the cooldown (from ``agent_log``)."""
    rows = session.scalars(
        select(AgentLog.detail).where(
            AgentLog.job == JOB_FOLLOWUP,
            AgentLog.action == "sent",
            AgentLog.at > now - FOLLOWUP_COOLDOWN,
        )
    ).all()
    rules: set[str] = set()
    for raw in rows:
        try:
            data = json.loads(raw) if raw else {}
        except ValueError:
            continue
        rule = data.get("rule") if isinstance(data, dict) else None
        if isinstance(rule, str):
            rules.add(rule)
    return rules


def job_insight_followup(
    session_factory: SessionFactory,
    now: datetime,
    client_factory: ClientFactory,
    *,
    model: str | None = None,
) -> str:
    """Deliver undelivered insights >= medium as chat message + push (m6-plan.md F2)."""

    def body(session: Session) -> Outcome:
        if is_quiet(session, now):
            return "skipped", {"reason": "quiet_hours"}
        candidates = session.scalars(
            select(Insight)
            .where(
                Insight.delivered_at.is_(None),
                Insight.severity.in_(FOLLOWUP_MIN_SEVERITIES),
                Insight.created_at > now - FOLLOWUP_MAX_AGE,
            )
            .order_by(Insight.created_at, Insight.id)
        ).all()
        if not candidates:
            return "noop", {"candidates": 0}
        cooling = _recent_followup_rules(session, now)
        client = client_factory()
        # Without a key or inside the chat reserve the plain insight title is pushed.
        llm_ok = client is not None and not _chat_reserve_hit(session, now)
        sent = direct = cooldown = errors = suppressed = err_cooldown = 0
        for insight in candidates:
            rule = _rule_of(insight.dedupe_key)
            if rule in cooling:
                cooldown += 1
                continue
            text: str | None = None
            if client is not None and llm_ok:
                if _errors_today(session, JOB_FOLLOWUP, now, rule) >= MAX_ERRORS_PER_DAY:
                    err_cooldown += 1
                    continue
                with _coach_lock() as got:
                    if got:
                        try:
                            text = run_agent_task(
                                session,
                                client,
                                task=FOLLOWUP_TASK,
                                user_prompt=followup_user(insight.title, insight.body),
                                model=model or get_settings().cheap_model,
                                allow_writes=False,
                                now=now,
                                max_rounds=2,
                            )
                        except LimitReached:
                            llm_ok = False  # fall back to the plain insight title
                        except AgentError:
                            errors += 1
                            log_agent(
                                session,
                                JOB_FOLLOWUP,
                                "error",
                                now,
                                {"error": "AgentError", "rule": rule},
                            )
                            continue
                    else:
                        errors += 1
                        continue
            kind = f"insight_{rule}"
            if text is not None:
                push = _push(
                    session,
                    title=insight.title,
                    body=first_sentence(text) or text,
                    url="/#coach",
                    now=now,
                    kind=kind,
                )
            else:
                push = _push(
                    session, title="Baseline", body=insight.title, url="/#coach", now=now, kind=kind
                )
            if push.get("push_suppressed_quiet") or push.get("push") == "error":
                suppressed += 1  # stays undelivered; the next run after quiet hours retries
                continue
            if text is not None:
                session.add(ChatMessage(role="assistant", content=text, created_at=now))
            insight.delivered_at = now
            session.commit()
            log_agent(
                session,
                JOB_FOLLOWUP,
                "sent",
                now,
                {"rule": rule, "mode": "llm" if text is not None else "direct"},
            )
            cooling.add(rule)
            sent += 1
            direct += text is None
        return "done", {
            "candidates": len(candidates),
            "sent": sent,
            "direct": direct,
            "cooldown": cooldown,
            "errors": errors,
            "error_cooldown": err_cooldown,
            "held": suppressed,
        }

    return _run(session_factory, JOB_FOLLOWUP, now, body)


def job_rules_hourly(
    session_factory: SessionFactory,
    now: datetime,
    client_factory: ClientFactory,
    *,
    model: str | None = None,
) -> str:
    """Evaluate the rules (new insights), then run the follow-up job."""

    def body(session: Session) -> Outcome:
        created = evaluate_rules(session, now)
        session.commit()
        return "done", {"insights_created": len(created)}

    action = _run(session_factory, JOB_RULES, now, body)
    job_insight_followup(session_factory, now, client_factory, model=model)
    return action


def job_weekly_review(
    session_factory: SessionFactory,
    now: datetime,
    client_factory: ClientFactory,
    *,
    model: str | None = None,
) -> str:
    """Weekly review (chat message + push) and plan for the next week (m6-plan.md F5)."""

    def body(session: Session) -> Outcome:
        if _errors_today(session, JOB_WEEKLY, now) >= MAX_ERRORS_PER_DAY:
            return "skipped", {"reason": "error_cooldown"}
        client = client_factory()
        if client is None:
            return "skipped", {"reason": "no_key"}
        if _chat_reserve_hit(session, now):
            return "skipped", {"reason": "chat_reserve"}
        with _coach_lock() as got:
            if not got:
                return "skipped", {"reason": "busy"}
            try:
                text = run_agent_task(
                    session,
                    client,
                    write_tools=JOB_WRITE_TOOLS,
                    task=WEEKLY_TASK,
                    user_prompt=WEEKLY_USER,
                    model=model or get_settings().coach_model,
                    allow_writes=True,
                    now=now,
                    max_rounds=6,
                )
            except LimitReached:
                return "skipped", {"reason": "limit"}
            except AgentError:
                return "error", {"error": "AgentError"}
        session.add(ChatMessage(role="assistant", content=text, created_at=now))
        session.commit()
        detail: dict[str, Any] = {"chars": len(text)}
        detail.update(
            _push(
                session,
                title="Wochenrückblick",
                body=first_sentence(text),
                url="/#coach",
                now=now,
                kind="weekly_review",
            )
        )
        return "done", detail

    return _run(session_factory, JOB_WEEKLY, now, body)


def job_expire_checks(session_factory: SessionFactory, now: datetime) -> str:
    """Expire open checks due > 24 h ago that were never performed (m6-plan.md F6)."""

    def count_open(session: Session) -> int:
        return int(
            session.scalar(
                select(func.count()).select_from(HealthCheck).where(HealthCheck.status == "open")
            )
            or 0
        )

    def body(session: Session) -> Outcome:
        before = count_open(session)
        expire_checks(session, now - CHECK_EXPIRY)
        return "done", {"expired": before - count_open(session)}

    return _run(session_factory, JOB_EXPIRE, now, body)


def backup_dir(database_url: str) -> Path | None:
    """``backups/`` next to the SQLite file, or None for non-file databases."""
    url = make_url(database_url)
    if url.get_backend_name() != "sqlite" or not url.database or url.database == ":memory:":
        return None
    return Path(url.database).resolve().parent / "backups"


def job_backup(
    session_factory: SessionFactory,
    now: datetime,
    *,
    database_url: str | None = None,
    keep: int = BACKUP_KEEP,
) -> str:
    """Consistent SQLite copy to ``backups/baseline-YYYYMMDD.db`` (0600), keep ``keep`` files.

    ``sqlite3.Connection.backup``: https://docs.python.org/3/library/sqlite3.html#sqlite3.Connection.backup
    """

    def body(_session: Session) -> Outcome:
        url = database_url or get_settings().database_url
        target_dir = backup_dir(url)
        if target_dir is None:
            return "skipped", {"reason": "not_sqlite_file"}
        source = make_url(url).database
        if source is None:  # pragma: no cover - backup_dir returned a directory
            return "skipped", {"reason": "not_sqlite_file"}
        target_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        stamp = now.astimezone(tz()).strftime("%Y%m%d")
        final = target_dir / f"baseline-{stamp}.db"
        tmp = target_dir / f".baseline-{stamp}.db.tmp"
        tmp.unlink(missing_ok=True)
        os.close(os.open(tmp, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600))
        src = sqlite3.connect(Path(source).resolve().as_uri() + "?mode=ro", uri=True)
        dst = sqlite3.connect(tmp)
        try:
            src.backup(dst)
            check = dst.execute("PRAGMA quick_check").fetchone()
        finally:
            dst.close()
            src.close()
        if check is None or check[0] != "ok":
            tmp.unlink(missing_ok=True)
            raise RuntimeError("backup verification failed")
        os.replace(tmp, final)
        final.chmod(0o600)
        files = sorted(target_dir.glob(BACKUP_PATTERN))
        removed = 0
        for old in files[: max(len(files) - keep, 0)]:
            old.unlink(missing_ok=True)
            removed += 1
        return "done", {"kept": len(files) - removed, "removed": removed}

    return _run(session_factory, JOB_BACKUP, now, body)


def job_caldav_sync(
    session_factory: SessionFactory,
    now: datetime,
    caldav_factory: Callable[[], Any] = default_client_factory,
) -> str:
    """CalDAV sync; failures end up in ``agent_log`` (type only) (m6-plan.md F6)."""

    def body(session: Session) -> Outcome:
        result = sync_calendars(session, caldav_factory, now)
        session.commit()
        return "done", {
            "calendars": result.calendars,
            "fetched": result.fetched,
            "inserted": result.inserted,
            "updated": result.updated,
            "deleted": result.deleted,
        }

    return _run(session_factory, JOB_CALDAV, now, body)


def job_purge_raw(session_factory: SessionFactory, now: datetime) -> str:
    """Delete raw payloads past retention (m6-plan.md F6)."""

    def body(session: Session) -> Outcome:
        deleted = purge_raw_payloads(session, now)
        session.commit()
        return "done", {"deleted": deleted}

    return _run(session_factory, JOB_PURGE, now, body)


def utcnow() -> datetime:
    return datetime.now(UTC)
