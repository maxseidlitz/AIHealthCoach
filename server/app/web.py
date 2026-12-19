"""Static delivery of the built PWA (``WEB_DIST_DIR``) with security headers.

``/`` and every unknown path outside the API prefixes fall back to ``index.html`` (SPA routing);
``/assets/*`` is cached for a year (content-hashed file names), ``index.html`` and ``sw.js`` never
(a Service Worker update must be picked up). CSP: https://developer.mozilla.org/docs/Web/HTTP/CSP
"""

from __future__ import annotations

import mimetypes
from pathlib import Path

from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Route

from app.config import get_settings

mimetypes.add_type("application/manifest+json", ".webmanifest")

RESERVED_PREFIXES = frozenset({"api", "mcp", "ingest", "health", "widget"})
CSP = (
    "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
    "connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; object-src 'none'; "
    "form-action 'self'"
)
NO_CACHE = "no-cache"
IMMUTABLE = "public, max-age=31536000, immutable"
SHORT_CACHE = "public, max-age=3600"
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",  # applied to every response by the middleware in app.main
}


def _not_found() -> Response:
    return JSONResponse({"detail": "Not Found"}, status_code=404)


def _cache_control(relative: str) -> str:
    if relative.startswith("assets/"):
        return IMMUTABLE
    if relative in ("index.html", "sw.js"):
        return NO_CACHE
    return SHORT_CACHE


def _file(path: Path, relative: str) -> Response:
    return FileResponse(
        path,
        headers={
            **SECURITY_HEADERS,
            "Content-Security-Policy": CSP,
            "Cache-Control": _cache_control(relative),
        },
    )


async def serve_pwa(request: Request) -> Response:
    configured = get_settings().web_dist_dir.strip()
    if not configured:
        return _not_found()
    root = Path(configured).resolve()
    index = root / "index.html"
    if not index.is_file():
        return _not_found()
    relative = request.path_params.get("path", "").strip("/")
    if relative.split("/", 1)[0] in RESERVED_PREFIXES:
        return _not_found()
    if relative:
        try:
            candidate = (root / relative).resolve()
            found = candidate.is_relative_to(root) and candidate.is_file()
        except (ValueError, OSError):  # e.g. an embedded NUL byte in the URL
            found = False
        if found:
            return _file(candidate, candidate.relative_to(root).as_posix())
        if relative.startswith("assets/"):
            return _not_found()  # a missing hashed asset must not turn into the HTML shell
    return _file(index, "index.html")


pwa_routes = [
    Route("/", serve_pwa, methods=["GET", "HEAD"]),
    Route("/{path:path}", serve_pwa, methods=["GET", "HEAD"]),
]
