"""FastAPI application and route registration."""

import logging
from typing import Annotated

from fastapi import Depends, FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.session import get_session
from app.ingest import routes_checkin, routes_hae

logging.basicConfig(level=get_settings().log_level.upper())
logger = logging.getLogger(__name__)

# Interactive docs and the OpenAPI schema reveal the API surface; only expose them in demo mode.
_docs_enabled = get_settings().demo_mode

app = FastAPI(
    title="Baseline",
    version="0.1.0",
    docs_url="/docs" if _docs_enabled else None,
    redoc_url="/redoc" if _docs_enabled else None,
    openapi_url="/openapi.json" if _docs_enabled else None,
)

app.include_router(routes_hae.router)
app.include_router(routes_checkin.router)


@app.get("/health")
def health(session: Annotated[Session, Depends(get_session)]) -> JSONResponse:
    """Liveness + DB ping. No auth (only reachable inside the tailnet)."""
    try:
        session.execute(text("SELECT 1"))
    except SQLAlchemyError:
        logger.warning("health check: database ping failed")
        return JSONResponse(status_code=503, content={"status": "degraded", "db": "error"})
    return JSONResponse(status_code=200, content={"status": "ok", "db": "ok"})
