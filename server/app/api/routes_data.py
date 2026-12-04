"""Routes of the "Daten" screen: settings, coach memory, status, Web Push subscription.

Web Push subscription format: https://www.w3.org/TR/push-api/#pushsubscription-interface
(``endpoint`` plus ``keys.p256dh`` / ``keys.auth``). Sending: ``app.notify``.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.api.auth import require_api_auth
from app.api.common import iso_z, read_model
from app.coach.service import calls_today, daily_limit
from app.config import get_settings
from app.db.models import (
    AgentLog,
    CalendarEvent,
    Checkin,
    CoachMemory,
    PushSubscription,
    RawPayload,
    Sample,
)
from app.db.session import get_session
from app.ingest.hae import SOURCE as HAE_SOURCE
from app.notify.dispatch import send_notification
from app.notify.quiet import SETTING_KEY as QUIET_KEY
from app.notify.quiet import parse_hhmm, quiet_hours_setting
from app.tools.memory import RememberInput, remember
from app.tools.registry import ToolError
from app.tools.settings import flag_enabled, get_setting, set_setting

router = APIRouter(prefix="/api", tags=["data"], dependencies=[Depends(require_api_auth)])

GOAL_MAX = 120
MEMORY_VALUE_MAX = 500
MEMORY_KEY_PATTERN = r"^[a-z0-9_]{1,64}$"
AGENT_LOG_LIMIT = 12
ENDPOINT_MAX = 1024
KEY_MAX = 256
PUSH_TEST_COOLDOWN = timedelta(seconds=10)
PUSH_TEST_SETTING = "push_test_last"


class QuietHoursIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start: str
    end: str

    @model_validator(mode="after")
    def _check(self) -> QuietHoursIn:
        start, end = parse_hhmm(self.start), parse_hhmm(self.end)
        if start is None or end is None:
            raise ValueError("quiet hours must be HH:MM")
        if start == end:
            raise ValueError("start and end must differ")
        return self


class SettingsPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    share_daily_data: StrictBool | None = None
    goal: str | None = Field(default=None, max_length=GOAL_MAX)
    demo_measure: StrictBool | None = None
    quiet_hours: QuietHoursIn | None = None


class MemoryIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: str = Field(min_length=1, max_length=MEMORY_VALUE_MAX)


class PushKeys(BaseModel):
    p256dh: str = Field(min_length=1, max_length=KEY_MAX)
    auth: str = Field(min_length=1, max_length=KEY_MAX)


# https, no userinfo ("@") and no whitespace in the host part.
PUSH_ENDPOINT_PATTERN = r"^https://[^\s/@]+(/\S*)?$"
MAX_PUSH_SUBSCRIPTIONS = 20


class PushSubscribeIn(BaseModel):
    # Browsers add ``expirationTime``; unknown fields are ignored.
    endpoint: str = Field(min_length=9, max_length=ENDPOINT_MAX, pattern=PUSH_ENDPOINT_PATTERN)
    keys: PushKeys


class PushUnsubscribeIn(BaseModel):
    endpoint: str = Field(min_length=1, max_length=ENDPOINT_MAX)


def _settings_out(session: Session) -> dict[str, Any]:
    goal = session.get(CoachMemory, "goal")
    return {
        "share_daily_data": flag_enabled(session, "share_daily_data"),
        "goal": goal.value if goal else "",
        "demo_measure": flag_enabled(session, "demo_measure"),
        "quiet_hours": quiet_hours_setting(session),
        "llm_daily_limit": daily_limit(session),
        "llm_calls_today": calls_today(session, datetime.now(UTC)),
    }


@router.get("/settings")
def get_settings_state(session: Annotated[Session, Depends(get_session)]) -> dict[str, Any]:
    return _settings_out(session)


@router.put("/settings")
async def put_settings(
    request: Request, session: Annotated[Session, Depends(get_session)]
) -> dict[str, Any]:
    body = await read_model(request, SettingsPatch)
    if body.share_daily_data is not None:
        set_setting(session, "share_daily_data", body.share_daily_data)
    if body.demo_measure is not None:
        set_setting(session, "demo_measure", body.demo_measure)
    if body.quiet_hours is not None:
        set_setting(
            session, QUIET_KEY, {"start": body.quiet_hours.start, "end": body.quiet_hours.end}
        )
    if body.goal is not None:
        goal = body.goal.strip()
        if goal:
            row = session.get(CoachMemory, "goal")
            if row is None:
                session.add(CoachMemory(key="goal", value=goal))
            else:
                row.value = goal
        else:
            session.execute(delete(CoachMemory).where(CoachMemory.key == "goal"))
    session.commit()
    return _settings_out(session)


@router.get("/memory")
def get_memory(session: Annotated[Session, Depends(get_session)]) -> list[dict[str, str]]:
    rows = session.scalars(select(CoachMemory).order_by(CoachMemory.key)).all()
    return [{"key": r.key, "value": r.value} for r in rows]


@router.put("/memory/{key}")
async def put_memory(
    key: Annotated[str, Path(pattern=MEMORY_KEY_PATTERN)],
    request: Request,
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, str]:
    body = await read_model(request, MemoryIn)
    try:
        remember(session, RememberInput(key=key, value=body.value), datetime.now(UTC))
    except ToolError:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="memory full") from None
    session.commit()
    return {"key": key, "value": body.value}


@router.delete("/memory/{key}", status_code=status.HTTP_204_NO_CONTENT)
def delete_memory(
    key: Annotated[str, Path(pattern=MEMORY_KEY_PATTERN)],
    session: Annotated[Session, Depends(get_session)],
) -> Response:
    row = session.get(CoachMemory, key)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="not found")
    session.delete(row)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _ts(value: datetime | None) -> str | None:
    return iso_z(value) if value is not None else None


@router.get("/status")
def get_status(session: Annotated[Session, Depends(get_session)]) -> dict[str, Any]:
    def source(source_id: str, label: str, last: datetime | None, count: int) -> dict[str, Any]:
        return {"id": source_id, "label": label, "last_at": _ts(last), "count": count}

    hae_last = session.scalar(
        select(func.max(RawPayload.received_at)).where(RawPayload.source == HAE_SOURCE)
    )
    hae_count = session.scalar(
        select(func.count()).select_from(Sample).where(Sample.source == HAE_SOURCE)
    )
    cal_last = session.scalar(select(func.max(CalendarEvent.updated_at)))
    cal_count = session.scalar(select(func.count()).select_from(CalendarEvent))
    chk_last = session.scalar(select(func.max(Checkin.at)))
    chk_count = session.scalar(select(func.count()).select_from(Checkin))
    mcp_last = session.scalar(select(func.max(AgentLog.at)).where(AgentLog.job == "mcp"))
    mcp_count = session.scalar(
        select(func.count()).select_from(AgentLog).where(AgentLog.job == "mcp")
    )
    log = session.scalars(
        select(AgentLog).order_by(AgentLog.at.desc(), AgentLog.id.desc()).limit(AGENT_LOG_LIMIT)
    ).all()
    return {
        "sources": [
            source("hae", "Health Auto Export", hae_last, hae_count or 0),
            source("calendar", "Kalender", cal_last, cal_count or 0),
            source("checkins", "Check-ins", chk_last, chk_count or 0),
            source("mcp", "MCP", mcp_last, mcp_count or 0),
        ],
        "agent_log": [
            {"at": iso_z(r.at), "job": r.job, "action": r.action, "detail": r.detail} for r in log
        ],
    }


@router.get("/push/public-key")
def get_push_public_key() -> dict[str, str]:
    key = get_settings().vapid_public_key
    if not key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="push not configured"
        )
    return {"key": key}


@router.post("/push/subscribe", status_code=status.HTTP_204_NO_CONTENT)
async def subscribe_push(
    request: Request, session: Annotated[Session, Depends(get_session)]
) -> Response:
    body = await read_model(request, PushSubscribeIn)
    keys = {"p256dh": body.keys.p256dh, "auth": body.keys.auth}
    row = session.get(PushSubscription, body.endpoint)
    if row is None:
        count = session.scalar(select(func.count()).select_from(PushSubscription)) or 0
        if count >= MAX_PUSH_SUBSCRIPTIONS:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="too many push subscriptions"
            )
        session.add(PushSubscription(endpoint=body.endpoint, keys=keys))
    else:
        row.keys = keys
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/push/subscribe", status_code=status.HTTP_204_NO_CONTENT)
async def unsubscribe_push(
    request: Request, session: Annotated[Session, Depends(get_session)]
) -> Response:
    body = await read_model(request, PushUnsubscribeIn)
    session.execute(delete(PushSubscription).where(PushSubscription.endpoint == body.endpoint))
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/push/test")
def push_test(session: Annotated[Session, Depends(get_session)]) -> dict[str, Any]:
    """Send a test notification to all channels; quiet hours are not bypassed."""
    now = datetime.now(UTC)
    last = get_setting(session, PUSH_TEST_SETTING, None)
    try:
        last_at = datetime.fromisoformat(last) if isinstance(last, str) else None
    except ValueError:
        last_at = None
    if last_at is not None and last_at.tzinfo is not None and now - last_at < PUSH_TEST_COOLDOWN:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="push test cooldown"
        )
    set_setting(session, PUSH_TEST_SETTING, now.isoformat())
    session.commit()
    result = send_notification(
        session,
        title="Baseline",
        body="Test-Benachrichtigung: Push funktioniert.",
        url="/#daten",
        now=now,
        kind="test",
    )
    return {
        "sent_webpush": result.sent_webpush,
        "sent_ntfy": result.sent_ntfy,
        "suppressed_quiet": result.suppressed_quiet,
    }
