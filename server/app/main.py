"""FastAPI application and route registration."""

import logging
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.routing import Mount, Route

from app.agent.scheduler import build_scheduler, stop_scheduler
from app.api import (
    routes_auth,
    routes_data,
    routes_export,
    routes_plan,
    routes_today,
    routes_trends,
    routes_widget,
)
from app.coach import routes as routes_coach
from app.coach.client import build_client_or_none
from app.config import get_settings
from app.db.session import SessionLocal, get_session
from app.ingest import routes_checkin, routes_hae, routes_ios
from app.mcp_server import create_mcp_app
from app.web import SECURITY_HEADERS, pwa_routes

logging.basicConfig(level=get_settings().log_level.upper())
# MCP/SSE/HTTP client libraries log request details at DEBUG (tool arguments, results); keep
# them at WARNING whatever LOG_LEVEL is, so health values and memory content never reach logs.
for _noisy in ("mcp", "sse_starlette", "httpx", "httpx2", "httpcore", "anthropic"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)
logger = logging.getLogger(__name__)

# Interactive docs and the OpenAPI schema reveal the API surface; only expose them in demo mode.
_docs_enabled = get_settings().demo_mode

mcp_app = create_mcp_app()


def _warn_multiple_workers() -> None:
    """Scheduler, coach lock and LLM counter assume exactly one worker process (ADR 0005)."""
    try:
        workers = int(os.environ.get("WEB_CONCURRENCY", "1"))
    except ValueError:
        return
    if workers > 1:
        logger.warning(
            "WEB_CONCURRENCY=%d: Baseline needs exactly one worker (duplicate jobs, wrong limits)",
            workers,
        )


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    # The MCP session manager must run for as long as the API serves (mcp_server.McpApp.run).
    scheduler = None
    _warn_multiple_workers()
    if get_settings().scheduler_enabled:
        # ADR 0005: background jobs run in a thread pool of this single process.
        scheduler = build_scheduler(SessionLocal, build_client_or_none)
        scheduler.start()
        logger.info("agent scheduler started (%d jobs)", len(scheduler.get_jobs()))
    try:
        async with mcp_app.run():
            yield
    finally:
        if scheduler is not None:
            stop_scheduler(scheduler)


app = FastAPI(
    lifespan=lifespan,
    title="Baseline",
    version="0.1.0",
    docs_url="/docs" if _docs_enabled else None,
    redoc_url="/redoc" if _docs_enabled else None,
    openapi_url="/openapi.json" if _docs_enabled else None,
)

app.include_router(routes_hae.router)
app.include_router(routes_ios.router)
app.include_router(routes_checkin.router)
app.include_router(routes_coach.router)
app.include_router(routes_auth.router)
app.include_router(routes_today.router)
app.include_router(routes_trends.router)
app.include_router(routes_plan.router)
app.include_router(routes_data.router)
app.include_router(routes_export.router)
app.include_router(routes_widget.router)

# MCP at /mcp (exact path and every sub-path), authenticated inside ``mcp_app`` (Bearer MCP_TOKEN).
# A Mount alone would redirect "/mcp" to "/mcp/" (307), which breaks POST clients.
app.router.routes.append(Route("/mcp", endpoint=mcp_app, methods=None))
app.router.routes.append(Mount("/mcp", app=mcp_app))


@app.middleware("http")
async def security_headers(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    response = await call_next(request)
    for name, value in SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    return response


@app.get("/health")
def health(session: Annotated[Session, Depends(get_session)]) -> JSONResponse:
    """Liveness + DB ping. No auth (only reachable inside the tailnet)."""
    try:
        session.execute(text("SELECT 1"))
    except SQLAlchemyError:
        logger.warning("health check: database ping failed")
        return JSONResponse(status_code=503, content={"status": "degraded", "db": "error"})
    return JSONResponse(status_code=200, content={"status": "ok", "db": "ok"})


# The PWA catch-all must be the last route (it only answers paths no other route handled).
app.router.routes.extend(pwa_routes)
