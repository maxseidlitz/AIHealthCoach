"""H1 (plan M8): ``scripts/restore_backup.py`` restores a backup of the ``backup`` job.

Seed -> ``job_backup`` -> change data -> restore -> state equals the backup. Also: integrity
check, pre-restore copy, atomic replacement, stale WAL files. Synthetic data only.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime
from pathlib import Path

import pytest
from sqlalchemy import Engine, delete, func, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

import scripts.restore_backup as restore_module
from app.db.base import Base
from app.db.models import Checkin, PlanItem, Sample
from app.db.session import make_engine
from scripts.restore_backup import RestoreError, check_backup, main, restore
from scripts.seed_testdata import seed
from tests.agent.helpers import call_job, local

NOW = local(2026, 12, 3, 3, 0)
TODAY = date(2026, 12, 3)


def _db_path(db_url: str) -> Path:
    database = make_url(db_url).database
    assert database is not None
    return Path(database)


def _counts(engine: Engine) -> dict[str, int]:
    with Session(engine) as s:
        return {
            name: s.scalar(select(func.count()).select_from(table)) or 0
            for name, table in Base.metadata.tables.items()
        }


@pytest.fixture
def session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)


@pytest.fixture
def seeded_backup(
    session: Session, engine: Engine, session_factory: sessionmaker[Session], db_url: str
) -> tuple[Path, dict[str, int], float]:
    seed(session, days=14, seed=7, today=TODAY)
    session.commit()
    # Counts as of the backup (the job logs itself into the live database afterwards).
    counts = _counts(engine)
    value = session.scalars(select(Sample.value).order_by(Sample.id).limit(1)).one()
    call_job("job_backup", session_factory, NOW)
    [backup] = sorted((_db_path(db_url).parent / "backups").glob("baseline-*.db"))
    return backup, counts, value


def _damage(session: Session) -> None:
    session.execute(delete(Sample))
    session.execute(delete(PlanItem))
    session.add(Checkin(at=datetime(2026, 12, 3, 12, tzinfo=NOW.tzinfo), stress=5, energy=1))
    session.commit()


def test_restore_brings_back_the_backed_up_state(
    session: Session, engine: Engine, db_url: str, seeded_backup: tuple[Path, dict[str, int], float]
) -> None:
    backup, counts, first_value = seeded_backup
    _damage(session)
    assert _counts(engine) != counts
    session.close()
    engine.dispose()

    pre = restore(backup, _db_path(db_url))

    fresh = make_engine(db_url)
    try:
        assert _counts(fresh) == counts
        with Session(fresh) as s:
            assert s.scalars(select(Sample.value).order_by(Sample.id).limit(1)).one() == first_value
    finally:
        fresh.dispose()
    assert pre is not None
    assert pre.name == "baseline.db.pre-restore" or pre.name.endswith(".pre-restore")


def test_pre_restore_copy_holds_the_replaced_state(
    session: Session, engine: Engine, db_url: str, seeded_backup: tuple[Path, dict[str, int], float]
) -> None:
    backup, counts, _ = seeded_backup
    _damage(session)
    damaged = _counts(engine)
    session.close()
    engine.dispose()

    pre = restore(backup, _db_path(db_url))

    assert pre is not None
    conn = sqlite3.connect(pre)
    try:
        assert conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert conn.execute("SELECT count(*) FROM samples").fetchone() == (damaged["samples"],)
        assert conn.execute("SELECT count(*) FROM checkins").fetchone() == (damaged["checkins"],)
    finally:
        conn.close()
    assert damaged != counts


def test_second_restore_keeps_the_first_pre_restore_copy(
    engine: Engine, db_url: str, seeded_backup: tuple[Path, dict[str, int], float]
) -> None:
    backup, _, _ = seeded_backup
    engine.dispose()
    target = _db_path(db_url)
    first = restore(backup, target)
    second = restore(backup, target)
    assert first is not None and second is not None
    assert first != second
    assert first.exists() and second.exists()


def test_restore_removes_stale_wal_and_shm_files(
    engine: Engine, db_url: str, seeded_backup: tuple[Path, dict[str, int], float]
) -> None:
    backup, counts, _ = seeded_backup
    engine.dispose()
    target = _db_path(db_url)
    wal = Path(str(target) + "-wal")
    shm = Path(str(target) + "-shm")
    wal.write_bytes(b"stale")
    shm.write_bytes(b"stale")
    restore(backup, target)
    assert not wal.exists()
    assert not shm.exists()
    fresh = make_engine(db_url)
    try:
        assert _counts(fresh) == counts
    finally:
        fresh.dispose()


def test_restore_file_is_private_and_no_temp_files_remain(
    engine: Engine, db_url: str, seeded_backup: tuple[Path, dict[str, int], float]
) -> None:
    backup, _, _ = seeded_backup
    engine.dispose()
    target = _db_path(db_url)
    restore(backup, target)
    assert target.stat().st_mode & 0o777 == 0o600
    assert [p.name for p in target.parent.iterdir() if ".restore-" in p.name] == []


def test_restore_into_a_missing_database_has_no_pre_restore_copy(
    tmp_path: Path, seeded_backup: tuple[Path, dict[str, int], float]
) -> None:
    backup, counts, _ = seeded_backup
    target = tmp_path / "new" / "baseline.db"
    assert restore(backup, target) is None
    engine = make_engine(f"sqlite:///{target}")
    try:
        assert _counts(engine) == counts
    finally:
        engine.dispose()


def test_corrupt_backup_is_refused_and_nothing_changes(
    engine: Engine, db_url: str, tmp_path: Path
) -> None:
    engine.dispose()
    target = _db_path(db_url)
    before = target.read_bytes()
    bad = tmp_path / "bad.db"
    bad.write_bytes(b"this is not a sqlite database" * 100)
    with pytest.raises(RestoreError):
        restore(bad, target)
    assert target.read_bytes() == before
    assert not Path(str(target) + ".pre-restore").exists()


def test_damaged_database_file_fails_integrity_check(
    seeded_backup: tuple[Path, dict[str, int], float], tmp_path: Path
) -> None:
    backup, _, _ = seeded_backup
    data = bytearray(backup.read_bytes())
    # Overwrite a data page in the middle (page size 4096) with garbage.
    start = (len(data) // 4096 // 2) * 4096
    data[start : start + 4096] = b"\xff" * 4096
    damaged = tmp_path / "damaged.db"
    damaged.write_bytes(bytes(data))
    with pytest.raises(RestoreError):
        check_backup(damaged)


def test_foreign_sqlite_database_is_refused(tmp_path: Path) -> None:
    other = tmp_path / "other.db"
    conn = sqlite3.connect(other)
    conn.execute("CREATE TABLE t (x INTEGER)")
    conn.commit()
    conn.close()
    with pytest.raises(RestoreError, match="not a Baseline database"):
        check_backup(other)


def test_missing_backup_is_refused(tmp_path: Path) -> None:
    with pytest.raises(RestoreError, match="not found"):
        check_backup(tmp_path / "nope.db")


def test_same_file_is_refused(engine: Engine, db_url: str) -> None:
    engine.dispose()
    target = _db_path(db_url)
    with pytest.raises(RestoreError, match="same file"):
        restore(target, target)


def test_cli_restores_and_reports_paths_only(
    session: Session,
    engine: Engine,
    db_url: str,
    seeded_backup: tuple[Path, dict[str, int], float],
    capsys: pytest.CaptureFixture[str],
) -> None:
    backup, counts, _ = seeded_backup
    _damage(session)
    session.close()
    engine.dispose()

    code = main([str(backup), "--db", str(_db_path(db_url))])

    out = capsys.readouterr()
    assert code == 0
    assert "restored" in out.out and "pre-restore" in out.out
    fresh = make_engine(db_url)
    try:
        assert _counts(fresh) == counts
    finally:
        fresh.dispose()


def test_cli_uses_database_url_by_default(
    engine: Engine, db_url: str, seeded_backup: tuple[Path, dict[str, int], float]
) -> None:
    backup, counts, _ = seeded_backup
    engine.dispose()
    assert main([str(backup)]) == 0
    fresh = make_engine(db_url)
    try:
        assert _counts(fresh) == counts
    finally:
        fresh.dispose()


def test_cli_reports_failure_with_exit_code_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = main([str(tmp_path / "missing.db"), "--db", str(tmp_path / "x.db")])
    assert code == 1
    assert "restore failed" in capsys.readouterr().err


def test_cli_rejects_non_sqlite_url(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from app.config import get_settings

    monkeypatch.setenv("DATABASE_URL", "postgresql://u@h/d")
    get_settings.cache_clear()
    assert main([str(tmp_path / "b.db")]) == 2
    assert "SQLite" in capsys.readouterr().err


def test_failed_replace_leaves_wal_files_and_database_untouched(
    engine: Engine,
    db_url: str,
    seeded_backup: tuple[Path, dict[str, int], float],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backup, _, _ = seeded_backup
    engine.dispose()
    target = _db_path(db_url)
    before = target.read_bytes()
    wal = Path(str(target) + "-wal")
    real_snapshot = restore_module._snapshot

    def snapshot_then_wal(source: Path, dest: Path) -> None:
        real_snapshot(source, dest)
        wal.write_bytes(b"live-wal")  # appears after the snapshot, before the replacement

    monkeypatch.setattr(restore_module, "_snapshot", snapshot_then_wal)

    def boom(*_a: object, **_k: object) -> None:
        raise OSError("synthetic replace failure")

    monkeypatch.setattr("scripts.restore_backup.os.replace", boom)
    with pytest.raises(OSError, match="synthetic"):
        restore(backup, target)
    assert wal.read_bytes() == b"live-wal"
    assert target.read_bytes() == before
    assert [p.name for p in target.parent.iterdir() if ".restore-" in p.name] == []
