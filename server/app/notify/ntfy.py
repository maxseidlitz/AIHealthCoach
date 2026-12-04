"""ntfy delivery: ``POST {ntfy_url}/{ntfy_topic}``.

API: https://docs.ntfy.sh/publish/ (message = request body, ``Title`` header, access token as
``Authorization: Bearer <token>``, https://docs.ntfy.sh/publish/#access-tokens). Non-ASCII header
values use RFC 2047 encoded words (https://docs.ntfy.sh/publish/#message-title).

``ntfy_url`` is operator configuration (typically the internal compose service, plain http), so
it is not run through the push-service allowlist; redirects are not followed. Nothing about the
message is logged.
"""

from __future__ import annotations

import base64
import logging
from urllib.parse import quote, urlsplit

import httpx

from app.config import get_settings

log = logging.getLogger(__name__)

TIMEOUT_SECONDS = 10.0
PLAIN_HTTP_HOSTS = ("ntfy", "localhost", "127.0.0.1")


def ntfy_configured() -> bool:
    s = get_settings()
    return bool(s.ntfy_url and s.ntfy_topic)


def _header_value(text: str) -> str:
    """Single-line header value; RFC 2047 base64 word if it is not plain ASCII."""
    line = " ".join(text.split())
    if line.isascii():
        return line
    return "=?UTF-8?B?" + base64.b64encode(line.encode()).decode("ascii") + "?="


def send_ntfy(title: str, body: str) -> int:
    """Publish one message. Returns 1 on success, 0 if not configured or on any failure."""
    settings = get_settings()
    if not (settings.ntfy_url and settings.ntfy_topic):
        return 0
    base = settings.ntfy_url.strip().rstrip("/")
    if urlsplit(base).scheme not in ("http", "https"):
        log.warning("ntfy url has an unsupported scheme")
        return 0
    headers = {"Title": _header_value(title)}
    if settings.ntfy_token is not None and settings.ntfy_token.get_secret_value():
        headers["Authorization"] = f"Bearer {settings.ntfy_token.get_secret_value()}"
        parts = urlsplit(base)
        if parts.scheme == "http" and parts.hostname not in PLAIN_HTTP_HOSTS:
            log.warning("ntfy token is sent over plain http to a non-local host")
    try:
        with httpx.Client(
            timeout=TIMEOUT_SECONDS, follow_redirects=False, trust_env=False
        ) as client:
            response = client.post(
                f"{base}/{quote(settings.ntfy_topic, safe='')}",
                content=body.encode(),
                headers=headers,
            )
    except httpx.HTTPError as exc:
        log.warning("ntfy error (%s)", type(exc).__name__)
        return 0
    if response.status_code >= 300:
        log.warning("ntfy failed (status=%d)", response.status_code)
        return 0
    return 1
