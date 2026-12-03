"""Docs endpoints are only served in demo mode (docs/LOOP.md §5.2)."""

from __future__ import annotations

import importlib

import pytest
from fastapi.testclient import TestClient

import app.main
from app.config import get_settings


def test_openapi_available_in_demo_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEMO_MODE", "true")
    get_settings.cache_clear()
    try:
        module = importlib.reload(app.main)
        with TestClient(module.app) as client:
            assert client.get("/openapi.json").status_code == 200
    finally:
        monkeypatch.delenv("DEMO_MODE")
        get_settings.cache_clear()
        importlib.reload(app.main)
