"""Routes of the "Pläne" screen (plan items; the coach writes them via ``save_plan``)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, StrictBool
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.auth import require_api_auth
from app.api.common import read_model
from app.db.models import PlanItem
from app.db.session import get_session
from app.tools._common import today_of

router = APIRouter(prefix="/api", tags=["plan"], dependencies=[Depends(require_api_auth)])

PAST_DAYS = 7
FUTURE_DAYS = 30
MAX_RANGE_DAYS = 120


class PlanPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    done: StrictBool


def _plan_out(p: PlanItem) -> dict[str, Any]:
    return {
        "id": p.id,
        "date": p.date.isoformat(),
        "time": p.time.strftime("%H:%M") if p.time else None,
        "title": p.title,
        "minutes": p.minutes,
        "type": p.type,
        "note": p.note,
        "done": p.done,
        "created_by": p.created_by,
    }


@router.get("/plan")
def get_plan(
    session: Annotated[Session, Depends(get_session)],
    from_: Annotated[date | None, Query(alias="from")] = None,
    to: Annotated[date | None, Query()] = None,
) -> list[dict[str, Any]]:
    today = today_of(datetime.now(UTC))
    first = from_ or today - timedelta(days=PAST_DAYS)
    last = to or max(first, today + timedelta(days=FUTURE_DAYS))
    if last < first or (last - first).days >= MAX_RANGE_DAYS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="invalid range"
        )
    rows = session.scalars(
        select(PlanItem)
        .where(PlanItem.date >= first, PlanItem.date <= last)
        .order_by(PlanItem.date, PlanItem.time, PlanItem.id)
    ).all()
    return [_plan_out(p) for p in rows]


@router.patch("/plan/{item_id}")
async def patch_plan(
    item_id: int, request: Request, session: Annotated[Session, Depends(get_session)]
) -> dict[str, Any]:
    body = await read_model(request, PlanPatch)
    item = session.get(PlanItem, item_id)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="not found")
    item.done = body.done
    session.commit()
    return _plan_out(item)


@router.delete("/plan/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_plan(item_id: int, session: Annotated[Session, Depends(get_session)]) -> Response:
    item = session.get(PlanItem, item_id)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="not found")
    session.delete(item)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
