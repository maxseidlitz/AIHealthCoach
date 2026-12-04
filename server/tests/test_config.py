"""Config defaults and secret handling (plan M0 interfaces, brief §2/§13/§18)."""

from __future__ import annotations

import pytest
from pydantic import SecretStr

from app.config import Settings, get_settings


def _settings() -> Settings:
    # Ignore any .env file on the developer machine; env is cleaned by conftest.
    return Settings(_env_file=None)


def test_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    s = _settings()
    assert s.timezone == "Europe/Berlin"
    assert s.coach_model == "claude-sonnet-5-5"
    assert s.cheap_model == "claude-haiku-5-5"
    assert s.demo_mode is False
    assert s.cookie_insecure is False
    assert s.database_url == "sqlite:///./data/baseline.db"
    assert s.log_level == "INFO"


def test_optional_secrets_default_to_none() -> None:
    s = _settings()
    assert s.ingest_token is None
    assert s.mcp_token is None
    assert s.anthropic_api_key is None
    assert s.app_password_hash is None
    assert s.session_secret is None
    assert s.ntfy_token is None


def test_env_without_prefix_is_read(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "sqlite:///./elsewhere.db")
    monkeypatch.setenv("DEMO_MODE", "true")
    monkeypatch.setenv("TIMEZONE", "UTC")
    s = _settings()
    assert s.database_url == "sqlite:///./elsewhere.db"
    assert s.demo_mode is True
    assert s.timezone == "UTC"


SECRET_FIELDS = (
    "ingest_token",
    "mcp_token",
    "anthropic_api_key",
    "caldav_password",
    "app_password_hash",
    "session_secret",
    "vapid_private_key",
    "ntfy_token",
)


@pytest.mark.parametrize("field", SECRET_FIELDS)
def test_secrets_are_secretstr_and_hidden(field: str, monkeypatch: pytest.MonkeyPatch) -> None:
    plaintext = f"synthetic-{field}-do-not-print-0xC0FFEE"
    monkeypatch.setenv(field.upper(), plaintext)
    s = _settings()
    value = getattr(s, field)
    assert isinstance(value, SecretStr)
    assert value.get_secret_value() == plaintext
    assert plaintext not in repr(s)
    assert plaintext not in str(s)
    assert plaintext not in repr(value)


def test_get_settings_is_cached() -> None:
    assert get_settings() is get_settings()
    get_settings.cache_clear()
    assert isinstance(get_settings(), Settings)
