"""Anthropic client factory, injectable as FastAPI dependency (tests override it).

SDK: anthropic 2.17.0, synchronous ``anthropic.Anthropic``.
https://docs.claude.com/en/api/client-sdks
"""

from functools import lru_cache
from typing import Any

import anthropic
from fastapi import HTTPException, status

from app.config import get_settings

CLIENT_MAX_RETRIES = 1
# Appended to the last user turn of the final, tool-less round. ``tool_choice: none`` alone is
# not honoured by every Anthropic-compatible server (Ollama lists ``tool_choice`` as unsupported,
# https://docs.ollama.com/api/anthropic-compatibility), so the model is also told in words.
FINAL_ROUND_NOTE = "Keine weiteren Tool-Aufrufe mehr: antworte jetzt mit den vorhandenen Daten."


@lru_cache
def _build_client(api_key: str, timeout: float) -> anthropic.Anthropic:
    return anthropic.Anthropic(api_key=api_key, timeout=timeout, max_retries=CLIENT_MAX_RETRIES)


def _client_for(api_key: str) -> anthropic.Anthropic:
    return _build_client(api_key, get_settings().llm_timeout_seconds)


def request_options() -> dict[str, Any]:
    """Extra ``messages.stream`` arguments every LLM call carries (``LLM_DISABLE_THINKING``)."""
    if get_settings().llm_disable_thinking:
        return {"thinking": {"type": "disabled"}}
    return {}


def final_round(kwargs: dict[str, Any]) -> None:
    """Turn ``kwargs`` into the last call of a tool loop: no tools may be called any more.

    ``tools`` stay (the API requires them while messages hold tool blocks); ``tool_choice`` none
    plus a short note on the last user turn. ``messages`` is copied, the caller's list is kept.
    """
    kwargs["tool_choice"] = {"type": "none"}
    messages = list(kwargs["messages"])
    if messages and messages[-1]["role"] == "user":
        last = messages[-1]
        content = last["content"]
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else list(content)
        blocks.append({"type": "text", "text": FINAL_ROUND_NOTE})
        messages[-1] = {**last, "content": blocks}
    kwargs["messages"] = messages


def get_llm_client() -> anthropic.Anthropic:
    """The shared client; 503 if ``ANTHROPIC_API_KEY`` is not configured."""
    key = get_settings().anthropic_api_key
    value = key.get_secret_value() if key is not None else ""
    if not value:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="coach not configured"
        )
    return _client_for(value)


def build_client_or_none() -> anthropic.Anthropic | None:
    """The shared client, or ``None`` without ``ANTHROPIC_API_KEY`` (background jobs skip then)."""
    key = get_settings().anthropic_api_key
    value = key.get_secret_value() if key is not None else ""
    return _client_for(value) if value else None
