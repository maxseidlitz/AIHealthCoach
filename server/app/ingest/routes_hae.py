"""``POST /ingest/hae``: receive Health Auto Export REST payloads (brief §7.1, plan M2 P1).

HAE posts JSON with the user-configured headers, e.g. ``Authorization: Bearer <token>``
(https://help.healthyapps.dev/en/health-auto-export/automations/rest-api). The body is
stored raw and answered with 202; parsing runs as a background task in its own session.
"""

import json
import logging
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.db.models import RawPayload
from app.db.session import get_session
from app.ingest.auth import require_ingest_token
from app.ingest.hae import process_hae_payload, store_raw_payload

logger = logging.getLogger(__name__)

router = APIRouter(tags=["ingest"])


def _bad_request(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail)


def _too_large() -> HTTPException:
    return HTTPException(status_code=413, detail="payload too large")


async def _read_limited(request: Request, limit: int) -> bytes:
    """Read the body, rejecting it early via Content-Length and while streaming."""
    declared = request.headers.get("content-length")
    if declared is not None:
        try:
            size = int(declared)
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="invalid content-length"
            ) from None
        if size > limit:
            raise _too_large()
    buf = bytearray()
    async for chunk in request.stream():
        buf.extend(chunk)
        if len(buf) > limit:
            raise _too_large()
    return bytes(buf)


def _reject_constant(name: str) -> Any:
    """NaN/Infinity are not valid JSON (RFC 8259 §6); reject instead of storing them."""
    raise ValueError(f"invalid JSON constant {name}")


def process_raw_payload(factory: sessionmaker[Session], raw_id: int) -> None:
    """Background task: import the stored payload ``raw_id`` and recompute summaries.

    Commits on success. On failure everything is rolled back and only the exception
    type is logged (exception messages may contain payload values).
    """
    with factory() as session:
        try:
            raw = session.get(RawPayload, raw_id)
            if raw is None:
                logger.warning("hae: raw payload %d not found", raw_id)
                return
            days = process_hae_payload(session, raw.body, datetime.now(UTC))
            session.commit()
            logger.info("hae: raw payload %d processed, %d day(s) touched", raw_id, len(days))
        except Exception as exc:
            session.rollback()
            logger.error("hae: processing raw payload %d failed: %s", raw_id, type(exc).__name__)


@router.post(
    "/ingest/hae",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_ingest_token)],
)
async def ingest_hae(
    request: Request,
    background: BackgroundTasks,
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, Any]:
    raw = await _read_limited(request, get_settings().ingest_max_bytes)
    try:
        body = json.loads(raw, parse_constant=_reject_constant)
    except ValueError:  # includes JSONDecodeError and UnicodeDecodeError
        raise _bad_request("invalid JSON") from None
    if not isinstance(body, dict):
        raise _bad_request("JSON object expected")

    raw_id = await run_in_threadpool(store_raw_payload, session, body, datetime.now(UTC))
    # Fresh session on the same engine as the request session (the app engine from
    # app.db.session in production; honours dependency overrides in tests).
    factory = sessionmaker(bind=session.get_bind(), expire_on_commit=False)
    background.add_task(process_raw_payload, factory, raw_id)
    return {"status": "accepted", "id": raw_id}
