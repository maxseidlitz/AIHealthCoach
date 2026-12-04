"""SSRF guard for Web Push delivery.

The endpoint of a push subscription is attacker-influenced data (it is stored from a browser
request), so the server must not POST to arbitrary URLs. Layers, from cheap to authoritative:

1. ``validate_push_endpoint``: https only, no userinfo, port 443, host on the allowlist of
   known push services (FCM, Mozilla autopush, Apple, WNS).
2. ``GuardedAdapter.send``: before every request the host is resolved and *all* addresses must be
   public (not private/loopback/link-local/CGNAT/Tailnet/...).
3. ``GuardedHTTPSConnection._new_conn``: after the TCP connect the *actual* peer address is checked
   again; this closes the DNS-rebinding gap between 2. and the connect (nothing is sent to a
   rejected peer, not even the TLS ClientHello).
4. ``GuardedSession``: redirects are never followed, environment proxies are ignored (a proxy
   would make the peer check meaningless) and TLS verification stays on.

pywebpush performs the HTTP call itself but accepts a ``requests_session``; see
https://github.com/web-push-libs/pywebpush (``webpush(..., requests_session=...)``) and, for the
installed 2.5.0, ``pywebpush.WebPusher.send`` which calls ``session.post(endpoint, timeout=...)``.
Allowed push services: FCM https://firebase.google.com/docs/cloud-messaging/concept-options
(``fcm.googleapis.com``), Mozilla https://mozilla-services.github.io/autopush-rs/
(``*.push.services.mozilla.com``), Apple https://developer.apple.com/documentation/usernotifications/sending-web-push-notifications-in-web-apps-and-browsers
(``web.push.apple.com``), Windows https://learn.microsoft.com/en-us/windows/apps/design/shell/tiles-and-notifications/windows-push-notification-services--wns--overview
(``*.notify.windows.com``).

Residual risks (see also docs/setup-push.md): ``socket.getaddrinfo`` has no timeout; a hostile
resolver could stall a job thread. A push service hostname that is on the allowlist but is
compromised/hijacked is trusted.
"""

from __future__ import annotations

import ipaddress
import socket
from typing import Any
from urllib.parse import urlsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.connection import HTTPSConnection
from urllib3.connectionpool import HTTPSConnectionPool

PUSH_PORT = 443
# Exact hosts and "*.suffix" wildcards (at least one extra label).
ALLOWED_PUSH_HOSTS: tuple[str, ...] = (
    "fcm.googleapis.com",
    "updates.push.services.mozilla.com",
    "*.push.services.mozilla.com",
    "*.push.apple.com",
    "*.notify.windows.com",
)

_BLOCKED_NETWORKS = tuple(
    ipaddress.ip_network(n)
    for n in (
        "0.0.0.0/8",
        "100.64.0.0/10",  # CGNAT, also Tailscale (RFC 6598)
        "192.0.0.0/24",
        "198.18.0.0/15",
        "224.0.0.0/4",
        "240.0.0.0/4",
        "fd7a:115c:a1e0::/48",  # Tailscale IPv6
        "64:ff9b::/96",  # NAT64 (embeds IPv4)
        "64:ff9b:1::/48",
        "2002::/16",  # 6to4 (embeds IPv4)
        "2001::/32",  # Teredo
    )
)


class UnsafeEndpointError(Exception):
    """The push endpoint or the address it resolves to is not allowed. Carries no URL/host."""


def is_allowed_push_host(host: str) -> bool:
    host = host.lower().rstrip(".")
    for pattern in ALLOWED_PUSH_HOSTS:
        if pattern.startswith("*."):
            if host.endswith(pattern[1:]) and len(host) > len(pattern) - 1:
                return True
        elif host == pattern:
            return True
    return False


def validate_push_endpoint(endpoint: str) -> str:
    """Return the host of an acceptable endpoint or raise ``UnsafeEndpointError``."""
    try:
        parts = urlsplit(endpoint)
        port = parts.port
    except ValueError:
        raise UnsafeEndpointError("malformed endpoint") from None
    if parts.scheme != "https" or not parts.hostname:
        raise UnsafeEndpointError("endpoint must be https")
    if parts.username is not None or parts.password is not None:
        raise UnsafeEndpointError("userinfo not allowed")
    if port not in (None, PUSH_PORT):
        raise UnsafeEndpointError("port not allowed")
    if not is_allowed_push_host(parts.hostname):
        raise UnsafeEndpointError("host not on allowlist")
    return parts.hostname


def is_public_address(address: str) -> bool:
    """True only for globally routable unicast addresses (not private/loopback/CGNAT/...)."""
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if not ip.is_global or ip.is_multicast:
        return False
    return not any(ip in net for net in _BLOCKED_NETWORKS if net.version == ip.version)


def resolve_public(host: str, port: int = PUSH_PORT) -> list[str]:
    """Resolve ``host``; every returned address must be public, else ``UnsafeEndpointError``."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        raise UnsafeEndpointError("dns resolution failed") from None
    addresses = sorted({str(info[4][0]) for info in infos})
    if not addresses or not all(is_public_address(a) for a in addresses):
        raise UnsafeEndpointError("host resolves to a non-public address")
    return addresses


class GuardedHTTPSConnection(HTTPSConnection):
    """Rejects a peer that is not a public address right after the TCP connect.

    ``_new_conn`` returns the plain TCP socket before the TLS handshake (urllib3 2.x
    ``connection.py``), so nothing at all is sent to a rejected peer.
    """

    def _new_conn(self) -> socket.socket:
        sock = super()._new_conn()
        peer = str(sock.getpeername()[0])
        if not is_public_address(peer):
            sock.close()
            raise UnsafeEndpointError("peer is not a public address")
        return sock


class GuardedHTTPSConnectionPool(HTTPSConnectionPool):
    ConnectionCls = GuardedHTTPSConnection


class GuardedAdapter(HTTPAdapter):
    """Checks allowlist + DNS before each request; pins the peer check on every new connection."""

    def init_poolmanager(
        self, connections: int, maxsize: int, block: bool = False, **pool_kwargs: Any
    ) -> None:
        super().init_poolmanager(connections, maxsize, block, **pool_kwargs)
        self.poolmanager.pool_classes_by_scheme = {
            **self.poolmanager.pool_classes_by_scheme,
            "https": GuardedHTTPSConnectionPool,
        }

    def send(self, request: requests.PreparedRequest, *args: Any, **kwargs: Any) -> Any:
        host = validate_push_endpoint(request.url or "")
        resolve_public(host)
        return super().send(request, *args, **kwargs)


class GuardedSession(requests.Session):
    """``requests`` session for pywebpush: no redirects, no env proxies, guarded adapter."""

    def __init__(self) -> None:
        super().__init__()
        self.trust_env = False
        self.max_redirects = 0
        adapter = GuardedAdapter(max_retries=0)
        self.mount("https://", adapter)
        self.mount("http://", adapter)  # rejected by validate_push_endpoint in send()

    def request(
        self, method: str, url: str | bytes, *args: Any, **kwargs: Any
    ) -> requests.Response:
        kwargs["allow_redirects"] = False
        kwargs["verify"] = True
        return super().request(method, url, *args, **kwargs)
