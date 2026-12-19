"""Shared fixtures for the Baseline server tests.

Every test runs against its own SQLite file under ``tmp_path``; the real
``./data/baseline.db`` is never touched. Schema is created exclusively via
Alembic (``upgrade head``), never via ``Base.metadata.create_all``.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

SERVER_DIR = Path(__file__).resolve().parents[1]

# Environment variables that map to Settings fields (ENV without prefix, plan M0).
SETTINGS_ENV_VARS = (
    "DATABASE_URL",
    "TIMEZONE",
    "INGEST_TOKEN",
    "MCP_TOKEN",
    "MCP_ALLOWED_HOSTS",
    "ANTHROPIC_API_KEY",
    "COACH_MODEL",
    "CHEAP_MODEL",
    "CALDAV_URL",
    "CALDAV_USER",
    "CALDAV_PASSWORD",
    "CALDAV_CALENDARS",
    "WORK_CALENDARS",
    "APP_PASSWORD_HASH",
    "SESSION_SECRET",
    "DEMO_MODE",
    "COOKIE_INSECURE",
    "VAPID_PUBLIC_KEY",
    "VAPID_PRIVATE_KEY",
    "VAPID_SUBJECT",
    "NTFY_URL",
    "NTFY_TOPIC",
    "NTFY_TOKEN",
    "LOG_LEVEL",
    "SCHEDULER_ENABLED",
    "WIDGET_TOKEN",
)


def sqlite_url(path: Path) -> str:
    return f"sqlite:///{path}"


def alembic_config(url: str) -> Config:
    cfg = Config(str(SERVER_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(SERVER_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


def clear_settings_cache() -> None:
    from app.config import get_settings

    get_settings.cache_clear()


def migrate(url: str, monkeypatch: pytest.MonkeyPatch) -> Engine:
    """Run ``alembic upgrade head`` against ``url`` and return an app engine for it."""
    from app.db.session import make_engine

    monkeypatch.setenv("DATABASE_URL", url)
    clear_settings_cache()
    command.upgrade(alembic_config(url), "head")
    return make_engine(url)


@pytest.fixture(autouse=True)
def db_url(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """Isolate every test: clean settings env, DATABASE_URL -> tmp sqlite file."""
    for var in SETTINGS_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    url = sqlite_url(tmp_path / "test.db")
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("SCHEDULER_ENABLED", "false")  # tests never start background jobs
    clear_settings_cache()
    yield url
    clear_settings_cache()


@pytest.fixture
def alembic_cfg(db_url: str) -> Config:
    return alembic_config(db_url)


@pytest.fixture
def engine(db_url: str, alembic_cfg: Config) -> Iterator[Engine]:
    from app.db.session import make_engine

    command.upgrade(alembic_cfg, "head")
    eng = make_engine(db_url)
    yield eng
    eng.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    with Session(engine) as s:
        yield s


@pytest.fixture
def client(engine: Engine) -> Iterator[TestClient]:
    from app.db.session import get_session
    from app.main import app

    def override_get_session() -> Iterator[Session]:
        with Session(engine) as s:
            yield s

    app.dependency_overrides[get_session] = override_get_session
    try:
        with TestClient(app) as c:
            yield c
    finally:
        app.dependency_overrides.clear()
