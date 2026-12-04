"""F3/F4/F8 (plan M6 "Notify-API"): ``send_notification`` payload rules and bookkeeping.

``send_notification(session, *, title, body, url, now, kind) -> NotifyResult(sent_webpush,
sent_ntfy, suppressed_quiet)``; title <= 60 and body <= 160 characters (truncated), payload
``{title, body, url}``, ``url`` only relative paths (``/#coach``, ``/#heute``), a failing channel
never blocks the other, no content in logs, ``agent_log`` gets ``{kind, channels, counts}``
(metadata only, brief §11/§13).
"""

from __future__ import annotations

import json
import logging
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import AgentLog
from app.notify.dispatch import NotifyResult, send_notification
from tests.notify.helpers import (
    FCM,
    KEYS,
    MOZILLA,
    NTFY_TOKEN,
    NTFY_TOPIC,
    VAPID_PRIVATE,
    FakeHttp,
    FakePush,
    add_subscription,
    configure_ntfy,
    configure_vapid,
    header_text,
    local,
)

NOW = local(2026, 12, 3, 12, 0)


def _send(session: Session, **overrides: Any) -> NotifyResult:
    args: dict[str, Any] = {
        "title": "Titel",
        "body": "Text",
        "url": "/#coach",
        "now": NOW,
        "kind": "test",
    }
    args.update(overrides)
    return send_notification(session, **args)


@pytest.fixture
def both(session: Session, monkeypatch: pytest.MonkeyPatch, push: FakePush, http: FakeHttp) -> None:
    configure_vapid(monkeypatch)
    configure_ntfy(monkeypatch)
    add_subscription(session, FCM)


# --- result --------------------------------------------------------------------------------


def test_no_channel_configured(session: Session, push: FakePush, http: FakeHttp) -> None:
    add_subscription(session, FCM)  # a subscription without VAPID keys is no channel
    result = _send(session)
    assert isinstance(result, NotifyResult)
    assert (result.sent_webpush, result.sent_ntfy, result.suppressed_quiet) == (0, 0, False)
    assert push.calls == []
    assert http.calls == []


def test_both_channels(session: Session, both: None, push: FakePush, http: FakeHttp) -> None:
    result = _send(session)
    assert (result.sent_webpush, result.sent_ntfy, result.suppressed_quiet) == (1, 1, False)


# --- truncation ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("length", "kept_whole"), [(59, True), (60, True), (61, False), (500, False)]
)
def test_title_limit_60(
    session: Session, both: None, push: FakePush, http: FakeHttp, length: int, kept_whole: bool
) -> None:
    title = "T" * length
    _send(session, title=title)
    sent = push.payloads[0]["title"]
    assert len(sent) <= 60
    assert sent.startswith("T" * 50)
    assert (sent == title) is kept_whole
    assert header_text(http.calls[0].headers["title"]) == sent


@pytest.mark.parametrize(
    ("length", "kept_whole"), [(159, True), (160, True), (161, False), (2000, False)]
)
def test_body_limit_160(
    session: Session, both: None, push: FakePush, http: FakeHttp, length: int, kept_whole: bool
) -> None:
    body = "b" * length
    _send(session, body=body)
    sent = push.payloads[0]["body"]
    assert len(sent) <= 160
    assert sent.startswith("b" * 150)
    assert (sent == body) is kept_whole
    assert http.calls[0].content.decode() == sent


def test_limits_count_characters_not_bytes(session: Session, both: None, push: FakePush) -> None:
    _send(session, title="ä" * 60, body="ö" * 160)
    assert push.payloads[0]["title"] == "ä" * 60
    assert push.payloads[0]["body"] == "ö" * 160


def test_payload_has_exactly_title_body_url(session: Session, both: None, push: FakePush) -> None:
    _send(session, title="A", body="B", url="/#heute")
    assert push.payloads == [{"title": "A", "body": "B", "url": "/#heute"}]


# --- url -----------------------------------------------------------------------------------


@pytest.mark.parametrize("url", ["/#coach", "/#heute", "/"])
def test_relative_urls_pass_unchanged(
    session: Session, both: None, push: FakePush, url: str
) -> None:
    _send(session, url=url)
    assert push.payloads[0]["url"] == url


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example/phish",
        "http://evil.example",
        "//evil.example/x",
        "javascript:alert(1)",
        "data:text/html,hi",
        "evil.example/x",
        "",
        "/\\evil.example",
    ],
)
def test_non_relative_urls_never_reach_the_payload(
    session: Session, both: None, push: FakePush, http: FakeHttp, url: str
) -> None:
    """Either rejected (ValueError) or replaced by a safe relative path; never passed through."""
    try:
        _send(session, url=url)
    except ValueError:
        assert push.calls == []
        return
    for payload in push.payloads:
        sent = payload["url"]
        assert sent.startswith("/")
        assert not sent.startswith("//")
        assert "\\" not in sent
        assert "://" not in sent


# --- channel isolation -----------------------------------------------------------------------


def test_unexpected_error_in_one_channel_does_not_block_the_other(
    session: Session, both: None, push: FakePush, http: FakeHttp
) -> None:
    push.default = RuntimeError("boom")
    result = _send(session)
    assert (result.sent_webpush, result.sent_ntfy) == (0, 1)
    push.default = 201
    http.default = RuntimeError("boom")
    result = _send(session)
    assert (result.sent_webpush, result.sent_ntfy) == (1, 0)


def test_counts_are_per_delivery(
    session: Session, both: None, push: FakePush, http: FakeHttp
) -> None:
    add_subscription(session, MOZILLA)
    push.outcomes[MOZILLA] = 500
    result = _send(session)
    assert (result.sent_webpush, result.sent_ntfy) == (1, 1)


# --- agent_log / logging ---------------------------------------------------------------------


def _log_rows(session: Session) -> list[AgentLog]:
    session.expire_all()
    return list(session.scalars(select(AgentLog).order_by(AgentLog.id)))


def test_agent_log_has_kind_channels_counts_and_no_content(
    session: Session, both: None, push: FakePush, http: FakeHttp
) -> None:
    _send(session, title="GEHEIMER-TITEL-4711", body="GEHEIMER-TEXT-0815", kind="hrv_streak")
    rows = _log_rows(session)
    assert rows, "every notification is recorded in agent_log"
    details = [r.detail or "" for r in rows]
    matching = [d for d in details if "hrv_streak" in d]
    assert matching
    parsed = json.loads(matching[-1])
    assert {"kind", "channels", "counts"} <= set(parsed)
    assert parsed["kind"] == "hrv_streak"
    blob = " ".join(f"{r.job} {r.action} {r.detail}" for r in rows)
    for secret in ("GEHEIMER", "SECRETPATH", KEYS["auth"], NTFY_TOKEN, NTFY_TOPIC, VAPID_PRIVATE):
        assert secret not in blob


def test_agent_log_also_for_a_suppressed_notification(
    session: Session, both: None, push: FakePush, http: FakeHttp
) -> None:
    _send(session, now=local(2026, 12, 3, 23, 0), kind="morning_briefing", body="GEHEIM-0815")
    blob = " ".join(f"{r.job} {r.action} {r.detail}" for r in _log_rows(session))
    assert "morning_briefing" in blob
    assert "GEHEIM" not in blob


def test_logs_contain_no_content_endpoints_or_keys(
    session: Session, both: None, push: FakePush, http: FakeHttp, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    add_subscription(session, MOZILLA)
    push.outcomes[MOZILLA] = 410
    _send(session, title="GEHEIMER-TITEL-4711", body="GEHEIMER-TEXT-0815")
    _send(
        session,
        title="GEHEIMER-TITEL-4711",
        body="GEHEIMER-TEXT-0815",
        now=local(2026, 12, 3, 23, 0),
    )
    text = caplog.text
    for secret in (
        "GEHEIMER",
        "SECRETPATH",
        KEYS["auth"],
        KEYS["p256dh"],
        NTFY_TOKEN,
        NTFY_TOPIC,
        VAPID_PRIVATE,
    ):
        assert secret not in text
