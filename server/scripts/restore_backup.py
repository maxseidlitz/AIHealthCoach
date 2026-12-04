"""Restore the SQLite database from a backup made by the ``backup`` job (docs/setup-backup.md).

Usage (from ``server/``, with the API container **stopped**)::

    python -m scripts.restore_backup /data/backups/baseline-20261204.db [--db /data/baseline.db]

Steps: (1) ``PRAGMA integrity_check`` on the backup (must be ``ok``, must contain the
``alembic_version`` table); (2) the current database is saved as ``<db>.pre-restore`` (consistent
copy via the SQLite backup API; an existing ``.pre-restore`` is kept and the next free
``.pre-restore-N`` is used); (3) the backup is copied next to the database and moved over it with
``os.replace`` (atomic on the same filesystem); stale ``-wal``/``-shm`` files of the old database
are removed after the replacement. The script does not detect a running server: stop the
container first, otherwise it keeps writing into the old file. After the next start
``alembic upgrade head`` brings an older backup to the current schema.

Only file paths, never row values, are printed.
SQLite backup API: https://docs.python.org/3/library/sqlite3.html#sqlite3.Connection.backup
"""

from __future__ import annotations

import argparse
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

from sqlalchemy.engine import make_url

from app.config import get_settings


class RestoreError(Exception):
    """The backup cannot be restored; nothing was changed."""


def check_backup(backup: Path) -> None:
    """Raise ``RestoreError`` unless ``backup`` is an intact Baseline database."""
    if not backup.is_file():
        raise RestoreError(f"backup not found: {backup}")
    try:
        conn = sqlite3.connect(backup.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            rows = conn.execute("PRAGMA integrity_check").fetchall()
            has_version = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='alembic_version'"
            ).fetchone()
        finally:
            conn.close()
    except sqlite3.DatabaseError as exc:
        raise RestoreError(f"not a readable SQLite database: {type(exc).__name__}") from None
    if rows != [("ok",)]:
        raise RestoreError("integrity_check failed; the backup is damaged")
    if has_version is None:
        raise RestoreError("not a Baseline database (no alembic_version table)")


def _pre_restore_path(target: Path) -> Path:
    first = target.with_name(target.name + ".pre-restore")
    candidate, n = first, 1
    while candidate.exists():
        candidate = target.with_name(f"{target.name}.pre-restore-{n}")
        n += 1
    return candidate


def _snapshot(source: Path, dest: Path) -> None:
    src = sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)
    fd = os.open(dest, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600)
    os.close(fd)
    dst = sqlite3.connect(dest)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


def restore(backup: Path, target: Path) -> Path | None:
    """Replace ``target`` with ``backup``; returns the pre-restore copy (None if no database)."""
    check_backup(backup)
    if target.exists() and backup.resolve() == target.resolve():
        raise RestoreError("backup and database are the same file")
    target.parent.mkdir(parents=True, exist_ok=True)
    pre: Path | None = None
    if target.exists():
        pre = _pre_restore_path(target)
        _snapshot(target, pre)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.restore-", dir=target.parent)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as out, backup.open("rb") as src:
            shutil.copyfileobj(src, out)
        tmp.chmod(0o600)
        os.replace(tmp, target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    # A stale WAL/SHM of the replaced database must not be applied to the restored file; they
    # are removed only after the replacement succeeded (a failed restore leaves the old DB intact).
    for suffix in ("-wal", "-shm"):
        Path(str(target) + suffix).unlink(missing_ok=True)
    return pre


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Restore the Baseline SQLite database.")
    parser.add_argument("backup", type=Path, help="backup file (backups/baseline-YYYYMMDD.db)")
    parser.add_argument("--db", type=Path, help="database file (default: from DATABASE_URL)")
    args = parser.parse_args(argv)
    target: Path | None = args.db
    if target is None:
        url = make_url(get_settings().database_url)
        if url.get_backend_name() != "sqlite" or not url.database:
            print("DATABASE_URL is not a SQLite file; pass --db", file=sys.stderr)
            return 2
        target = Path(url.database)
    try:
        pre = restore(args.backup, target)
    except RestoreError as exc:
        print(f"restore failed: {exc}", file=sys.stderr)
        return 1
    print(f"restored {args.backup} -> {target}")
    if pre is not None:
        print(f"previous database saved as {pre}")
    print("Start the container again; migrations run automatically.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
