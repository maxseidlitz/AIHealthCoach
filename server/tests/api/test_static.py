"""E5 (plan M5 "Statische PWA", brief §12.1, §13): the API serves the built PWA.

Contract: setting ``web_dist_dir`` (env ``WEB_DIST_DIR``, default ``/app/web``, empty/missing =
do not serve). ``/`` and unknown paths outside ``/api``, ``/mcp``, ``/ingest``, ``/health`` ->
``index.html`` (SPA fallback); ``/assets/*`` long cache; ``index.html`` and ``sw.js`` ``no-cache``.
Headers: ``Content-Security-Policy: default-src 'self'; img-src 'self' data:; style-src 'self'
'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; object-src 'none';
form-action 'self'``, ``X-Content-Type-Options: nosniff``, ``X-Frame-Options: DENY``,
``Referrer-Policy: no-referrer``.

The dist directory is a synthetic tmp directory. Because the mount may be created at import
time, the fixture reloads ``app.main`` with ``WEB_DIST_DIR`` set and reloads it again afterwards
(ASSUMPTION: the app object is rebuilt by importing ``app.main``).
"""

from __future__ import annotations

import importlib
import re
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.config import get_settings
from tests.api.conftest import API_TOKEN, BEARER

INDEX_HTML = (
    "<!doctype html><html><head><title>Baseline-Test-Shell</title></head><body></body></html>"
)
ASSET_JS = "console.log('synthetic-asset');"
SW_JS = "self.addEventListener('fetch', () => {});"
MANIFEST = '{"name":"Baseline","start_url":"/"}'
PNG = b"\x89PNG\r\n\x1a\nsynthetic"
OUTSIDE_SECRET = "OUTSIDE-SECRET-MARKER-4711"  # noqa: S105
SIBLING_SECRET = "SIBLING-SECRET-MARKER-0815"  # noqa: S105
CSP = (
    "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
    "connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; object-src 'none'; "
    "form-action 'self'"
)

MakeClient = Callable[[str | None], TestClient]


@pytest.fixture
def dist(tmp_path: Path) -> Path:
    root = tmp_path / "web"
    (root / "assets").mkdir(parents=True)
    (root / "icons").mkdir()
    (root / "index.html").write_text(INDEX_HTML)
    (root / "assets" / "app-abc123.js").write_text(ASSET_JS)
    (root / "sw.js").write_text(SW_JS)
    (root / "manifest.webmanifest").write_text(MANIFEST)
    (root / "icons" / "icon-192.png").write_bytes(PNG)
    (tmp_path / "secret.txt").write_text(OUTSIDE_SECRET)  # sibling of the dist dir
    (tmp_path / "web-secret").mkdir()
    (tmp_path / "web-secret" / "x.txt").write_text(SIBLING_SECRET)  # shares the dist prefix
    return root


@pytest.fixture
def make_client(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> Iterator[MakeClient]:
    """Factory: ``make_client(path)`` -> client of an app built with ``WEB_DIST_DIR=path``."""
    import app.main as main_module
    from app.db.session import get_session

    created: list[TestClient] = []
    monkeypatch.setenv("API_TOKEN", API_TOKEN)

    def build(path: str | None) -> TestClient:
        if path is None:
            monkeypatch.delenv("WEB_DIST_DIR", raising=False)
        else:
            monkeypatch.setenv("WEB_DIST_DIR", path)
        get_settings.cache_clear()
        module = importlib.reload(main_module)
        fastapi_app: FastAPI = module.app

        def override() -> Iterator[Session]:
            with Session(engine) as s:
                yield s

        fastapi_app.dependency_overrides[get_session] = override
        c = TestClient(fastapi_app)
        c.__enter__()
        created.append(c)
        return c

    try:
        yield build
    finally:
        for c in created:
            c.__exit__(None, None, None)
        monkeypatch.delenv("WEB_DIST_DIR", raising=False)
        get_settings.cache_clear()
        importlib.reload(main_module)


@pytest.fixture
def web(make_client: MakeClient, dist: Path) -> TestClient:
    return make_client(str(dist))


def _assert_security_headers(resp: Any) -> None:
    headers = resp.headers
    assert headers["content-security-policy"] == CSP
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["referrer-policy"] == "no-referrer"
    assert headers["x-frame-options"] == "DENY"


def _max_age(cache_control: str) -> int:
    match = re.search(r"max-age=(\d+)", cache_control)
    assert match, cache_control
    return int(match.group(1))


# --- settings ------------------------------------------------------------------------------


def test_web_dist_dir_default() -> None:
    assert get_settings().web_dist_dir == "/app/web"


# --- index / SPA fallback ------------------------------------------------------------------


def test_root_serves_index_html(web: TestClient) -> None:
    resp = web.get("/")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/html")
    assert resp.text == INDEX_HTML
    assert "no-cache" in resp.headers["cache-control"]


def test_index_html_explicit_path(web: TestClient) -> None:
    resp = web.get("/index.html")
    assert resp.status_code == 200
    assert resp.text == INDEX_HTML
    assert "no-cache" in resp.headers["cache-control"]


@pytest.mark.parametrize("path", ["/trends", "/coach", "/plans/42", "/a/b/c/d", "/daten.html"])
def test_spa_fallback_for_unknown_paths(web: TestClient, path: str) -> None:
    resp = web.get(path)
    assert resp.status_code == 200
    assert resp.text == INDEX_HTML
    assert resp.headers["content-type"].startswith("text/html")
    assert "no-cache" in resp.headers["cache-control"]


def test_unknown_api_path_stays_404_json(web: TestClient) -> None:
    resp = web.get("/api/does-not-exist", headers=BEARER)
    assert resp.status_code == 404
    assert resp.headers["content-type"].startswith("application/json")
    assert isinstance(resp.json()["detail"], str)
    assert "Baseline-Test-Shell" not in resp.text


def test_unknown_api_path_without_auth_is_not_the_shell(web: TestClient) -> None:
    resp = web.get("/api/does-not-exist")
    assert resp.status_code in (401, 404)
    assert "Baseline-Test-Shell" not in resp.text


def test_api_subpath_fallback_not_applied(web: TestClient) -> None:
    for path in ("/api", "/api/", "/api/x/y/z"):
        resp = web.get(path, headers=BEARER)
        assert resp.status_code in (404, 405), path
        assert "Baseline-Test-Shell" not in resp.text, path


def test_unmounted_prefixes_never_return_the_shell(web: TestClient) -> None:
    for path in ("/ingest/unknown", "/mcp/unknown", "/health/x"):
        resp = web.get(path)
        assert "Baseline-Test-Shell" not in resp.text, path
        assert resp.status_code != 200, path


def test_health_unaffected(web: TestClient) -> None:
    resp = web.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "db": "ok"}


def test_ingest_unaffected(web: TestClient) -> None:
    resp = web.get("/ingest/hae")  # POST-only route: 405 (or 401/404), never the SPA
    assert resp.status_code in (401, 404, 405)
    assert "Baseline-Test-Shell" not in resp.text


def test_mcp_unaffected(web: TestClient) -> None:
    resp = web.post("/mcp", json={})
    assert resp.status_code in (401, 403, 503)
    assert "Baseline-Test-Shell" not in resp.text


def test_api_auth_still_enforced_with_static_mounted(web: TestClient) -> None:
    assert web.get("/api/overview").status_code == 401
    assert web.get("/api/session").status_code == 401


# --- assets / service worker / manifest ----------------------------------------------------


def test_assets_have_long_cache(web: TestClient) -> None:
    resp = web.get("/assets/app-abc123.js")
    assert resp.status_code == 200
    assert resp.text == ASSET_JS
    assert "javascript" in resp.headers["content-type"]
    assert _max_age(resp.headers["cache-control"]) >= 7 * 24 * 3600
    assert "no-cache" not in resp.headers["cache-control"]


def test_missing_asset_is_404_not_the_shell(web: TestClient) -> None:
    resp = web.get("/assets/app-missing.js")
    assert resp.status_code == 404
    assert "Baseline-Test-Shell" not in resp.text


def test_service_worker_no_cache(web: TestClient) -> None:
    resp = web.get("/sw.js")
    assert resp.status_code == 200
    assert resp.text == SW_JS
    assert "javascript" in resp.headers["content-type"]
    assert "no-cache" in resp.headers["cache-control"]


def test_manifest_and_icons_served(web: TestClient) -> None:
    manifest = web.get("/manifest.webmanifest")
    assert manifest.status_code == 200
    assert manifest.text == MANIFEST
    icon = web.get("/icons/icon-192.png")
    assert icon.status_code == 200
    assert icon.content == PNG
    assert icon.headers["content-type"].startswith("image/png")


# --- headers -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    ["/", "/index.html", "/trends", "/assets/app-abc123.js", "/sw.js", "/manifest.webmanifest"],
)
def test_security_headers_on_static_responses(web: TestClient, path: str) -> None:
    _assert_security_headers(web.get(path))


# --- path traversal ------------------------------------------------------------------------

TRAVERSAL = [
    "/..%2fsecret.txt",
    "/..%2f..%2fsecret.txt",
    "/assets/..%2f..%2fsecret.txt",
    "/assets/..%2f..%2f..%2fsecret.txt",
    "/%2e%2e/secret.txt",
    "/%2e%2e%2fsecret.txt",
    "/assets/%2e%2e/%2e%2e/secret.txt",
    "/..%252fsecret.txt",
    "/..%5csecret.txt",
    "/assets/..%5c..%5csecret.txt",
    "/..%2fweb-secret%2fx.txt",
    "/assets/..%2f..%2fweb-secret%2fx.txt",
    "/..%2f..%2f..%2f..%2f..%2f..%2f..%2fetc%2fpasswd",
    "/assets/..%2f..%2f..%2f..%2f..%2f..%2f..%2fetc%2fpasswd",
    "//etc/passwd",
    "/%2fetc%2fpasswd",
    "/assets/%00",
    "/%00",
    "/assets/app-abc123.js%00.png",
]


@pytest.mark.parametrize("path", TRAVERSAL)
def test_path_traversal_serves_nothing_outside_dist(web: TestClient, path: str) -> None:
    resp = web.get(path)
    assert resp.status_code < 500, path
    for marker in (OUTSIDE_SECRET, SIBLING_SECRET, "root:"):
        assert marker.encode() not in resp.content, path
    if resp.status_code == 200:
        assert resp.text == INDEX_HTML, path  # at most the SPA fallback


def test_directory_listing_not_exposed(web: TestClient) -> None:
    for path in ("/assets", "/assets/", "/icons/"):
        resp = web.get(path)
        assert resp.status_code in (200, 404), path
        assert "app-abc123.js" not in resp.text, path
        assert "icon-192.png" not in resp.text, path


# --- not configured ------------------------------------------------------------------------


def test_not_set_means_no_mount(make_client: MakeClient) -> None:
    c = make_client(None)
    for path in ("/", "/trends", "/index.html", "/sw.js", "/assets/x.js"):
        resp = c.get(path)
        assert resp.status_code == 404, path
        assert "<html" not in resp.text.lower(), path


def test_empty_setting_means_no_mount(make_client: MakeClient) -> None:
    c = make_client("")
    assert c.get("/").status_code == 404
    assert c.get("/trends").status_code == 404


def test_missing_directory_means_no_mount_and_no_crash(
    make_client: MakeClient, tmp_path: Path
) -> None:
    c = make_client(str(tmp_path / "does-not-exist"))
    assert c.get("/").status_code == 404
    assert c.get("/health").status_code == 200
    assert c.get("/api/overview").status_code == 401


def test_api_works_without_static(make_client: MakeClient) -> None:
    c = make_client(None)
    assert c.get("/api/overview", headers=BEARER).status_code == 200
    assert c.get("/health").json() == {"status": "ok", "db": "ok"}


def test_x_frame_options_on_api_and_health_responses(web: TestClient) -> None:
    assert web.get("/health").headers["x-frame-options"] == "DENY"
    assert web.get("/api/session").headers["x-frame-options"] == "DENY"  # 401 answer, too
