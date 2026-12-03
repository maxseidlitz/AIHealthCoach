"""``POST /ingest/checkin`` for the iOS shortcut (docs/setup-checkin-shortcut.md)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ValidationError
from sqlalchemy.orm import Session

from app.db.session import get_session
from app.ingest.auth import require_ingest_token
from app.ingest.body import read_limited
from app.ingest.checkin import CheckinIn, create_checkin

router = APIRouter(prefix="/ingest", tags=["ingest"])

CHECKIN_MAX_BYTES = 4096


class CheckinCreated(BaseModel):
    id: int


@router.post(
    "/checkin",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_ingest_token)],
)
async def post_checkin(
    request: Request, session: Annotated[Session, Depends(get_session)]
) -> CheckinCreated:
    # Authentication (route dependency) runs before this body is read or parsed:
    # unauthenticated callers get 401/503, never 413/422.
    raw = await read_limited(request, CHECKIN_MAX_BYTES)
    try:
        body = CheckinIn.model_validate_json(raw)
    except ValidationError as exc:
        # Field errors only (no input echo).
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=[{"loc": e["loc"], "msg": e["msg"], "type": e["type"]} for e in exc.errors()],
        ) from None
    checkin = create_checkin(
        session,
        stress=body.stress,
        energy=body.energy,
        mood=body.mood,
        note=body.note,
        at=body.at,
        now=datetime.now(UTC),
    )
    session.commit()
    return CheckinCreated(id=checkin.id)
