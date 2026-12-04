"""F4 (plan M6, brief §11/§13): Web Push delivery (pywebpush, VAPID) and its SSRF guards.

Expected values come from the plan ("Web Push"): send to all subscriptions; 404/410 -> delete the
subscription; every other failure is only counted/logged (no content in logs); endpoint must be
https with a host on the allow-list (``fcm.googleapis.com``, ``*.push.services.mozilla.com``,
``*.push.apple.com``, ``*.notify.windows.com``); DNS must not resolve to private, loopback,
link-local or tailnet ranges; no redirects; timeout 10 s; TTL 6 h; VAPID not configured -> channel
skipped. Two layers are used: ``FakePush`` replaces ``pywebpush.webpush`` (what is passed), and
for wire-level properties (TTL header, timeout, redirects, JWT audience) the real pywebpush runs
against a faked ``requests`` HTTP adapter (no socket is ever opened).
Web Push protocol: RFC 8030 (TTL), RFC 8291 (encryption), RFC 8292 (VAPID).
"""

from __future__ import annotations

import base64
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import PushSubscription
from app.notify.dispatch import send_notification
from tests.notify.helpers import (
    APPLE,
    FCM,
    KEYS,
    MOZILLA,
    VAPID_PRIVATE,
    VAPID_SUBJECT,
    WINDOWS,
    FakeDns,
    FakePush,
    add_subscription,
    configure_vapid,
    generate_subscription,
    generate_vapid_private_key,
    local,
    make_response,
    module,
    push_error,
    set_env,
)

NOW = local(2026, 12, 3, 12, 0)  # outside the default quiet window


def _send(session: Session, title: str = "Titel", body: str = "Text", url: str = "/#coach") -> Any:
    return send_notification(session, title=title, body=body, url=url, now=NOW, kind="test")


def _endpoints(session: Session) -> set[str]:
    session.expire_all()
    return {row.endpoint for row in session.scalars(select(PushSubscription))}


# --- delivery ------------------------------------------------------------------------------


def test_sends_to_every_subscription(session: Session, vapid: None, push: FakePush) -> None:
    for endpoint in (FCM, MOZILLA, APPLE, WINDOWS):
        add_subscription(session, endpoint)
    result = _send(session, "Morgen-Briefing", "Heute ruhig angehen.", "/#heute")
    assert result.sent_webpush == 4
    assert result.sent_ntfy == 0
    assert result.suppressed_quiet is False
    assert sorted(push.endpoints) == sorted([FCM, MOZILLA, APPLE, WINDOWS])
    for payload in push.payloads:
        assert payload == {
            "title": "Morgen-Briefing",
            "body": "Heute ruhig angehen.",
            "url": "/#heute",
        }


def test_call_carries_subscription_keys_and_vapid_identity(
    session: Session, vapid: None, push: FakePush
) -> None:
    add_subscription(session, FCM, KEYS)
    _send(session)
    (call,) = push.calls
    assert call.subscription_info["endpoint"] == FCM
    assert call.subscription_info["keys"] == KEYS
    key = call.vapid_private_key
    assert (key.get_secret_value() if hasattr(key, "get_secret_value") else key) == VAPID_PRIVATE
    assert call.vapid_claims is not None
    assert call.vapid_claims["sub"] == VAPID_SUBJECT


def test_no_subscriptions_means_zero(session: Session, vapid: None, push: FakePush) -> None:
    result = _send(session)
    assert (result.sent_webpush, result.sent_ntfy, result.suppressed_quiet) == (0, 0, False)
    assert push.calls == []


@pytest.mark.parametrize("missing", ["vapid_private_key", "vapid_subject"])
def test_vapid_not_configured_skips_the_channel(
    session: Session, monkeypatch: pytest.MonkeyPatch, push: FakePush, missing: str
) -> None:
    configure_vapid(monkeypatch)
    set_env(monkeypatch, **{missing: None})
    add_subscription(session, FCM)
    result = _send(session)
    assert result.sent_webpush == 0
    assert push.calls == []
    assert _endpoints(session) == {FCM}  # nothing is deleted just because the channel is off


# --- failures ------------------------------------------------------------------------------


@pytest.mark.parametrize("status", [404, 410])
def test_gone_subscription_is_deleted(
    session: Session, vapid: None, push: FakePush, status: int
) -> None:
    add_subscription(session, FCM)
    add_subscription(session, MOZILLA)
    push.outcomes[FCM] = status
    result = _send(session)
    assert result.sent_webpush == 1
    assert _endpoints(session) == {MOZILLA}


@pytest.mark.parametrize("status", [400, 401, 403, 413, 429, 500, 502, 503])
def test_other_http_errors_keep_the_subscription(
    session: Session, vapid: None, push: FakePush, status: int
) -> None:
    add_subscription(session, FCM)
    push.outcomes[FCM] = status
    result = _send(session)
    assert result.sent_webpush == 0
    assert _endpoints(session) == {FCM}


def test_network_errors_keep_the_subscription_and_do_not_stop_the_others(
    session: Session, vapid: None, push: FakePush
) -> None:
    requests = module("requests")
    add_subscription(session, FCM)
    add_subscription(session, MOZILLA)
    add_subscription(session, APPLE)
    push.outcomes[FCM] = requests.exceptions.ConnectTimeout("t")
    push.outcomes[MOZILLA] = requests.exceptions.ConnectionError("c")
    result = _send(session)
    assert result.sent_webpush == 1  # only APPLE
    assert sorted(push.endpoints) == sorted([FCM, MOZILLA, APPLE])
    assert _endpoints(session) == {FCM, MOZILLA, APPLE}


def test_unexpected_exception_is_contained(session: Session, vapid: None, push: FakePush) -> None:
    add_subscription(session, FCM)
    add_subscription(session, MOZILLA)
    push.outcomes[FCM] = RuntimeError("boom")
    assert _send(session).sent_webpush == 1


def test_exception_without_response_is_not_a_deletion(
    session: Session, vapid: None, push: FakePush
) -> None:
    pywebpush = module("pywebpush")
    add_subscription(session, FCM)
    push.outcomes[FCM] = pywebpush.WebPushException("no response attached")
    assert _send(session).sent_webpush == 0
    assert _endpoints(session) == {FCM}


def test_failures_do_not_log_content_endpoints_or_keys(
    session: Session, vapid: None, push: FakePush, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    add_subscription(session, FCM)
    add_subscription(session, MOZILLA)
    add_subscription(session, APPLE)
    push.outcomes[FCM] = 410
    push.outcomes[MOZILLA] = 500
    push.outcomes[APPLE] = RuntimeError(f"failed for {APPLE} with {KEYS['auth']}")
    _send(session, "GEHEIMER-TITEL-4711", "GEHEIMER-TEXT-0815")
    text = caplog.text
    for secret in (
        "GEHEIMER-TITEL-4711",
        "GEHEIMER-TEXT-0815",
        "SECRETPATH",
        KEYS["auth"],
        KEYS["p256dh"],
        VAPID_PRIVATE,
    ):
        assert secret not in text


# --- endpoint allow-list / SSRF ---------------------------------------------------------------


@pytest.mark.parametrize(
    "endpoint",
    [
        FCM,
        MOZILLA,
        APPLE,
        WINDOWS,
        "https://web.push.apple.com/abc",
        "https://api.push.apple.com/3/device/abc",
        "https://autopush.push.services.mozilla.com/wpush/v1/abc",
        "https://updates.push.services.mozilla.com/wpush/v2/abc",
        "https://db5p.notify.windows.com/w/?token=abc",
        "https://FCM.GoogleAPIs.com/fcm/send/abc",
    ],
)
def test_allow_listed_hosts_are_used(
    session: Session, vapid: None, push: FakePush, endpoint: str
) -> None:
    add_subscription(session, endpoint)
    assert _send(session).sent_webpush == 1
    assert push.endpoints == [endpoint]


@pytest.mark.parametrize(
    "endpoint",
    [
        "https://push.example.invalid/send/abc123",
        "https://evil.example.com/fcm/send/abc",
        "https://fcm.googleapis.com.evil.example/fcm/send/abc",
        "https://evil-fcm.googleapis.com/fcm/send/abc",
        "https://evil.fcm.googleapis.com/fcm/send/abc",
        "https://googleapis.com/fcm/send/abc",
        "https://notpush.apple.com/abc",
        "https://web.push.apple.com.evil.example/abc",
        "https://evilpush.services.mozilla.com/abc",
        "https://push.services.mozilla.com.evil.example/abc",
        "https://notnotify.windows.com/abc",
        "https://evil.example/fcm.googleapis.com/abc",
        "https://fcm.googleapis.com@evil.example/abc",
        "http://fcm.googleapis.com/fcm/send/abc",
        "ftp://fcm.googleapis.com/abc",
        "https://127.0.0.1/abc",
        "https://localhost/abc",
        "https://[::1]/abc",
        "https://10.0.0.5/abc",
        "https://169.254.169.254/latest/meta-data",
        "https://100.100.100.100/abc",
    ],
)
def test_other_endpoints_are_never_contacted(
    session: Session, vapid: None, push: FakePush, endpoint: str
) -> None:
    add_subscription(session, endpoint)
    result = _send(session)
    assert result.sent_webpush == 0
    assert push.calls == []
    assert _endpoints(session) == {endpoint}  # only 404/410 delete a subscription


def test_blocked_endpoint_does_not_stop_the_valid_ones(
    session: Session, vapid: None, push: FakePush
) -> None:
    add_subscription(session, "https://evil.example.com/x")
    add_subscription(session, FCM)
    assert _send(session).sent_webpush == 1
    assert push.endpoints == [FCM]


# --- wire level with the real pywebpush ---------------------------------------------------------


@dataclass
class WireCall:
    url: str
    headers: dict[str, str]
    body: bytes
    timeout: Any


@dataclass
class Wire:
    calls: list[WireCall] = field(default_factory=list)
    status: int = 201
    location: str | None = None
    error: Exception | None = None


@pytest.fixture
def wire(monkeypatch: pytest.MonkeyPatch) -> Wire:
    """Real pywebpush, real ``requests`` session logic, but the HTTP adapter is a fake."""
    adapters = module("requests.adapters")
    structures = module("requests.structures")
    state = Wire()

    def send(_self: Any, request: Any, **kwargs: Any) -> Any:
        body = request.body or b""
        state.calls.append(
            WireCall(
                str(request.url),
                {str(k).lower(): str(v) for k, v in request.headers.items()},
                body if isinstance(body, bytes) else str(body).encode(),
                kwargs.get("timeout"),
            )
        )
        if state.error is not None:
            raise state.error
        response = make_response(state.status)
        response.url = request.url
        response.request = request
        response.raw = None
        response.headers = structures.CaseInsensitiveDict(
            {"Location": state.location} if state.location else {}
        )
        return response

    monkeypatch.setattr(adapters.HTTPAdapter, "send", send)
    return state


@pytest.fixture
def real_vapid(monkeypatch: pytest.MonkeyPatch) -> None:
    configure_vapid(monkeypatch, private=generate_vapid_private_key())


def _add_real_subscription(session: Session, endpoint: str) -> None:
    info = generate_subscription(endpoint)
    add_subscription(session, endpoint, info["keys"])


def _jwt_claims(authorization: str) -> dict[str, Any]:
    match = re.search(r"t=([\w-]+\.[\w-]+)\.[\w-]+", authorization)
    assert match, authorization
    segment = match.group(1).split(".")[1]
    segment += "=" * (-len(segment) % 4)
    claims: dict[str, Any] = json.loads(base64.urlsafe_b64decode(segment))
    return claims


def test_wire_ttl_timeout_and_encryption(session: Session, real_vapid: None, wire: Wire) -> None:
    _add_real_subscription(session, FCM)
    result = _send(session, "GEHEIMER-TITEL-4711", "GEHEIMER-TEXT-0815")
    assert result.sent_webpush == 1
    (call,) = wire.calls
    assert call.url == FCM
    assert call.headers["ttl"] == "21600"  # 6 h
    timeouts = call.timeout if isinstance(call.timeout, tuple) else (call.timeout,)
    assert timeouts and all(t == 10 for t in timeouts)
    assert call.headers["content-encoding"] == "aes128gcm"
    assert call.headers["authorization"].lower().startswith("vapid ")
    assert b"GEHEIMER" not in call.body  # the payload is encrypted (RFC 8291)


def test_wire_vapid_audience_is_per_endpoint(
    session: Session, real_vapid: None, wire: Wire
) -> None:
    """pywebpush mutates the claims dict it is given; sharing it would send a wrong ``aud``."""
    _add_real_subscription(session, FCM)
    _add_real_subscription(session, MOZILLA)
    assert _send(session).sent_webpush == 2
    audiences = {c.url: _jwt_claims(c.headers["authorization"])["aud"] for c in wire.calls}
    assert audiences[FCM] == "https://fcm.googleapis.com"
    assert audiences[MOZILLA] == "https://updates.push.services.mozilla.com"
    for call in wire.calls:
        assert _jwt_claims(call.headers["authorization"])["sub"] == VAPID_SUBJECT


@pytest.mark.parametrize("status", [301, 302, 307, 308])
@pytest.mark.parametrize(
    "location",
    ["https://169.254.169.254/latest/meta-data", "https://updates.push.services.mozilla.com/x"],
)
def test_wire_redirects_are_not_followed(
    session: Session, real_vapid: None, wire: Wire, status: int, location: str
) -> None:
    _add_real_subscription(session, FCM)
    wire.status = status
    wire.location = location
    result = _send(session)
    assert result.sent_webpush == 0
    assert [c.url for c in wire.calls] == [FCM]  # exactly one request, the Location is never hit
    assert _endpoints(session) == {FCM}


def test_wire_timeout_is_contained(session: Session, real_vapid: None, wire: Wire) -> None:
    requests = module("requests")
    _add_real_subscription(session, FCM)
    _add_real_subscription(session, MOZILLA)
    wire.error = requests.exceptions.ReadTimeout("synthetic timeout")
    result = _send(session)
    assert result.sent_webpush == 0
    assert len(wire.calls) == 2  # the second subscription is still tried
    assert _endpoints(session) == {FCM, MOZILLA}


def test_wire_gone_deletes_with_the_real_library(
    session: Session, real_vapid: None, wire: Wire
) -> None:
    _add_real_subscription(session, FCM)
    wire.status = 410
    assert _send(session).sent_webpush == 0
    assert _endpoints(session) == set()


def test_push_error_helper_matches_the_library_contract() -> None:
    """Guard for the fakes above: pywebpush raises for any status > 202 with the response."""
    exc = push_error(410)
    assert exc.response.status_code == 410  # type: ignore[attr-defined]


# --- DNS / private ranges (real pywebpush + real requests/urllib3 stack, faked resolver) ----------
#
# The resolver (``socket.getaddrinfo``) is faked and ``socket.connect`` only records the target and
# refuses. Whatever layer performs the SSRF check (before the call or while connecting), the
# observable contract is: a private/loopback/link-local/tailnet answer is never connected to.


@pytest.fixture
def connects(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    import socket

    attempts: list[Any] = []

    def refuse(_self: socket.socket, address: Any) -> None:
        attempts.append(address)
        raise ConnectionRefusedError(111, "synthetic refusal")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    return attempts


@pytest.mark.parametrize(
    "ip",
    [
        "10.0.0.5",
        "10.255.255.255",
        "172.16.0.1",
        "172.31.255.254",
        "192.168.1.10",
        "127.0.0.1",
        "127.1.2.3",
        "169.254.169.254",
        "100.64.0.1",  # tailnet / CGNAT 100.64.0.0/10
        "100.101.102.103",
        "100.127.255.254",
        "0.0.0.0",  # noqa: S104
        "::1",
        "fe80::1",
        "fd7a:115c:a1e0::1",  # tailnet ULA
        "fc00::1",
        "::ffff:127.0.0.1",
        "::ffff:10.0.0.5",
    ],
)
def test_private_resolution_is_never_connected_to(
    session: Session, real_vapid: None, connects: list[Any], dns: FakeDns, ip: str
) -> None:
    _add_real_subscription(session, FCM)
    dns.answers["fcm.googleapis.com"] = (ip,)
    result = _send(session)
    assert result.sent_webpush == 0
    assert connects == []
    assert _endpoints(session) == {FCM}


def test_one_private_answer_among_public_ones_is_refused(
    session: Session, real_vapid: None, connects: list[Any], dns: FakeDns
) -> None:
    _add_real_subscription(session, FCM)
    dns.answers["fcm.googleapis.com"] = ("8.8.8.8", "10.0.0.5")
    assert _send(session).sent_webpush == 0
    assert all(address[0] != "10.0.0.5" for address in connects)


def test_dns_failure_is_contained_and_not_a_deletion(
    session: Session, real_vapid: None, connects: list[Any], dns: FakeDns
) -> None:
    import socket

    _add_real_subscription(session, FCM)
    _add_real_subscription(session, MOZILLA)
    dns.answers["fcm.googleapis.com"] = socket.gaierror("synthetic")
    assert _send(session).sent_webpush == 0
    assert _endpoints(session) == {FCM, MOZILLA}


@pytest.mark.parametrize("ip", ["8.8.8.8", "142.250.74.14"])
def test_public_resolution_is_connected_on_port_443(
    session: Session, real_vapid: None, connects: list[Any], dns: FakeDns, ip: str
) -> None:
    """A public answer passes the guard: the connection goes to that address (then refused)."""
    _add_real_subscription(session, FCM)
    dns.answers["fcm.googleapis.com"] = (ip,)
    result = _send(session)
    assert result.sent_webpush == 0  # the faked socket refuses
    assert [(a[0], a[1]) for a in connects] == [(ip, 443)]
    assert _endpoints(session) == {FCM}  # connection errors never delete a subscription
