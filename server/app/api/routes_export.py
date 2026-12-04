"""Export (``GET /api/export``) and "delete all data" (``DELETE /api/data``), ADR 0007.

The export is a ZIP with one ``<table>.json`` per table of the data model (plus
``manifest.json``). It is written to a temporary file in row batches (no full dump in
memory) and the file is removed once the response has been sent. Secrets never leave the
server: Web Push subscriptions are reduced to the push service host and creation time, and
raw payloads to their metadata (``body`` is a copy of data that already lives in the typed
tables). Row values are never logged; only table names and counts are.

ZIP: https://docs.python.org/3/library/zipfile.html (``ZipFile.open(..., "w")`` streams a member).
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import tempfile
import zipfile
from collections.abc import Iterator
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy import Table, delete, func, select
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from app.api.auth import require_api_auth
from app.api.common import iso_z, read_model
from app.db.base import Base
from app.db.models import AgentLog, Setting
from app.db.session import get_session

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["data"], dependencies=[Depends(require_api_auth)])

CONFIRM_PHRASE = "DELETE ALL DATA"
BATCH_SIZE = 500

# Tables whose rows survive "delete all data": configuration, not user data (ADR 0007).
# ``settings`` is cleared except for the allowlisted configuration keys below (the table also
# holds derived health text such as the daily ``brief``).
KEPT_TABLES = frozenset({"push_subscriptions"})
KEPT_SETTING_KEYS = frozenset(
    {
        "share_daily_data",
        "demo_measure",
        "quiet_hours",
        "mcp_write_tools",
        "llm_daily_limit",
        "llm_usage",  # keeps the daily cost limit from being reset by a wipe
    }
)
# Columns left out of the export per table (everything else is exported).
RAW_PAYLOAD_EXCLUDED = frozenset({"body"})
PUSH_TABLE = "push_subscriptions"
RAW_TABLE = "raw_payloads"


class DeleteAllIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirm: Literal["DELETE ALL DATA"]


def _json_default(value: Any) -> str:
    if isinstance(value, dt.datetime):
        return iso_z(value) if value.tzinfo is not None else value.isoformat()
    if isinstance(value, dt.date | dt.time):
        return value.isoformat()
    raise TypeError(f"not serializable: {type(value).__name__}")  # pragma: no cover


def _tables() -> list[Table]:
    return list(Base.metadata.sorted_tables)


def _rows(session: Session, table: Table) -> Iterator[dict[str, Any]]:
    """Rows of ``table`` as JSON-able dicts, secrets removed."""
    if table.name == PUSH_TABLE:
        stmt = select(table.c.endpoint, table.c.created_at)
    elif table.name == RAW_TABLE:
        stmt = select(*[c for c in table.c if c.name not in RAW_PAYLOAD_EXCLUDED])
    else:
        stmt = select(table)
    for row in session.execute(stmt.execution_options(yield_per=BATCH_SIZE)):
        data = dict(row._mapping)
        if table.name == PUSH_TABLE:
            # The path of a push endpoint is a capability URL: keep the host only.
            data["endpoint"] = urlsplit(str(data["endpoint"])).hostname or ""
            data["endpoint_host"] = data.pop("endpoint")
        yield data


def _write_table(session: Session, archive: zipfile.ZipFile, table: Table) -> int:
    count = 0
    with archive.open(f"{table.name}.json", "w") as out:
        out.write(b"[")
        for row in _rows(session, table):
            out.write((b"," if count else b"") + json.dumps(row, default=_json_default).encode())
            count += 1
        out.write(b"]\n")
    return count


def build_export(session: Session, path: str, now: dt.datetime) -> dict[str, int]:
    """Write the export ZIP to ``path``; returns row counts per table."""
    counts: dict[str, int] = {}
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for table in _tables():
            counts[table.name] = _write_table(session, archive, table)
        manifest = {
            "app": "baseline",
            "exported_at": iso_z(now),
            "row_counts": counts,
            "redacted": {
                PUSH_TABLE: "only endpoint_host and created_at (no keys, no endpoint path)",
                RAW_TABLE: "metadata only (body omitted)",
            },
        }
        archive.writestr("manifest.json", json.dumps(manifest, indent=2) + "\n")
    return counts


@router.get("/export")
def export_data(session: Annotated[Session, Depends(get_session)]) -> FileResponse:
    now = dt.datetime.now(dt.UTC)
    fd, path = tempfile.mkstemp(prefix="baseline-export-", suffix=".zip")
    os.close(fd)
    os.chmod(path, 0o600)
    try:
        counts = build_export(session, path, now)
    except BaseException:
        os.unlink(path)
        raise
    logger.info("export: %d tables, %d rows", len(counts), sum(counts.values()))
    return FileResponse(
        path,
        media_type="application/zip",
        filename=f"baseline-export-{now:%Y%m%d}.zip",
        background=BackgroundTask(os.unlink, path),
        headers={"Cache-Control": "no-store"},
    )


@router.delete("/data")
async def delete_all_data(
    request: Request, session: Annotated[Session, Depends(get_session)]
) -> dict[str, Any]:
    """Delete all user data; push subscriptions and allowlisted settings stay (ADR 0007)."""
    await read_model(request, DeleteAllIn)
    deleted: dict[str, int] = {}
    for table in reversed(_tables()):
        if table.name in KEPT_TABLES or table.name == Setting.__tablename__:
            continue
        total = session.scalar(select(func.count()).select_from(table)) or 0
        session.execute(delete(table))
        deleted[table.name] = total
    total = session.scalar(select(func.count()).select_from(Setting)) or 0
    session.execute(delete(Setting).where(Setting.key.not_in(KEPT_SETTING_KEYS)))
    kept = session.scalar(select(func.count()).select_from(Setting)) or 0
    deleted["settings"] = total - kept
    # Audit trail that survives the wipe: metadata only, no values.
    session.add(
        AgentLog(
            at=dt.datetime.now(dt.UTC),
            job="api",
            action="delete_all_data",
            detail=f"tables={len(deleted)}",
        )
    )
    session.commit()
    logger.info("delete all data: %d tables cleared", len(deleted))
    return {
        "deleted": deleted,
        "kept": sorted(KEPT_TABLES),
        "kept_settings": sorted(KEPT_SETTING_KEYS),
    }
