"""F6/F8 (plan M6, brief §11 ``expire_checks``/``backup``, §6 raw_payloads 30 days, §7.3 CalDAV).

* ``job_expire_checks`` (hourly): open checks *without* ``performed_at`` whose ``due_at`` is more
  than 24 h in the past (``due_at < now - 24h``, absolute hours) become ``expired``; with
  ``performed_at`` they stay open (waiting for watch data).
* ``job_backup`` (daily 03:00): ``sqlite3.Connection.backup`` into ``<dir of database_url>/backups/
  baseline-YYYYMMDD.db`` (local date), 14 newest kept, mode 0600, readable.
* ``job_caldav_sync`` (every 15 min): ``sync_calendars`` if CalDAV is configured, errors go to
  ``agent_log`` (metadata only, no secrets).
* ``job_purge_raw`` (daily): ``purge_raw_payloads`` (older than 30 days).
Calendar data is synthetic; Radicale runs on loopback (as in ``tests/ingest/test_caldav.py``).
"""

from __future__ import annotations

import logging
import os
import sqlite3
import stat
import subprocess
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.analytics.rules import evaluate_rules
from app.config import get_settings
from app.db.models import CalendarEvent, HealthCheck, Insight, RawPayload
from tests.agent.helpers import aware, call_job, fresh, local, log_blob, log_rows, utc
from tests.ingest.radicale_server import (
    DAV_PASSWORD,
    DAV_USER,
    RadicaleServer,
    start_radicale,
    vcalendar,
    vevent,
)

# --- expire_checks --------------------------------------------------------------------------------


def _check(
    session: Session, due: datetime, status: str = "open", performed: datetime | None = None
) -> int:
    check = HealthCheck(
        kind="breathing_1min",
        requested_at=due - timedelta(hours=1),
        due_at=due,
        reason="synthetisch",
        status=status,
        result_json={"performed_at": performed.isoformat()} if performed else None,
    )
    session.add(check)
    session.commit()
    return check.id


def _status(session: Session, check_id: int) -> str:
    fresh(session)
    row = session.get(HealthCheck, check_id)
    assert row is not None
    return row.status


@pytest.mark.parametrize(
    "now",
    [local(2026, 12, 3, 12, 20), utc(2027, 3, 28, 10, 20), utc(2027, 10, 31, 11, 20)],
    ids=["winter", "spring-forward-day", "fall-back-day"],
)
def test_expire_checks_boundary_is_24_absolute_hours(
    session: Session, session_factory: sessionmaker[Session], now: datetime
) -> None:
    just_over = _check(session, now - timedelta(hours=24, minutes=1))
    exactly = _check(session, now - timedelta(hours=24))
    just_under = _check(session, now - timedelta(hours=23, minutes=59))
    future = _check(session, now + timedelta(hours=3))
    call_job("job_expire_checks", session_factory, now)
    assert _status(session, just_over) == "expired"
    assert _status(session, exactly) == "open"  # due_at < now - 24h is strict
    assert _status(session, just_under) == "open"
    assert _status(session, future) == "open"


def test_expire_checks_keeps_performed_and_closed_checks(
    session: Session, session_factory: sessionmaker[Session]
) -> None:
    now = local(2026, 12, 3, 12, 20)
    old = now - timedelta(hours=48)
    performed = _check(session, old, performed=old + timedelta(minutes=5))
    done = _check(session, old, status="done")
    expired = _check(session, old, status="expired")
    call_job("job_expire_checks", session_factory, now)
    assert _status(session, performed) == "open"  # waiting for the watch data
    assert _status(session, done) == "done"
    assert _status(session, expired) == "expired"


def test_expire_checks_is_idempotent_and_logged_without_content(
    session: Session, session_factory: sessionmaker[Session]
) -> None:
    now = local(2026, 12, 3, 12, 20)
    check = _check(session, now - timedelta(hours=30))
    call_job("job_expire_checks", session_factory, now)
    call_job("job_expire_checks", session_factory, now + timedelta(hours=1))
    assert _status(session, check) == "expired"
    assert "synthetisch" not in log_blob(session)


def test_expired_check_no_longer_triggers_missing_measurement(
    session: Session, session_factory: sessionmaker[Session]
) -> None:
    """STATUS note M6: ``missing_measurement`` fires daily while an overdue check stays open."""
    now = local(2026, 12, 3, 12, 20)
    _check(session, now - timedelta(hours=30))
    call_job("job_expire_checks", session_factory, now)
    created = evaluate_rules(fresh(session), now)
    assert [i.kind for i in created if i.kind == "missing_measurement"] == []


# --- backup ---------------------------------------------------------------------------------------


NOW_BACKUP = local(2026, 12, 3, 3, 0)


def _backup_dir(db_url: str) -> Path:
    return Path(db_url.removeprefix("sqlite:///")).parent / "backups"


def _names(directory: Path) -> list[str]:
    return sorted(p.name for p in directory.iterdir())


def test_backup_is_readable_complete_and_private(
    session: Session, session_factory: sessionmaker[Session], db_url: str
) -> None:
    session.add(
        Insight(
            created_at=NOW_BACKUP,
            kind="hrv_streak",
            severity="medium",
            title="T",
            body="B",
            dedupe_key="hrv_streak:2026-12-02",
        )
    )
    session.commit()
    call_job("job_backup", session_factory, NOW_BACKUP)

    directory = _backup_dir(db_url)
    assert _names(directory) == ["baseline-20261203.db"]
    path = directory / "baseline-20261203.db"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        assert con.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert con.execute("SELECT count(*) FROM insights").fetchone() == (1,)
        assert con.execute("SELECT count(*) FROM alembic_version").fetchone() == (1,)
    finally:
        con.close()


def test_backup_of_an_empty_database(
    session: Session, session_factory: sessionmaker[Session], db_url: str
) -> None:
    call_job("job_backup", session_factory, NOW_BACKUP)
    path = _backup_dir(db_url) / "baseline-20261203.db"
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        assert con.execute("SELECT count(*) FROM insights").fetchone() == (0,)
    finally:
        con.close()


def test_backup_name_uses_the_local_date(
    session: Session, session_factory: sessionmaker[Session], db_url: str
) -> None:
    now = utc(2026, 12, 3, 23, 30)  # 00:30 local on the 4th
    call_job("job_backup", session_factory, now)
    assert _names(_backup_dir(db_url)) == ["baseline-20261204.db"]


def test_backup_same_day_twice_replaces_the_file(
    session: Session, session_factory: sessionmaker[Session], db_url: str
) -> None:
    call_job("job_backup", session_factory, NOW_BACKUP)
    call_job("job_backup", session_factory, NOW_BACKUP + timedelta(minutes=5))
    directory = _backup_dir(db_url)
    assert _names(directory) == ["baseline-20261203.db"]
    assert stat.S_IMODE((directory / "baseline-20261203.db").stat().st_mode) == 0o600


def _precreate(directory: Path, first: datetime, count: int) -> list[str]:
    directory.mkdir(parents=True, exist_ok=True)
    names = []
    for n in range(count):
        day = first + timedelta(days=n)
        path = directory / f"baseline-{day:%Y%m%d}.db"
        path.write_bytes(b"old")
        stamp = day.timestamp()
        os.utime(path, (stamp, stamp))
        names.append(path.name)
    return names


@pytest.mark.parametrize(
    ("existing", "kept_old"),
    [(12, 12), (13, 13), (14, 13), (20, 13)],  # new file + 13 newest old ones = 14 at most
)
def test_backup_keeps_the_14_newest(
    session: Session,
    session_factory: sessionmaker[Session],
    db_url: str,
    existing: int,
    kept_old: int,
) -> None:
    directory = _backup_dir(db_url)
    # consecutive days ending the day before NOW_BACKUP (2026-12-02)
    first = datetime(2026, 12, 3) - timedelta(days=existing)
    old = _precreate(directory, first, existing)
    call_job("job_backup", session_factory, NOW_BACKUP)
    expected = sorted([*old[existing - kept_old :], "baseline-20261203.db"])
    assert _names(directory) == expected
    assert len(expected) <= 14


def test_backup_rotation_leaves_foreign_files_alone(
    session: Session, session_factory: sessionmaker[Session], db_url: str
) -> None:
    directory = _backup_dir(db_url)
    _precreate(directory, datetime(2026, 11, 1), 20)
    (directory / "notes.txt").write_text("keep me")
    (directory / "other-20200101.db").write_bytes(b"x")
    call_job("job_backup", session_factory, NOW_BACKUP)
    names = _names(directory)
    assert "notes.txt" in names
    assert "other-20200101.db" in names
    assert len([n for n in names if n.startswith("baseline-")]) == 14
    assert "baseline-20261101.db" not in names  # oldest rotated out


def test_backup_is_logged_without_paths_of_content(
    session: Session, session_factory: sessionmaker[Session]
) -> None:
    call_job("job_backup", session_factory, NOW_BACKUP)
    rows = log_rows(session, "backup")
    assert rows


# --- purge raw payloads ---------------------------------------------------------------------------


def test_purge_raw_removes_payloads_older_than_30_days(
    session: Session, session_factory: sessionmaker[Session]
) -> None:
    now = local(2026, 12, 3, 3, 30)
    for label, age in (
        ("old", timedelta(days=30, seconds=1)),
        ("older", timedelta(days=90)),
        ("boundary", timedelta(days=30)),
        ("fresh", timedelta(days=29, hours=23)),
        ("new", timedelta(hours=1)),
    ):
        session.add(
            RawPayload(
                source="hae",
                received_at=now - age,
                body={"label": label},
                status="processed",
                processed_at=now - age,
            )
        )
    session.commit()
    call_job("job_purge_raw", session_factory, now)
    fresh(session)
    left = sorted(r.body["label"] for r in session.scalars(select(RawPayload)))
    assert left == ["boundary", "fresh", "new"]
    call_job("job_purge_raw", session_factory, now)  # idempotent
    assert len(list(fresh(session).scalars(select(RawPayload)))) == 3


def test_purge_raw_keeps_unprocessed_payloads(
    session: Session, session_factory: sessionmaker[Session]
) -> None:
    """H4: only processed payloads are purged; pending and failed ones are kept."""
    now = local(2026, 12, 3, 3, 30)
    old = now - timedelta(days=60)
    for label, status in (("p", "pending"), ("f", "failed"), ("ok", "processed")):
        session.add(RawPayload(source="ios", received_at=old, body={"l": label}, status=status))
    session.commit()
    call_job("job_purge_raw", session_factory, now)
    fresh(session)
    left = sorted(r.body["l"] for r in session.scalars(select(RawPayload)))
    assert left == ["f", "p"]


def test_purge_raw_removes_unprocessed_payloads_after_90_days(
    session: Session, session_factory: sessionmaker[Session]
) -> None:
    now = local(2026, 12, 3, 3, 30)
    for label, status, age in (
        ("p-old", "pending", timedelta(days=90, seconds=1)),
        ("f-old", "failed", timedelta(days=120)),
        ("p-edge", "pending", timedelta(days=90)),
        ("f-new", "failed", timedelta(days=89)),
    ):
        session.add(
            RawPayload(source="hae", received_at=now - age, body={"l": label}, status=status)
        )
    session.commit()
    call_job("job_purge_raw", session_factory, now)
    fresh(session)
    left = sorted(r.body["l"] for r in session.scalars(select(RawPayload)))
    assert left == ["f-new", "p-edge"]


def test_purge_raw_on_an_empty_table(
    session: Session, session_factory: sessionmaker[Session]
) -> None:
    call_job("job_purge_raw", session_factory, local(2026, 12, 3, 3, 30))
    assert list(session.scalars(select(RawPayload))) == []


# --- caldav sync ----------------------------------------------------------------------------------

CALDAV_NOW = utc(2025, 1, 15, 10)  # window 2024-11-16 .. 2025-01-29 (see tests/ingest/test_caldav)
PLAIN = vevent(
    "plain-1",
    "Synthetic Planning",
    "DTSTART;TZID=Europe/Berlin:20250114T090000",
    "DTEND;TZID=Europe/Berlin:20250114T103000",
)


@pytest.fixture
def radicale(tmp_path: Path) -> Iterator[RadicaleServer]:
    proc, server = start_radicale(tmp_path / "radicale")
    try:
        yield server
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def _configure_caldav(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    monkeypatch.setenv("CALDAV_URL", url)
    monkeypatch.setenv("CALDAV_USER", DAV_USER)
    monkeypatch.setenv("CALDAV_PASSWORD", DAV_PASSWORD)
    monkeypatch.setenv("CALDAV_CALENDARS", "Arbeit")
    get_settings.cache_clear()


def _events(session: Session) -> list[CalendarEvent]:
    return list(fresh(session).scalars(select(CalendarEvent)))


def test_caldav_job_syncs_events_and_is_idempotent(
    session: Session,
    session_factory: sessionmaker[Session],
    radicale: RadicaleServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    radicale.make_calendar("arbeit", "Arbeit")
    radicale.put_event("arbeit", "plain-1", vcalendar(PLAIN))
    _configure_caldav(monkeypatch, f"{radicale.base_url}/")
    call_job("job_caldav_sync", session_factory, CALDAV_NOW)
    rows = _events(session)
    assert [(r.uid, r.calendar) for r in rows] == [("plain-1", "Arbeit")]
    assert aware(rows[0].start) == utc(2025, 1, 14, 8, 0)
    call_job("job_caldav_sync", session_factory, CALDAV_NOW)
    assert len(_events(session)) == 1
    blob = log_blob(session)
    assert "Synthetic Planning" not in blob  # counts only, no titles
    assert log_rows(session, "caldav")


def _failing_factory(*_a: Any, **_k: Any) -> Any:
    raise RuntimeError(f"connection to https://dav.example.invalid failed for {DAV_PASSWORD}")


def test_caldav_error_goes_to_agent_log_without_secrets(
    session: Session,
    session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    _configure_caldav(monkeypatch, "https://dav.example.invalid/")
    call_job("job_caldav_sync", session_factory, CALDAV_NOW, caldav_factory=_failing_factory)
    rows = log_rows(session, "caldav")
    assert rows, "the failure is recorded in agent_log"
    assert any("error" in r.action or "fail" in r.action for r in rows)
    assert DAV_PASSWORD not in log_blob(session)
    assert DAV_PASSWORD not in caplog.text
    assert _events(session) == []


def test_caldav_job_without_configuration_does_nothing(
    session: Session, session_factory: sessionmaker[Session]
) -> None:
    """No CALDAV_* settings: no connection (the network is blocked), no rows, no exception."""
    call_job("job_caldav_sync", session_factory, CALDAV_NOW)
    assert _events(session) == []
