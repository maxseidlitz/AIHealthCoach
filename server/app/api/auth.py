"""Authentication for the app API (``/api/*``).

M4: Bearer ``API_TOKEN``. M5 replaces/extends this with the session-cookie login; this
dependency is the only place that changes then.
"""

import hmac
from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import get_settings

_bearer = HTTPBearer(auto_error=False)

MIN_TOKEN_LENGTH = 32


def require_api_auth(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> None:
    """Require ``Authorization: Bearer <API_TOKEN>``.

    503 if ``API_TOKEN`` is unset or shorter than 32 characters (never open),
    401 if the header is missing or wrong (constant-time compare).
    """
    configured = get_settings().api_token
    expected = configured.get_secret_value() if configured is not None else ""
    if len(expected) < MIN_TOKEN_LENGTH:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="api not configured"
        )
    given = credentials.credentials if credentials is not None else ""
    if not hmac.compare_digest(given.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid token",
            headers={"WWW-Authenticate": "Bearer"},
        )
