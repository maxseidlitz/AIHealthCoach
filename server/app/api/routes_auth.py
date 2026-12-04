"""Login, logout and session check for the PWA (ADR 0004)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from app.api.auth import require_api_auth
from app.api.common import read_model
from app.api.session import (
    COOKIE_NAME,
    SESSION_MAX_AGE_SECONDS,
    issue_token,
    login_limiter,
    session_secret,
    verify_password,
)
from app.config import get_settings

router = APIRouter(prefix="/api", tags=["auth"])

LOGIN_MAX_BYTES = 2048


class LoginIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    password: str = Field(min_length=1, max_length=512)


def _secure_cookie() -> bool:
    # Always Secure; only COOKIE_INSECURE=true (local http, E2E) switches it off (ADR 0004).
    return not get_settings().cookie_insecure


def _check_password(password: str) -> bool | None:
    """Blocking part (Argon2) of a login attempt; runs in the threadpool.

    ``None`` = rate limited. The attempt is counted before the check and taken back on success,
    so concurrent attempts cannot exceed the limit.
    """
    slot = login_limiter.reserve()
    if slot is None:
        return None
    ok = verify_password(password)
    if ok:
        login_limiter.release(slot)
    return ok


@router.post("/login", status_code=status.HTTP_204_NO_CONTENT)
async def login(request: Request) -> Response:
    settings = get_settings()
    configured = settings.app_password_hash
    has_hash = configured is not None and bool(configured.get_secret_value())
    if not has_hash or session_secret() is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="login not configured"
        )
    if login_limiter.blocked():
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="too many attempts"
        )
    body = await read_model(request, LoginIn, LOGIN_MAX_BYTES)
    # Argon2 is CPU-heavy: run it off the event loop (the body must be read in async code).
    verified = await run_in_threadpool(_check_password, body.password)
    if verified is None:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="too many attempts"
        )
    if not verified:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid credentials")
    token = issue_token()
    if token is None:  # pragma: no cover - checked above
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="login not configured"
        )
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=SESSION_MAX_AGE_SECONDS,
        path="/",
        httponly=True,
        samesite="strict",
        secure=_secure_cookie(),
    )
    return response


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_api_auth)],
)
def logout() -> Response:
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    response.delete_cookie(
        COOKIE_NAME, path="/", httponly=True, samesite="strict", secure=_secure_cookie()
    )
    return response


@router.get("/session", dependencies=[Depends(require_api_auth)])
def get_session_state() -> dict[str, bool]:
    return {"authenticated": True}
