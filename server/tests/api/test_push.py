"""E4 (plan M5 "Daten" push endpoints, brief §12.1 Push-Opt-in, §13): push subscriptions.

Contract: ``GET /api/push/public-key`` -> ``{key}`` (503 if VAPID is not configured);
``POST /api/push/subscribe {endpoint, keys:{p256dh, auth}}`` -> 204 (upsert; endpoint must be
https, <= 1024 chars); ``DELETE /api/push/subscribe {endpoint}`` -> 204. Sending is M6. The
Web Push format (https://www.rfc-editor.org/rfc/rfc8030, PushSubscription JSON of the Push API
https://w3c.github.io/push-api/#pushsubscription-interface) uses base64url ``p256dh``/``auth``.
All endpoints/keys here are synthetic.
"""

from __future__ import annotations

import logging
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models import PushSubscription

ENDPOINT = "https://push.example.invalid/send/abc123"
KEYS = {"p256dh": "BPsyntheticP256dhKeyForTestsOnly-0123456789", "auth": "syntheticAuthSecret01"}
VAPID_PUBLIC = "BSyntheticVapidPublicKeyForTestsOnly-0123456789abcdefghijklmnopqrstuvwxyz"


def _subscribe(c: TestClient, endpoint: str = ENDPOINT, keys: Any = None) -> Any:
    return c.post(
        "/api/push/subscribe", json={"endpoint": endpoint, "keys": KEYS if keys is None else keys}
    )


def _unsubscribe(c: TestClient, endpoint: str = ENDPOINT) -> Any:
    return c.request("DELETE", "/api/push/subscribe", json={"endpoint": endpoint})


def _rows(session: Session) -> list[PushSubscription]:
    session.expire_all()
    return list(session.scalars(select(PushSubscription)))


# --- public key ----------------------------------------------------------------------------


def test_public_key_returned(empty_api: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VAPID_PUBLIC_KEY", VAPID_PUBLIC)
    get_settings.cache_clear()
    resp = empty_api.get("/api/push/public-key")
    assert resp.status_code == 200
    assert resp.json() == {"key": VAPID_PUBLIC}


def test_public_key_503_without_vapid(empty_api: TestClient) -> None:
    resp = empty_api.get("/api/push/public-key")
    assert resp.status_code == 503
    assert isinstance(resp.json()["detail"], str)


def test_public_key_503_with_blank_vapid(
    empty_api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VAPID_PUBLIC_KEY", "")
    get_settings.cache_clear()
    assert empty_api.get("/api/push/public-key").status_code == 503


def test_public_key_never_leaks_private_key(
    empty_api: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VAPID_PUBLIC_KEY", VAPID_PUBLIC)
    monkeypatch.setenv("VAPID_PRIVATE_KEY", "synthetic-private-key-do-not-leak-0123456789")
    get_settings.cache_clear()
    resp = empty_api.get("/api/push/public-key")
    assert "synthetic-private-key" not in resp.text


# --- subscribe -----------------------------------------------------------------------------


def test_subscribe_stores_subscription(empty_api: TestClient, session: Session) -> None:
    resp = _subscribe(empty_api)
    assert resp.status_code == 204
    assert resp.content == b""
    rows = _rows(session)
    assert [r.endpoint for r in rows] == [ENDPOINT]
    assert rows[0].keys == KEYS


def test_subscribe_is_upsert(empty_api: TestClient, session: Session) -> None:
    assert _subscribe(empty_api).status_code == 204
    new_keys = {"p256dh": "BnewKey-0123456789", "auth": "newAuth0123"}
    assert _subscribe(empty_api, keys=new_keys).status_code == 204
    rows = _rows(session)
    assert len(rows) == 1
    assert rows[0].keys == new_keys


def test_subscribe_multiple_devices(empty_api: TestClient, session: Session) -> None:
    _subscribe(empty_api, "https://push.example.invalid/a")
    _subscribe(empty_api, "https://push.example.invalid/b")
    assert {r.endpoint for r in _rows(session)} == {
        "https://push.example.invalid/a",
        "https://push.example.invalid/b",
    }


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://push.example.invalid/x",
        "ftp://push.example.invalid/x",
        "javascript:alert(1)",
        "file:///etc/passwd",
        "push.example.invalid/x",
        "https://user:pw@push.example.invalid/x",
        "https://user@push.example.invalid/x",
        "https://push.example.invalid /x",
        "https://push.example.invalid/a b",
        "https://",
        "",
    ],
)
def test_subscribe_only_https(empty_api: TestClient, session: Session, endpoint: str) -> None:
    assert _subscribe(empty_api, endpoint).status_code == 422
    assert _rows(session) == []


def test_subscribe_endpoint_length_boundary(empty_api: TestClient, session: Session) -> None:
    prefix = "https://push.example.invalid/"
    ok = prefix + "a" * (1024 - len(prefix))
    too_long = ok + "a"
    assert len(ok) == 1024
    assert _subscribe(empty_api, ok).status_code == 204
    assert _subscribe(empty_api, too_long).status_code == 422
    assert [r.endpoint for r in _rows(session)] == [ok]


@pytest.mark.parametrize(
    "keys",
    [
        {"p256dh": "x"},
        {"auth": "x"},
        {},
        None,
        "keys",
        {"p256dh": 1, "auth": 2},
    ],
)
def test_subscribe_requires_both_keys(empty_api: TestClient, session: Session, keys: Any) -> None:
    resp = empty_api.post("/api/push/subscribe", json={"endpoint": ENDPOINT, "keys": keys})
    assert resp.status_code == 422
    assert _rows(session) == []


def test_subscribe_missing_fields_422(empty_api: TestClient) -> None:
    assert empty_api.post("/api/push/subscribe", json={"keys": KEYS}).status_code == 422
    assert empty_api.post("/api/push/subscribe", json={"endpoint": ENDPOINT}).status_code == 422
    assert empty_api.post("/api/push/subscribe", json={}).status_code == 422


# --- unsubscribe ---------------------------------------------------------------------------


def test_unsubscribe_deletes(empty_api: TestClient, session: Session) -> None:
    _subscribe(empty_api)
    _subscribe(empty_api, "https://push.example.invalid/other")
    resp = _unsubscribe(empty_api)
    assert resp.status_code == 204
    assert resp.content == b""
    assert [r.endpoint for r in _rows(session)] == ["https://push.example.invalid/other"]


def test_unsubscribe_unknown_endpoint_is_harmless(empty_api: TestClient, session: Session) -> None:
    _subscribe(empty_api)
    assert _unsubscribe(empty_api, "https://push.example.invalid/unknown").status_code in (204, 404)
    assert len(_rows(session)) == 1


def test_unsubscribe_requires_endpoint(empty_api: TestClient) -> None:
    assert empty_api.request("DELETE", "/api/push/subscribe", json={}).status_code == 422


# --- logging -------------------------------------------------------------------------------


def test_subscription_data_not_logged(
    empty_api: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    _subscribe(empty_api)
    _unsubscribe(empty_api)
    assert KEYS["p256dh"] not in caplog.text
    assert KEYS["auth"] not in caplog.text
    assert "abc123" not in caplog.text  # the endpoint is a capability URL


def test_subscribe_limit_of_20_devices(empty_api: TestClient, session: Session) -> None:
    for n in range(20):
        assert _subscribe(empty_api, f"https://push.example.invalid/d{n}").status_code == 204
    assert _subscribe(empty_api, "https://push.example.invalid/d20").status_code == 409
    assert len(_rows(session)) == 20
    # Re-subscribing an existing endpoint (key rotation) is still allowed at the limit.
    new_keys = {"p256dh": KEYS["auth"], "auth": KEYS["p256dh"]}
    assert (
        _subscribe(empty_api, "https://push.example.invalid/d3", keys=new_keys).status_code == 204
    )
    # Unsubscribing frees a slot.
    assert _unsubscribe(empty_api, "https://push.example.invalid/d0").status_code == 204
    assert _subscribe(empty_api, "https://push.example.invalid/d20").status_code == 204
