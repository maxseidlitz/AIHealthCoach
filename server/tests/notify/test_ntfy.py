"""F4 (plan M6, brief §11): ntfy channel.

Plan "ntfy": ``POST {ntfy_url}/{ntfy_topic}`` with header ``Authorization: Bearer {ntfy_token}``,
``Title`` header, default priority, httpx, timeout 10 s, only if ``ntfy_url`` and ``ntfy_topic`` are
set. The publish API (body = message, headers ``Title``/``Priority``/``Authorization``) is
documented at https://docs.ntfy.sh/publish/. The httpx transport is faked (``FakeHttp``).
"""

from __future__ import annotations

import logging
from typing import Any

import httpx
import pytest
from sqlalchemy.orm import Session

from app.notify.dispatch import send_notification
from tests.notify.helpers import (
    FCM,
    NTFY_TOKEN,
    NTFY_TOPIC,
    NTFY_URL,
    FakeHttp,
    FakePush,
    add_subscription,
    configure_ntfy,
    configure_vapid,
    header_text,
    local,
    set_env,
)

NOW = local(2026, 12, 3, 12, 0)


def _send(session: Session, title: str = "Titel", body: str = "Text", url: str = "/#coach") -> Any:
    return send_notification(session, title=title, body=body, url=url, now=NOW, kind="test")


def test_posts_to_url_and_topic_with_bearer_and_title(
    session: Session, ntfy: None, http: FakeHttp
) -> None:
    result = _send(session, "Morgen-Briefing", "Heute ruhig angehen.", "/#heute")
    assert (result.sent_ntfy, result.sent_webpush, result.suppressed_quiet) == (1, 0, False)
    (call,) = http.calls
    assert call.method == "POST"
    assert call.url == f"{NTFY_URL}/{NTFY_TOPIC}"
    assert call.headers["authorization"] == f"Bearer {NTFY_TOKEN}"
    assert header_text(call.headers["title"]) == "Morgen-Briefing"
    assert call.content.decode() == "Heute ruhig angehen."


def test_default_priority(session: Session, ntfy: None, http: FakeHttp) -> None:
    _send(session)
    assert http.calls[0].headers.get("priority") in (None, "default", "3")


def test_timeout_is_ten_seconds(session: Session, ntfy: None, http: FakeHttp) -> None:
    _send(session)
    timeout = http.calls[0].timeout
    assert timeout, "an explicit timeout is required"
    assert all(value == 10 for value in timeout.values())


@pytest.mark.parametrize("base", [NTFY_URL + "/", NTFY_URL])
def test_trailing_slash_of_the_base_url(
    session: Session, monkeypatch: pytest.MonkeyPatch, http: FakeHttp, base: str
) -> None:
    set_env(monkeypatch, ntfy_url=base, ntfy_topic=NTFY_TOPIC, ntfy_token=NTFY_TOKEN)
    _send(session)
    assert http.calls[0].url == f"{NTFY_URL}/{NTFY_TOPIC}"


def test_base_url_with_a_path_prefix(
    session: Session, monkeypatch: pytest.MonkeyPatch, http: FakeHttp
) -> None:
    set_env(monkeypatch, ntfy_url=NTFY_URL + "/ntfy", ntfy_topic=NTFY_TOPIC, ntfy_token=NTFY_TOKEN)
    _send(session)
    assert http.calls[0].url == f"{NTFY_URL}/ntfy/{NTFY_TOPIC}"


def test_without_token_no_authorization_header(
    session: Session, monkeypatch: pytest.MonkeyPatch, http: FakeHttp
) -> None:
    configure_ntfy(monkeypatch, token=None)
    assert _send(session).sent_ntfy == 1
    assert "authorization" not in http.calls[0].headers


@pytest.mark.parametrize(
    ("url", "topic"),
    [(None, NTFY_TOPIC), (NTFY_URL, None), (None, None), ("", NTFY_TOPIC), (NTFY_URL, "")],
)
def test_incomplete_configuration_skips_the_channel(
    session: Session,
    monkeypatch: pytest.MonkeyPatch,
    http: FakeHttp,
    url: str | None,
    topic: str | None,
) -> None:
    set_env(monkeypatch, ntfy_url=url, ntfy_topic=topic, ntfy_token=NTFY_TOKEN)
    result = _send(session)
    assert (result.sent_ntfy, result.sent_webpush) == (0, 0)
    assert http.calls == []


def test_umlauts_in_title_and_body(session: Session, ntfy: None, http: FakeHttp) -> None:
    result = _send(session, "Erholung fällt aus - Größe", "Schlaf über Plan: größer als üblich.")
    assert result.sent_ntfy == 1
    assert "Schlaf über Plan" in http.calls[0].content.decode("utf-8")


@pytest.mark.parametrize("status", [400, 401, 403, 429, 500, 503])
def test_http_errors_are_not_counted_and_do_not_raise(
    session: Session, ntfy: None, http: FakeHttp, status: int
) -> None:
    http.default = status
    assert _send(session).sent_ntfy == 0


@pytest.mark.parametrize(
    "error",
    [
        httpx.ConnectError("synthetic"),
        httpx.ReadTimeout("synthetic"),
        httpx.ConnectTimeout("synthetic"),
        RuntimeError("synthetic"),
    ],
)
def test_transport_errors_are_contained(
    session: Session, ntfy: None, http: FakeHttp, error: Exception
) -> None:
    http.default = error
    assert _send(session).sent_ntfy == 0


def test_ntfy_failure_does_not_block_web_push(
    session: Session, monkeypatch: pytest.MonkeyPatch, http: FakeHttp, push: FakePush
) -> None:
    configure_ntfy(monkeypatch)
    configure_vapid(monkeypatch)
    add_subscription(session, FCM)
    http.default = httpx.ConnectError("synthetic")
    result = _send(session)
    assert (result.sent_webpush, result.sent_ntfy) == (1, 0)


def test_web_push_failure_does_not_block_ntfy(
    session: Session, monkeypatch: pytest.MonkeyPatch, http: FakeHttp, push: FakePush
) -> None:
    configure_ntfy(monkeypatch)
    configure_vapid(monkeypatch)
    add_subscription(session, FCM)
    push.default = RuntimeError("synthetic")
    result = _send(session)
    assert (result.sent_webpush, result.sent_ntfy) == (0, 1)


def test_ntfy_works_without_any_web_push_subscription(
    session: Session, ntfy: None, http: FakeHttp, push: FakePush
) -> None:
    assert _send(session).sent_ntfy == 1
    assert push.calls == []


def test_failures_and_success_do_not_log_content_url_or_token(
    session: Session, ntfy: None, http: FakeHttp, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    _send(session, "GEHEIMER-TITEL-4711", "GEHEIMER-TEXT-0815")
    http.default = httpx.ConnectError(f"failed {NTFY_URL}/{NTFY_TOPIC} {NTFY_TOKEN}")
    _send(session, "GEHEIMER-TITEL-4711", "GEHEIMER-TEXT-0815")
    for secret in ("GEHEIMER-TITEL-4711", "GEHEIMER-TEXT-0815", NTFY_TOKEN, NTFY_TOPIC):
        assert secret not in caplog.text


# --- fix round 1: transport hardening ---


def test_ntfy_ignores_proxy_environment(
    session: Session, ntfy: None, http: FakeHttp, monkeypatch: pytest.MonkeyPatch
) -> None:
    created: list[bool] = []
    original = httpx.Client.__init__

    def spy(self: httpx.Client, *args: Any, **kwargs: Any) -> None:
        created.append(kwargs.get("trust_env", True))
        original(self, *args, **kwargs)

    monkeypatch.setattr(httpx.Client, "__init__", spy)
    _send(session)
    assert created == [False]


@pytest.mark.parametrize(
    ("url", "warns"),
    [
        ("http://ntfy.example.org", True),
        ("http://192.0.2.7", True),
        ("http://ntfy", False),
        ("http://localhost:8080", False),
        ("http://127.0.0.1", False),
        ("https://ntfy.example.org", False),
    ],
)
def test_token_over_plain_http_to_a_foreign_host_is_warned(
    session: Session,
    http: FakeHttp,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    url: str,
    warns: bool,
) -> None:
    set_env(monkeypatch, ntfy_url=url, ntfy_topic=NTFY_TOPIC, ntfy_token=NTFY_TOKEN)
    with caplog.at_level(logging.WARNING):
        _send(session, "GEHEIMER-TITEL", "GEHEIMER-TEXT")
    assert ("plain http" in caplog.text) is warns
    assert NTFY_TOKEN not in caplog.text and "GEHEIM" not in caplog.text
