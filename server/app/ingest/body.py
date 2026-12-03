"""Size-limited request body reader shared by the ingest endpoints."""

from __future__ import annotations

from fastapi import HTTPException, Request, status


def too_large() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="payload too large"
    )


async def read_limited(request: Request, limit: int) -> bytes:
    """Read the body, rejecting it early via Content-Length and while streaming."""
    declared = request.headers.get("content-length")
    if declared is not None:
        try:
            if not declared.isdigit():
                raise ValueError
            size = int(declared)
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="invalid content-length"
            ) from None
        if size > limit:
            raise too_large()
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > limit:
            raise too_large()
        chunks.append(chunk)
    return b"".join(chunks)
