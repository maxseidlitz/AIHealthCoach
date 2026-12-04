"""Coach chat API (brief §10): SSE chat, history, reset."""

from __future__ import annotations

import json
import logging
import queue
import threading
from collections.abc import Generator, Iterator
from datetime import UTC, datetime
from typing import Annotated, Any

import anthropic
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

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


def try_acquire_chat() -> bool:
    """Take the process-wide coach lock without waiting (chat and briefing share it)."""
    return _chat_lock.acquire(blocking=False)


def release_chat() -> None:
    """Release the coach lock taken with ``try_acquire_chat``."""
    _chat_lock.release()


def chat_busy() -> bool:
    """True while a chat or briefing holds the coach lock."""
    return _chat_lock.locked()


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000)


class ChatMessageOut(BaseModel):
    role: str
    content: str
    created_at: datetime


_DONE = object()


def _start_worker(events: Iterator[dict[str, Any]]) -> tuple[queue.Queue[object], threading.Event]:
    """Drive ``events`` in a dedicated thread; the chat lock is released only when it ends.

    A client disconnect sets ``cancel``: the worker then closes the event generator (which
    closes the DB session) after the current step, so a chat never outlives its lock and two
    chats never run in parallel. Single-worker deployment assumed (module-level lock).
    """
    out: queue.Queue[object] = queue.Queue()
    cancel = threading.Event()

    def work() -> None:
        try:
            for event in events:
                out.put(f"data: {json.dumps(event, ensure_ascii=False)}\n\n")
                if cancel.is_set():
                    break
        except Exception as exc:
            logger.error("coach: stream worker failed (%s)", type(exc).__name__)
        finally:
            try:
                close = getattr(events, "close", None)
                if close is not None:
                    close()
            except Exception as exc:
                logger.error("coach: stream close failed (%s)", type(exc).__name__)
            finally:
                _chat_lock.release()
                out.put(_DONE)

    try:
        threading.Thread(target=work, name="coach-chat", daemon=True).start()
    except BaseException:
        _chat_lock.release()
        raise
    return out, cancel


def _sse(out: queue.Queue[object], cancel: threading.Event) -> Generator[str]:
    try:
        while True:
            item = out.get()
            if item is _DONE:
                return
            yield str(item)
    finally:
        cancel.set()  # client gone (or finished): let the worker stop after its current step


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
    if not try_acquire_chat():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="chat already running")
    try:
        events = run_chat(
            SessionLocal, client, body.message, datetime.now(UTC), get_settings().coach_model
        )
    except BaseException:
        release_chat()
        raise
    out, cancel = _start_worker(events)  # releases the lock itself on every path
    return StreamingResponse(
        _sse(out, cancel),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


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
    if chat_busy():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="chat already running")
    session.execute(delete(ChatMessage))
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
