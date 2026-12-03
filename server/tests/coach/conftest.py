"""Fixtures for the M4 coach tests: seeded DB, fake Anthropic client, API wiring.

Assumption (plan leaves it open): the chat route opens its own sessions through
``SessionLocal`` (``app.db.session`` and/or the name imported into ``app.coach.*``); the
``chat_client`` fixture rebinds every such name to the per-test engine.
"""

from __future__ import annotations

import socket
import sys
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from scripts.seed_testdata import seed
from tests.coach.helpers import TODAY, FakeAnthropic

API_TOKEN = "test-api-token-0123456789-abcdefghijklmnop-not-a-secret"  # noqa: S105
AUTH = {"Authorization": f"Bearer {API_TOKEN}"}
FAKE_API_KEY = "test-anthropic-key-not-a-secret"


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_a: Any, **_k: Any) -> None:
        raise AssertionError("network access in a coach test")

    monkeypatch.setattr(socket.socket, "connect", refuse)


@pytest.fixture
def session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)


@pytest.fixture
def seeded(session: Session) -> Session:
    seed(session, days=60, seed=7, today=TODAY)
    session.commit()
    return session


@pytest.fixture
def fake() -> FakeAnthropic:
    return FakeAnthropic()


@pytest.fixture
def chat_client(
    client: TestClient,
    fake: FakeAnthropic,
    session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[TestClient]:
    """TestClient with API_TOKEN + ANTHROPIC_API_KEY set and the LLM client faked."""
    from app.coach.client import get_llm_client
    from app.main import app

    monkeypatch.setenv("API_TOKEN", API_TOKEN)
    monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE_API_KEY)
    get_settings.cache_clear()
    app.dependency_overrides[get_llm_client] = lambda: fake
    for name, module in list(sys.modules.items()):
        if (name == "app.db.session" or name.startswith("app.coach")) and hasattr(
            module, "SessionLocal"
        ):
            monkeypatch.setattr(module, "SessionLocal", session_factory)
    yield client
    get_settings.cache_clear()
