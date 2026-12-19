"""Application settings, read from environment variables (no prefix) and an optional `.env`."""

from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Storage / locale
    database_url: str = "sqlite:///./data/baseline.db"
    timezone: str = "Europe/Berlin"
    log_level: str = "INFO"
    demo_mode: bool = False

    # Tokens and keys
    ingest_token: SecretStr | None = None
    # Bearer token for /mcp; shorter than 32 characters counts as unset (-> 503).
    mcp_token: SecretStr | None = None
    # Bearer token for /api/* (scripts, tests; the PWA uses the session cookie); < 32 chars -> 503.
    api_token: SecretStr | None = None
    # Optional comma-separated Host header values ("host" or "host:*"); when set, the MCP SDK's
    # DNS-rebinding host check is enabled for exactly these hosts (see app.mcp_server).
    mcp_allowed_hosts: str = ""
    # Bearer token for GET /widget/summary (iOS widgets, ADR 0009); unset or < 32 chars -> 503.
    widget_token: SecretStr | None = None
    anthropic_api_key: SecretStr | None = None

    # Ingest: maximum accepted request body size in bytes (larger bodies → 413)
    ingest_max_bytes: int = 10_000_000

    # Agent scheduler (ADR 0005): false -> no background jobs (tests, one-off scripts).
    scheduler_enabled: bool = True

    # LLM models
    coach_model: str = "claude-sonnet-5-5"
    cheap_model: str = "claude-haiku-5-5"
    # LLM client: timeout per request in seconds (a local model may first have to load) and
    # whether to send ``thinking: disabled`` (local thinking models would otherwise spend the
    # small ``max_tokens`` budget on reasoning). The endpoint comes from ``ANTHROPIC_BASE_URL``,
    # which the SDK reads itself (docs/setup-ollama.md).
    llm_timeout_seconds: float = 60.0
    llm_disable_thinking: bool = False

    # CalDAV (comma-separated calendar lists, parsed by the consumer)
    caldav_url: str | None = None
    caldav_user: str | None = None
    caldav_password: SecretStr | None = None
    caldav_calendars: str = ""
    work_calendars: str = ""

    # PWA login (ADR 0004): Argon2 hash of the single password; HMAC key of the session cookie
    # (shorter than 32 characters counts as unset -> login answers 503).
    app_password_hash: SecretStr | None = None
    session_secret: SecretStr | None = None
    # Directory of the built PWA served at "/" (empty or missing -> not served).
    web_dist_dir: str = "/app/web"
    # Session cookie is always `Secure`; set COOKIE_INSECURE=true only for local plain http (E2E).
    cookie_insecure: bool = False

    # Push
    vapid_public_key: str | None = None
    vapid_private_key: SecretStr | None = None
    vapid_subject: str | None = None
    ntfy_url: str | None = None
    ntfy_topic: str | None = None
    # Access token of the ntfy publisher user (ntfy runs with deny-all default access).
    ntfy_token: SecretStr | None = None


def parse_csv(value: str | None) -> list[str]:
    """Split a comma-separated setting into trimmed, non-empty entries (order kept)."""
    if not value:
        return []
    return [part.strip() for part in value.split(",") if part.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
