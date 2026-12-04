"""Helpers shared by the app API routes."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import HTTPException, Request, status
from pydantic import BaseModel, ValidationError

from app.ingest.body import read_limited

DEFAULT_BODY_MAX_BYTES = 4096


def iso_z(ts: datetime) -> str:
    """ISO-8601 UTC with ``Z`` suffix and second precision (API contract)."""
    return ts.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


async def read_model[M: BaseModel](
    request: Request, model: type[M], limit: int = DEFAULT_BODY_MAX_BYTES
) -> M:
    """Read and validate a JSON body after authentication.

    Validation errors list field locations and messages only (no input echo: bodies may hold
    passwords or health values).
    """
    raw = await read_limited(request, limit)
    try:
        return model.model_validate_json(raw)
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=[{"loc": e["loc"], "msg": e["msg"], "type": e["type"]} for e in exc.errors()],
        ) from None
