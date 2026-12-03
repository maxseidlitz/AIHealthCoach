"""``POST /ingest/checkin`` for the iOS shortcut (docs/setup-checkin-shortcut.md)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.session import get_session
from app.ingest.auth import require_ingest_token
from app.ingest.checkin import CheckinIn, create_checkin

router = APIRouter(prefix="/ingest", tags=["ingest"])


class CheckinCreated(BaseModel):
    id: int


@router.post(
    "/checkin",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_ingest_token)],
)
def post_checkin(
    body: CheckinIn, session: Annotated[Session, Depends(get_session)]
) -> CheckinCreated:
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
