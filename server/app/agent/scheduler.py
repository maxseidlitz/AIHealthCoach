"""APScheduler wiring (ADR 0005, docs/loop/m6-plan.md F7).

APScheduler 3.11 (``apscheduler==3.11.3``, not the 4.x alpha): ``BackgroundScheduler`` runs jobs
in a thread pool; ``CronTrigger(..., timezone=...)`` fires in local time (DST-correct);
``max_instances=1`` and ``coalesce=True`` per job; listener events ``EVENT_JOB_ERROR`` /
``EVENT_JOB_MISSED``. https://apscheduler.readthedocs.io/en/3.x/userguide.html
Jobs are registered at start, there is no persistent job store (state lives in the database).
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from apscheduler.events import EVENT_JOB_ERROR, EVENT_JOB_MISSED, JobEvent
from apscheduler.executors.pool import ThreadPoolExecutor
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.base import BaseTrigger
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from app.agent import jobs
from app.agent.jobs import ClientFactory, SessionFactory
from app.config import Settings, get_settings

logger = logging.getLogger(__name__)

MISFIRE_GRACE_SECONDS = 600
MAX_WORKERS = 3
Clock = Callable[[], datetime]


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _on_event(event: JobEvent) -> None:
    # Exception type only: tracebacks/messages could contain data.
    if event.code == EVENT_JOB_MISSED:
        logger.warning("scheduler: job %s missed its run time", event.job_id)
        return
    exc = getattr(event, "exception", None)
    logger.error("scheduler: job %s failed (%s)", event.job_id, type(exc).__name__)


SHUTDOWN_TIMEOUT_SECONDS = 30.0


def stop_scheduler(
    scheduler: BackgroundScheduler, timeout: float = SHUTDOWN_TIMEOUT_SECONDS
) -> bool:
    """Stop the scheduler and give running jobs up to ``timeout`` s to finish (ADR 0005).

    ``shutdown(wait=True)`` could block as long as a 180 s agent task; it runs in a helper thread
    that is joined with a timeout. Returns False if jobs were still running afterwards (they are
    abandoned: a job's failure only ends up in ``agent_log`` as an error).
    """
    stopper = threading.Thread(target=scheduler.shutdown, kwargs={"wait": True}, daemon=True)
    stopper.start()
    stopper.join(timeout)
    if stopper.is_alive():
        logger.warning("scheduler: jobs still running after %.0f s, shutting down anyway", timeout)
        return False
    return True


def build_scheduler(
    session_factory: SessionFactory,
    client_factory: ClientFactory,
    settings: Settings | None = None,
    clock: Clock = _utcnow,
) -> BackgroundScheduler:
    """Create (not start) the scheduler with all agent jobs registered."""
    cfg = settings or get_settings()
    scheduler = BackgroundScheduler(
        timezone=cfg.timezone, executors={"default": ThreadPoolExecutor(MAX_WORKERS)}
    )

    def add(func: Callable[..., Any], job_id: str, trigger: BaseTrigger, *args: Any) -> None:
        scheduler.add_job(
            func,
            trigger,
            args=args,
            id=job_id,
            name=job_id,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=MISFIRE_GRACE_SECONDS,
            replace_existing=True,
        )

    def cron(**fields: Any) -> CronTrigger:
        return CronTrigger(timezone=cfg.timezone, **fields)

    def morning() -> None:
        jobs.job_morning_briefing(session_factory, clock(), client_factory, model=cfg.coach_model)

    def rules() -> None:
        jobs.job_rules_hourly(session_factory, clock(), client_factory, model=cfg.cheap_model)

    def weekly() -> None:
        jobs.job_weekly_review(session_factory, clock(), client_factory, model=cfg.coach_model)

    def expire() -> None:
        jobs.job_expire_checks(session_factory, clock())

    def backup() -> None:
        jobs.job_backup(session_factory, clock(), database_url=cfg.database_url)

    def caldav() -> None:
        jobs.job_caldav_sync(session_factory, clock())

    def purge() -> None:
        jobs.job_purge_raw(session_factory, clock())

    # Briefing check every 15 min 04:00-11:45 (idempotent via ``already_done``): it waits for sleep
    # data until 08:00, runs without it afterwards, and catches up runs missed by a restart.
    add(morning, "morning_briefing", cron(hour="4-11", minute="*/15"))
    add(rules, "rules_hourly", cron(hour="7-22", minute=5))
    add(expire, "expire_checks", cron(minute=20))
    add(weekly, "weekly_review", cron(day_of_week="sun", hour=18, minute=0))
    add(backup, "backup", cron(hour=3, minute=0))
    add(purge, "purge_raw", cron(hour=3, minute=30))
    if cfg.caldav_url and cfg.caldav_user and cfg.caldav_password is not None:
        add(caldav, "caldav_sync", IntervalTrigger(minutes=15, timezone=cfg.timezone))
    scheduler.add_listener(_on_event, EVENT_JOB_ERROR | EVENT_JOB_MISSED)
    return scheduler
