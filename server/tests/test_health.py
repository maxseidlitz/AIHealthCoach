"""GET /health (plan M0 A2, brief §15 M0: "/health antwortet")."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session


def test_health_ok(client: TestClient) -> None:
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "db": "ok"}


def test_health_requires_no_auth(client: TestClient) -> None:
    resp = client.get("/health", headers={})
    assert resp.status_code == 200


def test_health_degraded_when_db_unreachable(client: TestClient, tmp_path: Path) -> None:
    from app.db.session import get_session
    from app.main import app

    # A file inside a non-existent directory cannot be opened -> OperationalError on SELECT 1.
    broken = create_engine(f"sqlite:///{tmp_path / 'missing-dir' / 'nope.db'}")

    def broken_session() -> Iterator[Session]:
        with Session(broken) as s:
            yield s

    app.dependency_overrides[get_session] = broken_session
    resp = client.get("/health")
    assert resp.status_code == 503
    assert resp.json() == {"status": "degraded", "db": "error"}


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_api_docs_disabled_by_default(client: TestClient, path: str) -> None:
    assert client.get(path).status_code == 404
