"""Login, logout and session check for the PWA (ADR 0004)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field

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
    # Browsers drop Secure cookies on plain http; demo mode (local http) must work.
    return not get_settings().demo_mode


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
    if not verify_password(body.password):
        login_limiter.record_failure()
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
