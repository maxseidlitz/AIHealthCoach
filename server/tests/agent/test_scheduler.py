"""F7 (plan M6, brief §11): APScheduler wiring in the FastAPI lifespan.

Plan "Jobs & Zeiten" (all local Europe/Berlin): ``morning_briefing_check`` every 15 min 04:00-12:00;
``rules_hourly`` hourly 07:00-22:00 at minute 5; ``expire_checks`` hourly at minute 20;
``weekly_review`` Sunday 18:00; ``backup`` daily 03:00; ``caldav_sync`` every 15 min; ``purge_raw``
daily 03:30. ``max_instances=1``, ``coalesce``, a failing job must not stop the scheduler,
``SCHEDULER_ENABLED=false`` switches it off, start/stop happen in the lifespan.

The scheduler object is located via the garbage collector (any ``BaseScheduler`` that is running
while the app's lifespan is active), so the tests do not depend on how the app stores it. Triggers
are checked by enumerating their fire times, not by their textual representation.
Expected times are hand-derived: 2026-12-07 is a Monday, Berlin is UTC+1 there; on 2027-03-28 the
clock jumps 02:00 -> 03:00 (UTC+2 afterwards) and on 2027-10-31 03:00 -> 02:00 (UTC+1 afterwards).
"""

from __future__ import annotations

import gc
import itertools
import logging
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Any

import pytest
from apscheduler.schedulers.base import BaseScheduler
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from tests.agent.helpers import BERLIN, utc
from tests.notify.helpers import set_env

KEYWORDS = ("morning", "rules", "expire", "weekly", "backup", "caldav", "purge")
MONDAY = datetime(2026, 12, 7, tzinfo=BERLIN)


def running_schedulers() -> list[Any]:
    gc.collect()
    return [o for o in gc.get_objects() if isinstance(o, BaseScheduler) and o.running]


@contextmanager
def lifespan(monkeypatch: pytest.MonkeyPatch, enabled: bool) -> Iterator[None]:
    from app.main import app

    set_env(
        monkeypatch,
        scheduler_enabled="true" if enabled else "false",
        caldav_url="https://dav.example.invalid/",
        caldav_user="synthetic",
        caldav_password="synthetic-password",  # noqa: S106
    )
    with TestClient(app):
        yield


def label(job: Any) -> str:
    names = [str(job.id), str(job.name), str(getattr(job, "func_ref", ""))]
    func = job.func
    while func is not None:
        names.append(str(getattr(func, "__name__", "")))
        func = getattr(func, "func", None)
    return " ".join(names).lower()


def find_jobs(scheduler: Any, keyword: str) -> list[Any]:
    return [j for j in scheduler.get_jobs() if keyword in label(j)]


def find_job(scheduler: Any, keyword: str) -> Any:
    matches = find_jobs(scheduler, keyword)
    assert len(matches) == 1, (keyword, [label(j) for j in scheduler.get_jobs()])
    return matches[0]


def fire_times(job: Any, start: datetime, end: datetime) -> list[datetime]:
    trigger = job.trigger
    found: list[datetime] = []
    previous = None
    cursor = start
    while True:
        nxt = trigger.get_next_fire_time(previous, cursor)
        if nxt is None or nxt >= end:
            return found
        found.append(nxt)
        previous, cursor = nxt, nxt + timedelta(microseconds=1)


def hm(times: list[datetime]) -> list[tuple[int, int]]:
    return [(t.astimezone(BERLIN).hour, t.astimezone(BERLIN).minute) for t in times]


@pytest.fixture
def started(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    with lifespan(monkeypatch, enabled=True):
        schedulers = running_schedulers()
        assert len(schedulers) == 1, "exactly one scheduler runs while the app is up"
        yield schedulers[0]


# --- registration ---------------------------------------------------------------------------------


def test_every_job_is_registered(started: Any) -> None:
    """One job per name; the morning check may be split into several cron jobs."""
    for keyword in KEYWORDS:
        if keyword == "morning":
            assert find_jobs(started, keyword)
        else:
            find_job(started, keyword)


def test_caldav_job_is_only_registered_when_caldav_is_configured(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.main import app

    set_env(
        monkeypatch,
        scheduler_enabled="true",
        caldav_url=None,
        caldav_user=None,
        caldav_password=None,
    )
    with TestClient(app):
        (scheduler,) = running_schedulers()
        assert find_jobs(scheduler, "caldav") == []
        find_job(scheduler, "backup")  # the rest is there


def test_scheduler_runs_in_europe_berlin(started: Any) -> None:
    assert str(started.timezone) == "Europe/Berlin"
    for job in started.get_jobs():
        assert str(getattr(job.trigger, "timezone", None)) == "Europe/Berlin", label(job)


def test_all_jobs_are_single_instance_and_coalescing(started: Any) -> None:
    jobs = started.get_jobs()
    assert len(jobs) >= len(KEYWORDS)
    for job in jobs:
        assert job.max_instances == 1, label(job)
        assert job.coalesce is True, label(job)


# --- triggers -------------------------------------------------------------------------------------


def test_morning_briefing_check_every_15_minutes_from_0400_to_1200(started: Any) -> None:
    found: list[datetime] = []
    for job in find_jobs(started, "morning"):
        found += fire_times(job, MONDAY, MONDAY + timedelta(days=1))
    times = hm(sorted(found))
    # Spec change (fix round 1): catch-up window until 12:00, no separate 08:00 job.
    grid = [(h, m) for h in range(4, 12) for m in (0, 15, 30, 45)]
    assert sorted(times) == grid
    assert len(find_jobs(started, "morning")) == 1


def test_rules_hourly_runs_at_minute_5_from_07_to_22(started: Any) -> None:
    job = find_job(started, "rules")
    for day in (
        MONDAY,
        datetime(2027, 3, 28, tzinfo=BERLIN),
        datetime(2027, 10, 31, tzinfo=BERLIN),
    ):
        times = hm(fire_times(job, day, day + timedelta(days=1)))
        assert times == [(h, 5) for h in range(7, 23)], day


def test_expire_checks_hourly_at_minute_20(started: Any) -> None:
    job = find_job(started, "expire")
    times = hm(fire_times(job, MONDAY, MONDAY + timedelta(days=1)))
    assert times == [(h, 20) for h in range(24)]


def test_weekly_review_sunday_1800(started: Any) -> None:
    times = fire_times(find_job(started, "weekly"), MONDAY, MONDAY + timedelta(days=15))
    local = [t.astimezone(BERLIN) for t in times]
    assert [(t.date().isoformat(), t.hour, t.minute) for t in local] == [
        ("2026-12-13", 18, 0),
        ("2026-12-20", 18, 0),
    ]
    assert all(t.weekday() == 6 for t in local)


@pytest.mark.parametrize(("keyword", "hour", "minute"), [("backup", 3, 0), ("purge", 3, 30)])
def test_daily_jobs_fire_once_per_day_even_on_dst_days(
    started: Any, keyword: str, hour: int, minute: int
) -> None:
    job = find_job(started, keyword)
    for day in (
        MONDAY,
        datetime(2027, 3, 28, tzinfo=BERLIN),
        datetime(2027, 10, 31, tzinfo=BERLIN),
    ):
        times = fire_times(job, day, day + timedelta(days=1))
        assert hm(times) == [(hour, minute)], (keyword, day)


def test_backup_instants_follow_the_local_clock(started: Any) -> None:
    job = find_job(started, "backup")
    spring = fire_times(
        job, datetime(2027, 3, 28, tzinfo=BERLIN), datetime(2027, 3, 29, tzinfo=BERLIN)
    )
    autumn = fire_times(
        job, datetime(2027, 10, 31, tzinfo=BERLIN), datetime(2027, 11, 1, tzinfo=BERLIN)
    )
    assert [t.astimezone(utc(2000, 1, 1).tzinfo) for t in spring] == [utc(2027, 3, 28, 1, 0)]
    assert [t.astimezone(utc(2000, 1, 1).tzinfo) for t in autumn] == [utc(2027, 10, 31, 2, 0)]


def test_caldav_sync_every_15_minutes(started: Any) -> None:
    job = find_job(started, "caldav")
    # An interval trigger starts at scheduler start (now); a fixed date would turn into the past.
    first = job.trigger.start_date
    times = fire_times(job, first, first + timedelta(hours=3))
    assert len(times) >= 12
    gaps = {b - a for a, b in itertools.pairwise(times)}
    assert gaps == {timedelta(minutes=15)}


# --- lifespan -------------------------------------------------------------------------------------


def test_scheduler_stops_with_the_lifespan(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    with lifespan(monkeypatch, enabled=True):
        (scheduler,) = running_schedulers()
    assert scheduler.running is False
    assert running_schedulers() == []


@pytest.mark.parametrize("value", ["false", "False", "0"])
def test_scheduler_enabled_false_does_not_start(
    engine: Engine, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    from app.main import app

    set_env(monkeypatch, scheduler_enabled=value)
    with TestClient(app) as client:
        assert running_schedulers() == []
        assert client.get("/health").status_code == 200  # the app itself is fine


def test_default_without_env_is_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import Settings, get_settings

    monkeypatch.delenv("SCHEDULER_ENABLED", raising=False)
    get_settings.cache_clear()
    assert Settings(_env_file=None).scheduler_enabled is True


# --- fault tolerance ------------------------------------------------------------------------------


def test_a_failing_job_does_not_stop_the_scheduler(
    started: Any, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = Session.execute
    hits: list[str] = []

    def failing(self: Session, *args: Any, **kwargs: Any) -> Any:
        if threading.current_thread().name.startswith(("ThreadPoolExecutor", "asyncio")):
            hits.append("boom")
            raise RuntimeError("synthetic job failure")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Session, "execute", failing)
    job = find_job(started, "purge")  # deletes via session.execute
    started.modify_job(job.id, next_run_time=datetime.now(BERLIN))
    deadline = time.monotonic() + 10
    while not hits and time.monotonic() < deadline:
        time.sleep(0.05)
    assert hits, "the job ran and failed"
    monkeypatch.setattr(Session, "execute", original)

    assert started.running is True
    done = threading.Event()
    started.add_job(done.set, "date", run_date=datetime.now(BERLIN) + timedelta(seconds=0.3))
    assert done.wait(10), "the scheduler still executes jobs after a failure"
    assert started.running is True
    assert job.id in {j.id for j in started.get_jobs()}  # the failed job stays scheduled


def test_a_raising_job_is_logged_without_content_and_the_scheduler_survives(
    started: Any, caplog: pytest.LogCaptureFixture
) -> None:
    from apscheduler.events import EVENT_JOB_ERROR

    caplog.set_level(logging.DEBUG)
    errors = threading.Event()
    started.add_listener(lambda _event: errors.set(), EVENT_JOB_ERROR)

    def boom() -> None:
        raise RuntimeError("GEHEIMER-FEHLERTEXT-4711")

    started.add_job(boom, "date", run_date=datetime.now(BERLIN) + timedelta(seconds=0.2), id="boom")
    assert errors.wait(10), "APScheduler reported the failure"
    assert started.running is True
    done = threading.Event()
    started.add_job(done.set, "date", run_date=datetime.now(BERLIN) + timedelta(seconds=0.2))
    assert done.wait(10)
    # APScheduler's own executor logs the traceback; the app's listener must log the type only.
    ours = [r.getMessage() for r in caplog.records if r.name.startswith("app.")]
    assert any("RuntimeError" in m for m in ours)
    assert all("GEHEIMER-FEHLERTEXT-4711" not in m for m in ours)
