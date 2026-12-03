"""Coach chat API (brief §10): SSE chat, history, reset."""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Annotated, Any

import anthropic
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import delete, select
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from app.api.auth import require_api_auth
from app.coach.client import get_llm_client
from app.coach.service import run_chat
from app.config import get_settings
from app.db.models import ChatMessage
from app.db.session import SessionLocal, get_session
from app.ingest.body import read_limited

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["coach"], dependencies=[Depends(require_api_auth)])

CHAT_MAX_BYTES = 8192
_chat_lock = threading.Lock()


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000)


class ChatMessageOut(BaseModel):
    role: str
    content: str
    created_at: datetime


class _LockRelease:
    """Idempotent release of the chat lock (generator end and response teardown)."""

    def __init__(self) -> None:
        self._done = False
        self._guard = threading.Lock()

    def __call__(self) -> None:
        with self._guard:
            if self._done:
                return
            self._done = True
        _chat_lock.release()


def _sse(events: Iterator[dict[str, Any]], release: _LockRelease) -> Iterator[str]:
    try:
        for event in events:
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
    finally:
        release()


@router.post("/chat")
async def post_chat(
    request: Request, client: Annotated[anthropic.Anthropic, Depends(get_llm_client)]
) -> StreamingResponse:
    # Auth and client configuration (dependencies) run before the body is read.
    raw = await read_limited(request, CHAT_MAX_BYTES)
    try:
        body = ChatIn.model_validate_json(raw)
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=[{"loc": e["loc"], "msg": e["msg"], "type": e["type"]} for e in exc.errors()],
        ) from None
    if not _chat_lock.acquire(blocking=False):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="chat already running")
    release = _LockRelease()
    try:
        events = run_chat(
            SessionLocal, client, body.message, datetime.now(UTC), get_settings().coach_model
        )
        return StreamingResponse(
            _sse(events, release),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            background=BackgroundTask(release),
        )
    except BaseException:
        release()
        raise


@router.get("/chat")
def get_chat(
    session: Annotated[Session, Depends(get_session)],
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[ChatMessageOut]:
    rows = session.scalars(select(ChatMessage).order_by(ChatMessage.id.desc()).limit(limit)).all()
    return [
        ChatMessageOut(role=r.role, content=r.content, created_at=r.created_at)
        for r in reversed(rows)
    ]


@router.delete("/chat", status_code=status.HTTP_204_NO_CONTENT)
def delete_chat(session: Annotated[Session, Depends(get_session)]) -> Response:
    session.execute(delete(ChatMessage))
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
