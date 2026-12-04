"""Session cookie, password check and login rate limit for the PWA login (ADR 0004).

The session token is stateless: ``v1.<expiry unix seconds>.<hex HMAC-SHA256>`` signed with
``SESSION_SECRET``. HMAC-SHA256: https://www.rfc-editor.org/rfc/rfc2104. Argon2 verification:
https://argon2-cffi.readthedocs.io/en/stable/api.html#argon2.PasswordHasher.verify
Nothing secret (password, hash, secret, token) is ever logged.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import threading
import time
from collections import deque
from functools import lru_cache

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.config import get_settings

COOKIE_NAME = "baseline_session"
SESSION_MAX_AGE_SECONDS = 30 * 24 * 3600
MIN_SECRET_LENGTH = 32
TOKEN_VERSION = "v1"  # noqa: S105 - format marker, not a secret
LOGIN_MAX_FAILURES = 5
LOGIN_WINDOW_SECONDS = 15 * 60

_hasher = PasswordHasher()


def session_secret() -> bytes | None:
    """The signing key, or ``None`` if ``SESSION_SECRET`` is unset or shorter than 32 chars."""
    configured = get_settings().session_secret
    value = configured.get_secret_value() if configured is not None else ""
    return value.encode("utf-8") if len(value) >= MIN_SECRET_LENGTH else None


def _sign(secret: bytes, payload: str) -> str:
    return hmac.new(secret, payload.encode("ascii"), hashlib.sha256).hexdigest()


def issue_token(now: float | None = None) -> str | None:
    """A signed token valid for 30 days; ``None`` if no usable ``SESSION_SECRET``."""
    secret = session_secret()
    if secret is None:
        return None
    expires = int((time.time() if now is None else now) + SESSION_MAX_AGE_SECONDS)
    payload = f"{TOKEN_VERSION}.{expires}"
    return f"{payload}.{_sign(secret, payload)}"


def verify_token(token: str, now: float | None = None) -> bool:
    """True for an untampered, unexpired token. Constant-time signature compare."""
    secret = session_secret()
    if secret is None or len(token) > 256 or not token.isascii():
        return False
    version, _, rest = token.partition(".")
    expires_text, _, signature = rest.partition(".")
    if version != TOKEN_VERSION or not expires_text.isdigit() or len(expires_text) > 12:
        return False
    expected = _sign(secret, f"{version}.{expires_text}")
    if not hmac.compare_digest(signature.encode("ascii"), expected.encode("ascii")):
        return False
    return int(expires_text) > (time.time() if now is None else now)


@lru_cache(maxsize=1)
def _dummy_hash() -> str:
    # Verified when the configured hash is unusable so that the response time does not
    # reveal a misconfiguration (or a malformed hash) to the caller.
    return _hasher.hash("baseline-dummy-password")


def verify_password(password: str) -> bool:
    """Check ``password`` against ``APP_PASSWORD_HASH`` (Argon2); never raises."""
    configured = get_settings().app_password_hash
    stored = configured.get_secret_value() if configured is not None else ""
    try:
        return _hasher.verify(stored, password)
    except VerifyMismatchError:
        return False
    except (InvalidHashError, VerificationError):
        # Unknown hash format or other verification failure: same work as a mismatch.
        with contextlib.suppress(VerificationError):
            _hasher.verify(_dummy_hash(), password)
        return False


class LoginThrottle:
    """Global attempt counter: ``LOGIN_MAX_FAILURES`` failed attempts per ``LOGIN_WINDOW_SECONDS``.

    In-memory (single worker, like the chat lock); a restart clears it (break-glass, ADR 0004).
    Global rather than per client: behind a reverse proxy/Tailscale the peer address is not a
    reliable key. Thread-safe; ``reserve`` counts the attempt *before* the password check
    (atomic under the lock), ``release`` takes it back after a success, so parallel attempts
    cannot slip past the limit while Argon2 is still running.
    """

    def __init__(self) -> None:
        self._attempts: deque[float] = deque()
        self._lock = threading.Lock()

    def _prune(self, now: float) -> None:
        while self._attempts and now - self._attempts[0] >= LOGIN_WINDOW_SECONDS:
            self._attempts.popleft()

    def blocked(self, now: float | None = None) -> bool:
        current = time.monotonic() if now is None else now
        with self._lock:
            self._prune(current)
            return len(self._attempts) >= LOGIN_MAX_FAILURES

    def reserve(self, now: float | None = None) -> float | None:
        """Count an attempt; returns its slot (for ``release``) or ``None`` if blocked."""
        current = time.monotonic() if now is None else now
        with self._lock:
            self._prune(current)
            if len(self._attempts) >= LOGIN_MAX_FAILURES:
                return None
            self._attempts.append(current)
            return current

    def release(self, slot: float) -> None:
        """Take back a reserved attempt (successful login)."""
        with self._lock, contextlib.suppress(ValueError):
            self._attempts.remove(slot)

    def reset(self) -> None:
        with self._lock:
            self._attempts.clear()


login_limiter = LoginThrottle()
