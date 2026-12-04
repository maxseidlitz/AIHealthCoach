"""Anthropic client factory, injectable as FastAPI dependency (tests override it).

SDK: anthropic 2.17.0, synchronous ``anthropic.Anthropic``.
https://docs.claude.com/en/api/client-sdks
"""

from functools import lru_cache

import anthropic
from fastapi import HTTPException, status

from app.config import get_settings

CLIENT_TIMEOUT_SECONDS = 60.0
CLIENT_MAX_RETRIES = 1


@lru_cache
def _build_client(api_key: str) -> anthropic.Anthropic:
    return anthropic.Anthropic(
        api_key=api_key, timeout=CLIENT_TIMEOUT_SECONDS, max_retries=CLIENT_MAX_RETRIES
    )


def get_llm_client() -> anthropic.Anthropic:
    """The shared client; 503 if ``ANTHROPIC_API_KEY`` is not configured."""
    key = get_settings().anthropic_api_key
    value = key.get_secret_value() if key is not None else ""
    if not value:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="coach not configured"
        )
    return _build_client(value)


def build_client_or_none() -> anthropic.Anthropic | None:
    """The shared client, or ``None`` without ``ANTHROPIC_API_KEY`` (background jobs skip then)."""
    key = get_settings().anthropic_api_key
    value = key.get_secret_value() if key is not None else ""
    return _build_client(value) if value else None
