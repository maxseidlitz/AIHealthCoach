"""Fixtures for the M6 agent tests.

* No network except loopback (the CalDAV test talks to a local Radicale); the Anthropic client is
  always the scripted ``FakeAnthropic`` of ``tests.coach.helpers``; Web Push is ``FakePush``.
* Jobs may open their own sessions via ``SessionLocal``; it is rebound to the per-test engine in
  every ``app.*`` module that defines it (same approach as ``tests/coach/conftest.py``).
* ``COACH_MODEL``/``CHEAP_MODEL`` are distinct so tests can tell which model a job used.
"""

from __future__ import annotations

import importlib
import sys
from collections.abc import Iterator

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from tests.agent.helpers import CHEAP_MODEL, COACH_MODEL, FakeAnthropic
from tests.notify.helpers import (
    FCM,
    FakeDns,
    FakePush,
    add_subscription,
    block_network,
    configure_vapid,
    install_dns,
    install_fake_push,
    quiet_http_loggers,
    set_env,
)

FAKE_API_KEY = "test-anthropic-key-not-a-secret"


@pytest.fixture(autouse=True)
def _offline(monkeypatch: pytest.MonkeyPatch) -> None:
    # The sandbox may route HTTPS through a proxy; tests must see the direct connection path.
    for name in (
        "HTTPS_PROXY",
        "https_proxy",
        "HTTP_PROXY",
        "http_proxy",
        "ALL_PROXY",
        "all_proxy",
    ):
        monkeypatch.delenv(name, raising=False)
    block_network(monkeypatch, allow_loopback=True)
    quiet_http_loggers()


@pytest.fixture(autouse=True)
def dns(monkeypatch: pytest.MonkeyPatch) -> FakeDns:
    return install_dns(monkeypatch)


@pytest.fixture(autouse=True)
def _models(monkeypatch: pytest.MonkeyPatch) -> None:
    set_env(monkeypatch, coach_model=COACH_MODEL, cheap_model=CHEAP_MODEL)


@pytest.fixture
def session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)


def _import_agent_modules() -> None:
    for name in (
        "app.notify.dispatch",
        "app.agent.runner",
        "app.agent.jobs",
        "app.agent.scheduler",
    ):
        try:
            importlib.import_module(name)
        except ModuleNotFoundError as exc:
            if not (exc.name or "").startswith("app."):
                raise


@pytest.fixture(autouse=True)
def _bind_session_local(
    session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    _import_agent_modules()
    for name, module in list(sys.modules.items()):
        if name.startswith("app") and module is not None and hasattr(module, "SessionLocal"):
            monkeypatch.setattr(module, "SessionLocal", session_factory)


@pytest.fixture
def llm(monkeypatch: pytest.MonkeyPatch) -> FakeAnthropic:
    """API key present and every ``build_client_or_none`` returns the scripted fake."""
    fake = FakeAnthropic()
    set_env(monkeypatch, anthropic_api_key=FAKE_API_KEY)
    _import_agent_modules()
    for name, module in list(sys.modules.items()):
        if (
            name.startswith("app")
            and module is not None
            and hasattr(module, "build_client_or_none")
        ):
            monkeypatch.setattr(module, "build_client_or_none", lambda: fake)
    get_settings.cache_clear()
    return fake


@pytest.fixture
def push(session: Session, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakePush]:
    """VAPID configured, one allow-listed subscription, ``pywebpush.webpush`` faked."""
    configure_vapid(monkeypatch)
    add_subscription(session, FCM)
    _import_agent_modules()
    yield install_fake_push(monkeypatch)
