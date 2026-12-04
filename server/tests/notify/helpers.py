"""Fakes and helpers for the M6 push tests (docs/loop/m6-plan.md F3/F4, brief §11, §13).

Everything here is synthetic and offline:

* ``FakePush`` replaces ``pywebpush.webpush`` (https://github.com/web-push-libs/pywebpush). Failures
  are real ``pywebpush.WebPushException`` objects carrying a real ``requests.Response``.
* ``FakeHttp`` replaces the *transport* of httpx (``httpx.HTTPTransport.handle_request``), so the
  production code may use ``httpx.post`` or ``httpx.Client`` and the request (URL, headers, body,
  timeout extension) is recorded exactly as it would go on the wire.
* ``install_dns`` replaces ``socket.getaddrinfo`` (SSRF check of the endpoint host).
* ``generate_subscription`` / ``generate_vapid_private_key`` create *valid* Web Push key material
  (RFC 8291 ``p256dh`` = uncompressed P-256 point, ``auth`` = 16 bytes, both base64url; RFC 8292
  VAPID private key = raw 32 byte scalar, base64url) so the real pywebpush can encrypt/sign.
* ``requests`` and ``pywebpush`` are imported dynamically: both ship no type information.
"""

from __future__ import annotations

import base64
import importlib
import ipaddress
import json
import os
import socket
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models import PushSubscription

BERLIN = ZoneInfo("Europe/Berlin")

VAPID_PUBLIC = "BSyntheticVapidPublicKeyForTestsOnly-0123456789abcdefghijklmnopqrstuvwxyz"
VAPID_PRIVATE = "synthetic-vapid-private-key-not-a-secret-0123456789"
VAPID_SUBJECT = "mailto:push-test@example.invalid"
NTFY_URL = "https://ntfy.example.test"
NTFY_TOPIC = "synthetic-topic-7f3a"
NTFY_TOKEN = "tk_synthetic_ntfy_token_not_a_secret"  # noqa: S105

# Allow-listed Web Push hosts (plan M6 "Web Push"), one concrete example each.
FCM = "https://fcm.googleapis.com/fcm/send/SECRETPATH-fcm-0001"
MOZILLA = "https://updates.push.services.mozilla.com/wpush/v2/SECRETPATH-moz-0002"
APPLE = "https://web.push.apple.com/SECRETPATH-apple-0003"
WINDOWS = "https://wns2-par02p.notify.windows.com/w/?token=SECRETPATH-wns-0004"

PUBLIC_IPV4 = "8.8.8.8"
PUBLIC_IPV6 = "2001:4860:4860::8888"

KEYS = {"p256dh": "BPsyntheticP256dhKeyForTestsOnly-0123456789", "auth": "syntheticAuthSecret01"}


def local(
    year: int, month: int, day: int, hour: int = 0, minute: int = 0, second: int = 0
) -> datetime:
    """Berlin wall-clock time as an aware UTC datetime (never use a non-existing local time)."""
    return datetime(year, month, day, hour, minute, second, tzinfo=BERLIN).astimezone(UTC)


def utc(
    year: int, month: int, day: int, hour: int = 0, minute: int = 0, second: int = 0
) -> datetime:
    return datetime(year, month, day, hour, minute, second, tzinfo=UTC)


def module(name: str) -> Any:
    return importlib.import_module(name)


def b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def generate_subscription(endpoint: str) -> dict[str, Any]:
    """A valid PushSubscription JSON (RFC 8291 key material) for ``endpoint``."""
    key = ec.generate_private_key(ec.SECP256R1())
    point = key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    return {"endpoint": endpoint, "keys": {"p256dh": b64url(point), "auth": b64url(os.urandom(16))}}


def generate_vapid_private_key() -> str:
    key = ec.generate_private_key(ec.SECP256R1())
    return b64url(key.private_numbers().private_value.to_bytes(32, "big"))


def set_env(monkeypatch: pytest.MonkeyPatch, **values: str | None) -> None:
    """Set (or with ``None`` delete) settings env vars and drop the settings cache."""
    for name, value in values.items():
        if value is None:
            monkeypatch.delenv(name.upper(), raising=False)
        else:
            monkeypatch.setenv(name.upper(), value)
    get_settings.cache_clear()


def configure_vapid(monkeypatch: pytest.MonkeyPatch, private: str = VAPID_PRIVATE) -> None:
    set_env(
        monkeypatch,
        vapid_public_key=VAPID_PUBLIC,
        vapid_private_key=private,
        vapid_subject=VAPID_SUBJECT,
    )


def configure_ntfy(monkeypatch: pytest.MonkeyPatch, token: str | None = NTFY_TOKEN) -> None:
    set_env(monkeypatch, ntfy_url=NTFY_URL, ntfy_topic=NTFY_TOPIC, ntfy_token=token)


def add_subscription(
    session: Session, endpoint: str = FCM, keys: dict[str, str] | None = None
) -> None:
    session.add(PushSubscription(endpoint=endpoint, keys=dict(keys or KEYS)))
    session.commit()


# --- DNS -----------------------------------------------------------------------------------


def addrinfo(*ips: str, port: int = 443) -> list[tuple[Any, ...]]:
    """``socket.getaddrinfo`` result for the given literal IPs."""
    result: list[tuple[Any, ...]] = []
    for ip in ips:
        family = socket.AF_INET6 if ":" in ip else socket.AF_INET
        sockaddr: tuple[Any, ...] = (ip, port, 0, 0) if family == socket.AF_INET6 else (ip, port)
        result.append((family, socket.SOCK_STREAM, 6, "", sockaddr))
    return result


class FakeDns:
    """Replacement for ``socket.getaddrinfo``; ``answers`` maps host -> IPs or an exception."""

    def __init__(self) -> None:
        self.default: tuple[str, ...] = (PUBLIC_IPV4,)
        self.answers: dict[str, tuple[str, ...] | Exception] = {}
        self.queried: list[str] = []

    def __call__(
        self, host: Any, port: Any = 443, *_args: Any, **_kwargs: Any
    ) -> list[tuple[Any, ...]]:
        number = port if isinstance(port, int) else 443
        name = str(host).lower()
        self.queried.append(name)
        if name == "localhost":
            return addrinfo("127.0.0.1", port=number)
        try:
            ipaddress.ip_address(name)
        except ValueError:
            pass
        else:  # like the real resolver: an IP literal resolves to itself
            return addrinfo(name, port=number)
        answer = self.answers.get(name, self.default)
        if isinstance(answer, Exception):
            raise answer
        return addrinfo(*answer, port=number)


def install_dns(monkeypatch: pytest.MonkeyPatch) -> FakeDns:
    dns = FakeDns()
    monkeypatch.setattr(socket, "getaddrinfo", dns)
    return dns


def block_network(monkeypatch: pytest.MonkeyPatch, allow_loopback: bool = False) -> None:
    original = socket.socket.connect

    def refuse(self: socket.socket, address: Any) -> None:
        host = address[0] if isinstance(address, tuple) else ""
        if allow_loopback and host in ("127.0.0.1", "::1", "localhost"):
            return original(self, address)
        raise AssertionError("network access in a push/agent test")

    monkeypatch.setattr(socket.socket, "connect", refuse)


# --- Web Push ------------------------------------------------------------------------------


def make_response(status: int) -> Any:
    requests = module("requests")
    response = requests.Response()
    response.status_code = status
    response._content = b""
    response._content_consumed = True
    return response


def push_error(status: int) -> Exception:
    """``WebPushException`` as raised by pywebpush for a non-2xx answer of the push service."""
    pywebpush = module("pywebpush")
    exc: Exception = pywebpush.WebPushException(
        f"Push failed: {status}", response=make_response(status)
    )
    return exc


@dataclass
class PushCall:
    subscription_info: dict[str, Any]
    data: str | None
    vapid_private_key: Any
    vapid_claims: dict[str, Any] | None
    kwargs: dict[str, Any]

    @property
    def endpoint(self) -> str:
        return str(self.subscription_info["endpoint"])

    @property
    def payload(self) -> dict[str, Any]:
        assert self.data is not None
        parsed: dict[str, Any] = json.loads(self.data)
        return parsed


@dataclass
class FakePush:
    """Stand-in for ``pywebpush.webpush``; ``outcomes`` maps endpoint -> status int or exception."""

    calls: list[PushCall] = field(default_factory=list)
    outcomes: dict[str, int | Exception] = field(default_factory=dict)
    default: int | Exception = 201

    def __call__(
        self,
        subscription_info: dict[str, Any] | None = None,
        data: str | None = None,
        vapid_private_key: Any = None,
        vapid_claims: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> Any:
        info = dict(subscription_info or {})
        self.calls.append(PushCall(info, data, vapid_private_key, vapid_claims, dict(kwargs)))
        outcome = self.outcomes.get(str(info.get("endpoint")), self.default)
        if isinstance(outcome, Exception):
            raise outcome
        if outcome > 202:  # pywebpush raises for every status above 202
            raise push_error(outcome)
        return make_response(outcome)

    @property
    def endpoints(self) -> list[str]:
        return [c.endpoint for c in self.calls]

    @property
    def payloads(self) -> list[dict[str, Any]]:
        return [c.payload for c in self.calls]


def install_fake_push(monkeypatch: pytest.MonkeyPatch) -> FakePush:
    """Replace ``pywebpush.webpush`` and every ``app.*`` module-level name bound to it."""
    pywebpush = module("pywebpush")
    original = pywebpush.webpush
    fake = FakePush()
    monkeypatch.setattr(pywebpush, "webpush", fake)
    for name, mod in list(sys.modules.items()):
        if (name == "app" or name.startswith("app.")) and mod is not None:
            for attr, value in list(vars(mod).items()):
                if value is original:
                    monkeypatch.setattr(mod, attr, fake)
    return fake


# --- httpx (ntfy) ---------------------------------------------------------------------------


@dataclass
class HttpCall:
    method: str
    url: str
    headers: dict[str, str]
    content: bytes
    timeout: dict[str, float | None]


@dataclass
class FakeHttp:
    calls: list[HttpCall] = field(default_factory=list)
    outcomes: dict[str, int | Exception] = field(default_factory=dict)
    default: int | Exception = 200

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(
            HttpCall(
                method=request.method,
                url=str(request.url),
                headers={k.lower(): v for k, v in request.headers.items()},
                content=request.content,
                timeout=dict(request.extensions.get("timeout", {})),
            )
        )
        outcome = self.outcomes.get(str(request.url), self.default)
        if isinstance(outcome, Exception):
            raise outcome
        return httpx.Response(outcome, request=request, content=b"{}")


def install_fake_http(monkeypatch: pytest.MonkeyPatch) -> FakeHttp:
    fake = FakeHttp()

    def sync_handler(_self: Any, request: httpx.Request) -> httpx.Response:
        return fake.handle(request)

    async def async_handler(_self: Any, request: httpx.Request) -> httpx.Response:
        return fake.handle(request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", sync_handler)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", async_handler)
    return fake


def header_text(value: str) -> str:
    """Decode an HTTP header value that may be RFC 2047 encoded (ntfy accepts ``=?UTF-8?B?..?=``).

    https://docs.ntfy.sh/publish/#publish-as-json (header encoding note)
    """
    from email.header import decode_header, make_header

    return str(make_header(decode_header(value)))


def quiet_http_loggers() -> None:
    """Mirror ``app.main``: HTTP client libraries log request URLs at INFO; the app pins them."""
    import logging

    for name in ("httpx", "httpcore", "urllib3", "requests"):
        logging.getLogger(name).setLevel(logging.WARNING)


Predicate = Callable[[Any], bool]


def simple_namespace(**kwargs: Any) -> SimpleNamespace:
    return SimpleNamespace(**kwargs)
