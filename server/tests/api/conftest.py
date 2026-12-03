"""Fixtures for the M5 API tests (docs/loop/m5-plan.md "API-Vertrag", brief §12.1, §13).

All expectations come from the plan/brief, not from the implementation. Data is synthetic
(``scripts.seed_testdata``); the seed is anchored at the real local day because the API uses
the real clock. No network access, the Anthropic client is always the scripted fake of
``tests.coach.helpers``.

Test isolation assumptions (documented, because the plan leaves them open):

* The login rate limiter is process-global state (plan: "in-memory, global"); the autouse
  fixture ``_reset_login_limiter`` clears every container/limiter object in ``app.api.*``
  whose name hints at it, or calls ``reset*`` helpers, so one test's failed logins never
  block the next test.
* Routes that open their own sessions use ``SessionLocal``; it is rebound to the per-test
  engine in every ``app.*`` module that has such a name (same approach as ``chat_client``).
"""

from __future__ import annotations

import contextlib
import re
import socket
import sys
from collections.abc import Iterator
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from argon2 import PasswordHasher
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from scripts.seed_testdata import seed
from tests.coach.helpers import FakeAnthropic

BERLIN = ZoneInfo("Europe/Berlin")
PASSWORD = "synthetic-test-passphrase-1"  # noqa: S105
SESSION_SECRET = "synthetic-session-secret-0123456789-abcdef"  # noqa: S105  (>= 32 chars)
OTHER_SECRET = "another-synthetic-secret-0123456789-xyz-xyz"  # noqa: S105
API_TOKEN = "test-api-token-0123456789-abcdefghijklmnop-not-a-secret"  # noqa: S105
BEARER = {"Authorization": f"Bearer {API_TOKEN}"}
CSRF = {"X-Requested-With": "baseline"}
FAKE_API_KEY = "test-anthropic-key-not-a-secret"
COOKIE_NAME = "baseline_session"


def local_today() -> date:
    return datetime.now(BERLIN).date()


def utc_now() -> datetime:
    return datetime.now(UTC)


def password_hash(password: str = PASSWORD) -> str:
    # Cheap Argon2id parameters keep the tests fast; the hash format is the standard one
    # produced by argon2-cffi (https://argon2-cffi.readthedocs.io/).
    return PasswordHasher(time_cost=1, memory_cost=8, parallelism=1).hash(password)


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_a: Any, **_k: Any) -> None:
        raise AssertionError("network access in an API test")

    monkeypatch.setattr(socket.socket, "connect", refuse)


_LIMITER_NAME = re.compile(r"attempt|failure|failed|limiter|bucket|lockout", re.IGNORECASE)


def _reset_limiters() -> None:
    for name, module in list(sys.modules.items()):
        if not (name == "app.api" or name.startswith("app.api.")) or module is None:
            continue
        for attr, value in list(vars(module).items()):
            if attr.startswith("__"):
                continue
            if callable(value) and attr.lower().startswith("reset"):
                with contextlib.suppress(TypeError):
                    value()
            elif _LIMITER_NAME.search(attr):
                clear = getattr(value, "clear", None)
                if callable(clear):
                    clear()
                reset = getattr(value, "reset", None)
                if callable(reset):
                    reset()


@pytest.fixture(autouse=True)
def _reset_login_limiter() -> Iterator[None]:
    _reset_limiters()
    yield
    _reset_limiters()


@pytest.fixture
def auth_env(monkeypatch: pytest.MonkeyPatch) -> str:
    """Login configured (hash + secret) and Bearer ``API_TOKEN`` set; returns the hash."""
    hashed = password_hash()
    monkeypatch.setenv("APP_PASSWORD_HASH", hashed)
    monkeypatch.setenv("SESSION_SECRET", SESSION_SECRET)
    monkeypatch.setenv("API_TOKEN", API_TOKEN)
    get_settings.cache_clear()
    return hashed


@pytest.fixture
def session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)


@pytest.fixture
def app_client(
    auth_env: str,
    client: TestClient,
    session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> TestClient:
    """TestClient without credentials, auth configured, ``SessionLocal`` rebound."""
    for name, module in list(sys.modules.items()):
        if name.startswith("app") and module is not None and hasattr(module, "SessionLocal"):
            monkeypatch.setattr(module, "SessionLocal", session_factory)
    return client


@pytest.fixture
def seeded(session: Session) -> date:
    """60 seeded days ending today (local); returns today."""
    today = local_today()
    seed(session, days=60, seed=7, today=today)
    session.commit()
    return today


@pytest.fixture
def empty_api(app_client: TestClient) -> TestClient:
    """Bearer-authenticated client on an empty database."""
    app_client.headers.update(BEARER)
    return app_client


@pytest.fixture
def api(empty_api: TestClient, seeded: date) -> TestClient:
    """Bearer-authenticated client on the seeded database."""
    return empty_api


@pytest.fixture
def fake() -> FakeAnthropic:
    return FakeAnthropic()


@pytest.fixture
def llm(
    app_client: TestClient, fake: FakeAnthropic, monkeypatch: pytest.MonkeyPatch
) -> FakeAnthropic:
    """ANTHROPIC_API_KEY set and the Anthropic client replaced by the scripted fake."""
    from app.coach.client import get_llm_client
    from app.main import app

    monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE_API_KEY)
    get_settings.cache_clear()
    app.dependency_overrides[get_llm_client] = lambda: fake
    return fake


def login_token(c: TestClient, password: str = PASSWORD) -> str:
    """Log in and return the raw session token (the client's cookie jar is cleared)."""
    resp = c.post("/api/login", json={"password": password})
    assert resp.status_code == 204, resp.text
    token = c.cookies.get(COOKIE_NAME) or _cookie_value(resp.headers.get("set-cookie", ""))
    c.cookies.clear()
    assert token
    return token


def _cookie_value(header: str) -> str:
    match = re.match(rf"\s*{COOKIE_NAME}=([^;]*)", header)
    return match.group(1) if match else ""


def cookie_header(token: str) -> dict[str, str]:
    return {"Cookie": f"{COOKIE_NAME}={token}"}


@pytest.fixture
def cookie_client(app_client: TestClient) -> TestClient:
    """Client authenticated ONLY by the session cookie, with the CSRF header set.

    The cookie is sent as an explicit header: ``Secure`` cookies are not replayed over the
    ``http://testserver`` base URL by the cookie jar.
    """
    token = login_token(app_client)
    app_client.headers.update(cookie_header(token))
    app_client.headers.update(CSRF)
    return app_client
