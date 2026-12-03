"""Routes of the "Heute" screen: overview, check-ins, briefing, health checks."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

import anthropic
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analytics.timeutil import day_bounds, local_day
from app.api.auth import require_api_auth
from app.api.common import iso_z, read_model
from app.api.health_checks import check_out, list_checks, mark_performed
from app.api.overview import get_ui_overview
from app.coach import routes as coach_routes
from app.coach.brief import BriefError, BriefLimitError, generate_brief
from app.coach.client import get_llm_client
from app.config import get_settings
from app.db.models import Checkin, HealthCheck
from app.db.session import get_session
from app.ingest.checkin import CheckinIn, create_checkin
from app.tools._common import hhmm, today_of, tz
from app.tools.settings import set_setting

router = APIRouter(prefix="/api", tags=["today"], dependencies=[Depends(require_api_auth)])

CHECKIN_MAX_BYTES = 4096
MAX_CHECKIN_DAYS = 90


def _checkin_out(c: Checkin) -> dict[str, Any]:
    return {
        "id": c.id,
        "at": iso_z(c.at),
        "date": local_day(c.at, tz()).isoformat(),
        "time": hhmm(c.at),
        "stress": c.stress,
        "energy": c.energy,
        "mood": c.mood,
        "note": c.note,
    }


@router.get("/overview")
def get_overview(session: Annotated[Session, Depends(get_session)]) -> dict[str, Any]:
    return get_ui_overview(session, datetime.now(UTC))


@router.post("/checkins", status_code=status.HTTP_201_CREATED)
async def post_checkin(
    request: Request, session: Annotated[Session, Depends(get_session)]
) -> dict[str, Any]:
    body = await read_model(request, CheckinIn, CHECKIN_MAX_BYTES)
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
    return _checkin_out(checkin)


@router.get("/checkins")
def get_checkins(
    session: Annotated[Session, Depends(get_session)],
    days: Annotated[int, Query(ge=1, le=MAX_CHECKIN_DAYS)] = 30,
) -> list[dict[str, Any]]:
    """Check-ins of the last ``days`` local days, newest first."""
    first, _ = day_bounds(today_of(datetime.now(UTC)) - timedelta(days=days - 1), tz())
    rows = session.scalars(
        select(Checkin).where(Checkin.at >= first).order_by(Checkin.at.desc(), Checkin.id.desc())
    ).all()
    return [_checkin_out(c) for c in rows]


@router.post("/brief")
def post_brief(
    session: Annotated[Session, Depends(get_session)],
    client: Annotated[anthropic.Anthropic, Depends(get_llm_client)],
) -> dict[str, str]:
    now = datetime.now(UTC)
    # Shares the chat lock: the daily-call counter is a process-local read-modify-write.
    if not coach_routes._chat_lock.acquire(blocking=False):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="coach busy")
    try:
        text = generate_brief(session, client, now, get_settings().coach_model)
    except BriefLimitError:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="daily limit reached"
        ) from None
    except BriefError:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail="briefing unavailable"
        ) from None
    finally:
        coach_routes._chat_lock.release()
    created = iso_z(now)
    set_setting(
        session, "brief", {"date": today_of(now).isoformat(), "text": text, "created_at": created}
    )
    session.commit()
    return {"text": text, "created_at": created}


@router.get("/health-checks")
def get_health_checks(session: Annotated[Session, Depends(get_session)]) -> list[dict[str, Any]]:
    return list_checks(session)


@router.post("/health-checks/{check_id}/performed")
def post_performed(
    check_id: int, session: Annotated[Session, Depends(get_session)]
) -> dict[str, Any]:
    check = session.get(HealthCheck, check_id)
    if check is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="not found")
    if check.status != "open":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="health check closed")
    mark_performed(session, check, datetime.now(UTC))
    session.commit()
    return check_out(check)
