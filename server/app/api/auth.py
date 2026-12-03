"""Authentication for the app API (``/api/*``), ADR 0004.

Two ways in: the session cookie of the PWA login (``app.api.session``) or
``Authorization: Bearer <API_TOKEN>`` (scripts, tests). Cookie auth on unsafe methods also
needs ``X-Requested-With: baseline`` (CSRF defence in depth next to ``SameSite=Strict``);
Bearer requests need no header because browsers never attach them on their own.
"""

import hmac
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.api.session import COOKIE_NAME, session_secret, verify_token
from app.config import get_settings

_bearer = HTTPBearer(auto_error=False)

MIN_TOKEN_LENGTH = 32
CSRF_HEADER = "x-requested-with"
CSRF_VALUE = "baseline"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def _api_token() -> str:
    configured = get_settings().api_token
    value = configured.get_secret_value() if configured is not None else ""
    return value if len(value) >= MIN_TOKEN_LENGTH else ""


def require_api_auth(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> None:
    """Accept a valid session cookie or ``Bearer API_TOKEN``.

    * ``Authorization`` header present: must equal ``API_TOKEN`` (constant-time); 503 if
      ``API_TOKEN`` is unset or shorter than 32 characters, 401 if wrong.
    * Otherwise a valid session cookie; unsafe methods then need the CSRF header (403).
    * Neither configured -> 503 (never open); configured but nothing valid -> 401.
    """
    expected = _api_token()
    if credentials is not None:
        if not expected:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="api not configured"
            )
        if not hmac.compare_digest(credentials.credentials.encode("utf-8"), expected.encode()):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="invalid token",
                headers={"WWW-Authenticate": "Bearer"},
            )
        return
    if not expected and session_secret() is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="api not configured"
        )
    cookie = request.cookies.get(COOKIE_NAME)
    if cookie is None or not verify_token(cookie):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if request.method not in SAFE_METHODS and request.headers.get(CSRF_HEADER) != CSRF_VALUE:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="forbidden")
