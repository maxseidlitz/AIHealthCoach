"""E1 (plan M5, brief §12.1 "Login", §13): login, session cookie, rate limit, CSRF, auth gate.

Contract (docs/loop/m5-plan.md "Auth"): ``POST /api/login {password}`` -> 204 + cookie
``baseline_session`` (HttpOnly, SameSite=Strict, Path=/, Max-Age 30 days, ``Secure`` unless
``COOKIE_INSECURE``); 401 wrong password; 503 without ``APP_PASSWORD_HASH`` / ``SESSION_SECRET``
(>= 32 chars); 429 after 5 failures in 15 min (in-memory, global). ``POST /api/logout`` -> 204
and clears the cookie. ``GET /api/session`` -> 200 ``{"authenticated": true}`` or 401. Token =
HMAC-signed with expiry, no server state. Cookie auth on unsafe methods needs
``X-Requested-With: baseline`` (else 403); Bearer ``API_TOKEN`` stays valid without it.

ASSUMPTIONS (not fixed by the plan): the 15-minute window is measured with ``time.monotonic``
and/or ``time.time`` (both are patched); token expiry uses ``time.time``.
"""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api import routes_auth
from app.api import session as session_module
from app.api.session import login_limiter
from app.config import get_settings
from tests.api.conftest import (
    API_TOKEN,
    BEARER,
    COOKIE_NAME,
    CSRF,
    OTHER_SECRET,
    PASSWORD,
    SESSION_SECRET,
    cookie_header,
    login_token,
)

THIRTY_DAYS = 30 * 24 * 3600


def _login(c: TestClient, password: str = PASSWORD) -> Any:
    return c.post("/api/login", json={"password": password})


def _attrs(set_cookie: str) -> dict[str, str]:
    """Attribute map (lower-case names) of a ``Set-Cookie`` header; flags map to ''."""
    parts = [p.strip() for p in set_cookie.split(";")]
    out = {"_name": parts[0].split("=", 1)[0], "_value": parts[0].split("=", 1)[1]}
    for part in parts[1:]:
        name, _, value = part.partition("=")
        out[name.strip().lower()] = value.strip()
    return out


def _jump(monkeypatch: pytest.MonkeyPatch, seconds: float) -> None:
    real_time, real_mono = time.time, time.monotonic
    monkeypatch.setattr(time, "time", lambda: real_time() + seconds)
    monkeypatch.setattr(time, "monotonic", lambda: real_mono() + seconds)


# --- login ---------------------------------------------------------------------------------


def test_login_success_sets_session_cookie(app_client: TestClient) -> None:
    resp = _login(app_client)
    assert resp.status_code == 204
    assert resp.content == b""
    header = resp.headers["set-cookie"]
    attrs = _attrs(header)
    assert attrs["_name"] == COOKIE_NAME
    assert attrs["_value"]
    assert PASSWORD not in header


def test_login_cookie_attributes(app_client: TestClient) -> None:
    attrs = _attrs(_login(app_client).headers["set-cookie"])
    assert "httponly" in attrs
    assert attrs["samesite"].lower() == "strict"
    assert attrs["path"] == "/"
    assert int(attrs["max-age"]) == THIRTY_DAYS
    assert "secure" in attrs


def test_login_cookie_stays_secure_in_demo_mode(
    app_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DEMO_MODE", "true")
    get_settings.cache_clear()
    assert "secure" in _attrs(_login(app_client).headers["set-cookie"])


def test_login_cookie_not_secure_with_cookie_insecure(
    app_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("COOKIE_INSECURE", "true")
    get_settings.cache_clear()
    attrs = _attrs(_login(app_client).headers["set-cookie"])
    assert "secure" not in attrs
    assert "httponly" in attrs
    assert attrs["samesite"].lower() == "strict"


def test_login_wrong_password_401_without_cookie(app_client: TestClient) -> None:
    resp = _login(app_client, "wrong-password")
    assert resp.status_code == 401
    assert "set-cookie" not in resp.headers
    assert isinstance(resp.json()["detail"], str)


@pytest.mark.parametrize("password", ["", PASSWORD.upper(), PASSWORD + " ", " " + PASSWORD])
def test_login_near_miss_passwords_rejected(app_client: TestClient, password: str) -> None:
    assert _login(app_client, password).status_code in (401, 422)
    assert _login(app_client).status_code == 204


def test_login_body_validation_422(app_client: TestClient) -> None:
    assert app_client.post("/api/login", json={}).status_code == 422
    assert app_client.post("/api/login", json={"password": 123}).status_code == 422


def test_login_503_without_password_hash(
    app_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("APP_PASSWORD_HASH")
    get_settings.cache_clear()
    resp = _login(app_client)
    assert resp.status_code == 503
    assert "set-cookie" not in resp.headers


def test_login_503_without_session_secret(
    app_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SESSION_SECRET")
    get_settings.cache_clear()
    assert _login(app_client).status_code == 503


def test_login_503_with_short_session_secret(
    app_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SESSION_SECRET", "x" * 31)
    get_settings.cache_clear()
    assert _login(app_client).status_code == 503
    monkeypatch.setenv("SESSION_SECRET", "x" * 32)  # exactly on the threshold
    get_settings.cache_clear()
    assert _login(app_client).status_code == 204


def test_login_unknown_hash_format_is_a_clean_rejection(
    app_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("APP_PASSWORD_HASH", "not-an-argon2-hash")
    get_settings.cache_clear()
    resp = _login(app_client)
    assert resp.status_code in (401, 503)
    assert "set-cookie" not in resp.headers


# --- rate limit ----------------------------------------------------------------------------


def test_rate_limit_429_after_five_failures(app_client: TestClient) -> None:
    for _ in range(5):
        assert _login(app_client, "wrong").status_code == 401
    blocked = _login(app_client, "wrong")
    assert blocked.status_code == 429
    assert "set-cookie" not in blocked.headers


def test_rate_limit_blocks_even_the_correct_password(app_client: TestClient) -> None:
    for _ in range(5):
        _login(app_client, "wrong")
    resp = _login(app_client)
    assert resp.status_code == 429
    assert "set-cookie" not in resp.headers


def test_parallel_attempts_cannot_exceed_the_limit(
    app_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 20 concurrent wrong attempts: exactly 5 may reach the password check, the rest is 429.
    calls: list[int] = []
    real = session_module.verify_password
    lock = threading.Lock()

    def slow_verify(password: str) -> bool:
        with lock:
            calls.append(1)
        time.sleep(0.05)  # widen the race window
        return real(password)

    monkeypatch.setattr(routes_auth, "verify_password", slow_verify)
    with ThreadPoolExecutor(max_workers=20) as pool:
        codes = list(pool.map(lambda _: _login(app_client, "wrong").status_code, range(20)))
    assert codes.count(401) == 5
    assert codes.count(429) == 15
    assert len(calls) == 5


def test_successful_login_does_not_consume_the_budget(app_client: TestClient) -> None:
    for _ in range(10):
        assert _login(app_client).status_code == 204
    assert login_limiter.blocked() is False


def test_four_failures_do_not_block(app_client: TestClient) -> None:
    for _ in range(4):
        assert _login(app_client, "wrong").status_code == 401
    assert _login(app_client).status_code == 204


def test_rate_limit_expires_after_15_minutes(
    app_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    for _ in range(5):
        _login(app_client, "wrong")
    assert _login(app_client).status_code == 429
    _jump(monkeypatch, 15 * 60 + 5)
    assert _login(app_client).status_code == 204


# --- session / logout ----------------------------------------------------------------------


def test_session_endpoint_with_cookie(app_client: TestClient) -> None:
    token = login_token(app_client)
    resp = app_client.get("/api/session", headers=cookie_header(token))
    assert resp.status_code == 200
    assert resp.json() == {"authenticated": True}


def test_session_endpoint_without_credentials_401(app_client: TestClient) -> None:
    assert app_client.get("/api/session").status_code == 401


def test_logout_clears_cookie(app_client: TestClient) -> None:
    token = login_token(app_client)
    resp = app_client.post("/api/logout", headers={**cookie_header(token), **CSRF})
    assert resp.status_code == 204
    attrs = _attrs(resp.headers["set-cookie"])
    assert attrs["_name"] == COOKIE_NAME
    assert attrs["_value"] in ("", '""')
    assert attrs.get("max-age") == "0" or "expires" in attrs
    assert attrs["path"] == "/"


# --- token validity ------------------------------------------------------------------------


def test_expired_token_401(app_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    token = login_token(app_client)
    headers = cookie_header(token)
    assert app_client.get("/api/session", headers=headers).status_code == 200
    _jump(monkeypatch, THIRTY_DAYS + 3600)
    assert app_client.get("/api/session", headers=headers).status_code == 401


def test_token_still_valid_shortly_before_expiry(
    app_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = login_token(app_client)
    _jump(monkeypatch, THIRTY_DAYS - 3600)
    assert app_client.get("/api/session", headers=cookie_header(token)).status_code == 200


def test_tampered_token_401(app_client: TestClient) -> None:
    token = login_token(app_client)
    flipped = token[:-1] + ("A" if token[-1] != "A" else "B")
    for bad in (flipped, token + "x", "x" + token, token[: len(token) // 2], "", "garbage"):
        resp = app_client.get("/api/session", headers=cookie_header(bad))
        assert resp.status_code == 401, bad


def test_token_with_other_secret_invalid(
    app_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = login_token(app_client)
    assert app_client.get("/api/session", headers=cookie_header(token)).status_code == 200
    monkeypatch.setenv("SESSION_SECRET", OTHER_SECRET)
    get_settings.cache_clear()
    assert app_client.get("/api/session", headers=cookie_header(token)).status_code == 401


def test_token_does_not_contain_password_or_secret(app_client: TestClient) -> None:
    token = login_token(app_client)
    assert PASSWORD not in token
    assert SESSION_SECRET not in token


def test_token_is_not_the_api_token_and_bearer_is_not_a_cookie(app_client: TestClient) -> None:
    resp = app_client.get("/api/session", headers=cookie_header(API_TOKEN))
    assert resp.status_code == 401


# --- auth gate -----------------------------------------------------------------------------

# Every route of the contract: (method, path, body). Bodies are minimal; auth must come first.
ROUTES: list[tuple[str, str, dict[str, Any] | None]] = [
    ("GET", "/api/session", None),
    ("GET", "/api/overview", None),
    ("POST", "/api/checkins", {"stress": 3, "energy": 3}),
    ("GET", "/api/checkins", None),
    ("POST", "/api/brief", {}),
    ("GET", "/api/health-checks", None),
    ("POST", "/api/health-checks/1/performed", {}),
    ("GET", "/api/trend?metric=hrv&days=14", None),
    ("GET", "/api/patterns", None),
    ("GET", "/api/workouts", None),
    ("GET", "/api/calendar", None),
    ("GET", "/api/plan", None),
    ("PATCH", "/api/plan/1", {"done": True}),
    ("DELETE", "/api/plan/1", None),
    ("GET", "/api/settings", None),
    ("PUT", "/api/settings", {"goal": "x"}),
    ("GET", "/api/memory", None),
    ("PUT", "/api/memory/goal", {"value": "x"}),
    ("DELETE", "/api/memory/goal", None),
    ("GET", "/api/status", None),
    ("GET", "/api/push/public-key", None),
    ("POST", "/api/push/subscribe", {"endpoint": "https://push.example/x", "keys": {}}),
    ("DELETE", "/api/push/subscribe", {"endpoint": "https://push.example/x"}),
    ("POST", "/api/chat", {"message": "hi"}),
    ("GET", "/api/chat", None),
    ("DELETE", "/api/chat", None),
    ("GET", "/api/export", None),
    ("DELETE", "/api/data", {"confirm": "DELETE ALL DATA"}),
]


@pytest.mark.parametrize(("method", "path", "body"), ROUTES)
def test_api_routes_require_auth(
    seeded: Any, app_client: TestClient, method: str, path: str, body: dict[str, Any] | None
) -> None:
    resp = app_client.request(method, path, json=body)
    assert resp.status_code == 401, (method, path, resp.text)
    assert "set-cookie" not in resp.headers


@pytest.mark.parametrize(("method", "path", "body"), ROUTES)
def test_api_routes_reject_wrong_bearer(
    app_client: TestClient, method: str, path: str, body: dict[str, Any] | None
) -> None:
    resp = app_client.request(
        method, path, json=body, headers={"Authorization": "Bearer " + "x" * 40}
    )
    assert resp.status_code == 401


def test_login_itself_needs_no_auth(app_client: TestClient) -> None:
    assert _login(app_client).status_code == 204


def test_bearer_api_token_still_valid(app_client: TestClient) -> None:
    assert app_client.get("/api/overview", headers=BEARER).status_code == 200
    assert app_client.get("/api/session", headers=BEARER).status_code in (200, 401)


def test_bearer_needs_no_csrf_header_on_unsafe_methods(app_client: TestClient, seeded: Any) -> None:
    resp = app_client.post("/api/checkins", json={"stress": 2, "energy": 4}, headers=BEARER)
    assert resp.status_code == 201


def test_cookie_auth_works_for_reads(app_client: TestClient, seeded: Any) -> None:
    token = login_token(app_client)
    assert app_client.get("/api/overview", headers=cookie_header(token)).status_code == 200


# --- CSRF ----------------------------------------------------------------------------------

CSRF_ROUTES: list[tuple[str, str, dict[str, Any] | None]] = [
    ("POST", "/api/checkins", {"stress": 3, "energy": 3}),
    ("PUT", "/api/settings", {"goal": "Halbmarathon"}),
    ("PUT", "/api/memory/goal", {"value": "x"}),
    ("DELETE", "/api/memory/goal", None),
    ("PATCH", "/api/plan/1", {"done": True}),
    ("DELETE", "/api/plan/1", None),
    ("POST", "/api/health-checks/1/performed", {}),
    ("POST", "/api/push/subscribe", {"endpoint": "https://push.example/x", "keys": {}}),
    ("DELETE", "/api/push/subscribe", {"endpoint": "https://push.example/x"}),
    ("DELETE", "/api/chat", None),
    ("POST", "/api/brief", {}),
    ("DELETE", "/api/data", {"confirm": "DELETE ALL DATA"}),
]


@pytest.mark.parametrize(("method", "path", "body"), CSRF_ROUTES)
def test_cookie_unsafe_method_without_csrf_header_403(
    seeded: Any, app_client: TestClient, method: str, path: str, body: dict[str, Any] | None
) -> None:
    token = login_token(app_client)
    resp = app_client.request(method, path, json=body, headers=cookie_header(token))
    assert resp.status_code == 403, (method, path, resp.text)


@pytest.mark.parametrize(("method", "path", "body"), CSRF_ROUTES)
def test_cookie_unsafe_method_with_wrong_csrf_value_403(
    seeded: Any, app_client: TestClient, method: str, path: str, body: dict[str, Any] | None
) -> None:
    token = login_token(app_client)
    headers = {**cookie_header(token), "X-Requested-With": "XMLHttpRequest"}
    resp = app_client.request(method, path, json=body, headers=headers)
    assert resp.status_code == 403


def test_csrf_is_checked_before_body_validation(app_client: TestClient) -> None:
    token = login_token(app_client)
    resp = app_client.post("/api/checkins", json={"stress": 99}, headers=cookie_header(token))
    assert resp.status_code == 403


def test_cookie_with_csrf_header_ok(cookie_client: TestClient, seeded: Any) -> None:
    resp = cookie_client.post("/api/checkins", json={"stress": 3, "energy": 3})
    assert resp.status_code == 201


def test_cookie_get_without_csrf_header_ok(app_client: TestClient, seeded: Any) -> None:
    token = login_token(app_client)
    for path in ("/api/overview", "/api/settings", "/api/plan", "/api/status"):
        assert app_client.get(path, headers=cookie_header(token)).status_code == 200, path


# --- logging -------------------------------------------------------------------------------


def test_no_secrets_in_logs(app_client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    _login(app_client, "wrong-password-xyz")
    token = login_token(app_client)
    app_client.get("/api/session", headers=cookie_header(token))
    app_client.get("/api/overview", headers=BEARER)
    for _ in range(6):
        _login(app_client, "wrong-password-xyz")
    text = caplog.text
    for secret in (
        "wrong-password-xyz",
        PASSWORD,
        SESSION_SECRET,
        API_TOKEN,
        token,
    ):
        assert secret not in text
    assert get_settings().app_password_hash is not None
    assert get_settings().app_password_hash.get_secret_value() not in text  # type: ignore[union-attr]
