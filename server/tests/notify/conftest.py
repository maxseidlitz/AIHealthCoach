"""Fixtures for the M6 notify tests: no network, DNS/Web Push/ntfy are fakes (see helpers)."""

from __future__ import annotations

import pytest

from tests.notify.helpers import (
    FakeDns,
    FakeHttp,
    FakePush,
    block_network,
    configure_ntfy,
    configure_vapid,
    install_dns,
    install_fake_http,
    install_fake_push,
    quiet_http_loggers,
)


@pytest.fixture(autouse=True)
def _offline(monkeypatch: pytest.MonkeyPatch) -> None:
    # The sandbox may route HTTPS through a proxy; tests must see the direct connection path.
    for name in (
        "HTTPS_PROXY",
        "https_proxy",
        "HTTP_PROXY",
        "http_proxy",
        "ALL_PROXY",
        "all_proxy",
    ):
        monkeypatch.delenv(name, raising=False)
    block_network(monkeypatch)
    quiet_http_loggers()


@pytest.fixture(autouse=True)
def dns(monkeypatch: pytest.MonkeyPatch) -> FakeDns:
    """Every host resolves to a public address unless a test overrides ``dns.answers``."""
    return install_dns(monkeypatch)


@pytest.fixture
def push(monkeypatch: pytest.MonkeyPatch) -> FakePush:
    return install_fake_push(monkeypatch)


@pytest.fixture
def http(monkeypatch: pytest.MonkeyPatch) -> FakeHttp:
    return install_fake_http(monkeypatch)


@pytest.fixture
def vapid(monkeypatch: pytest.MonkeyPatch) -> None:
    configure_vapid(monkeypatch)


@pytest.fixture
def ntfy(monkeypatch: pytest.MonkeyPatch) -> None:
    configure_ntfy(monkeypatch)
