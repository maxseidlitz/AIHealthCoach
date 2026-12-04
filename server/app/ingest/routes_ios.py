"""``POST /ingest/ios``: receive batches from the iOS sync app (brief §7.2, plan M7 P1, ADR 0006).

Same flow as ``/ingest/hae``: auth first, size-limited body, raw storage, 202, import as a
background task in its own session. The body is validated against schema v1 before it is
stored (400 invalid JSON, 422 schema violation / unsupported ``schema_version``).
"""

import json
import logging
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from fastapi.concurrency import run_in_threadpool
from pydantic import ValidationError
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.db.models import RawPayload
from app.db.session import get_session
from app.ingest.auth import require_ingest_token
from app.ingest.body import read_limited
from app.ingest.hae import RAW_PROCESSED, mark_raw_payload, store_raw_payload
from app.ingest.ios import SOURCE, UnsupportedSchemaVersion, process_ios_payload, validate_payload
from app.ingest.routes_hae import _bad_request, _mark_failed, _reject_constant

logger = logging.getLogger(__name__)

router = APIRouter(tags=["ingest"])


def process_raw_ios_payload(factory: sessionmaker[Session], raw_id: int) -> None:
    """Background task: import the stored payload ``raw_id`` and recompute summaries.

    Commits on success. On failure everything is rolled back and only the exception type is
    logged (exception messages may contain payload values).
    """
    with factory() as session:
        try:
            raw = session.get(RawPayload, raw_id)
            if raw is None:
                logger.warning("ios: raw payload %d not found", raw_id)
                return
            now = datetime.now(UTC)
            days = process_ios_payload(session, raw.body, now)
            mark_raw_payload(session, raw, RAW_PROCESSED, now)
            session.commit()
            logger.info("ios: raw payload %d processed, %d day(s) touched", raw_id, len(days))
        except Exception as exc:
            session.rollback()
            logger.error("ios: processing raw payload %d failed: %s", raw_id, type(exc).__name__)
            _mark_failed(session, raw_id)


@router.post(
    "/ingest/ios",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_ingest_token)],
)
async def ingest_ios(
    request: Request,
    background: BackgroundTasks,
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, Any]:
    raw = await read_limited(request, get_settings().ingest_max_bytes)
    try:
        body = await run_in_threadpool(json.loads, raw, parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        raise _bad_request("invalid JSON") from None
    if not isinstance(body, dict):
        raise _bad_request("JSON object expected")
    try:
        await run_in_threadpool(validate_payload, body)
    except UnsupportedSchemaVersion:
        raise HTTPException(status_code=422, detail="unsupported schema_version") from None
    except ValidationError as exc:
        # Locations and error types only: messages/inputs may echo payload values.
        detail = [{"loc": list(e["loc"]), "type": e["type"]} for e in exc.errors()[:20]]
        raise HTTPException(status_code=422, detail=detail) from None

    raw_id = await run_in_threadpool(store_raw_payload, session, body, datetime.now(UTC), SOURCE)
    factory = sessionmaker(bind=session.get_bind(), expire_on_commit=False)
    background.add_task(process_raw_ios_payload, factory, raw_id)
    return {"status": "accepted", "id": raw_id}
