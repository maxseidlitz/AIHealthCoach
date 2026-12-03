"""Shared helpers for the M2 ingest tests (synthetic data only)."""

from __future__ import annotations

import copy
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "hae"

# Synthetic bearer token; never a real secret.
TEST_TOKEN = "test-ingest-token-not-a-secret"  # noqa: S105


def load_fixture(name: str) -> dict[str, Any]:
    """Return a deep copy of ``server/tests/fixtures/hae/<name>``."""
    data: dict[str, Any] = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    return copy.deepcopy(data)


def utc(
    year: int, month: int, day: int, hour: int = 0, minute: int = 0, second: int = 0
) -> datetime:
    """Tz-aware UTC datetime."""
    return datetime(year, month, day, hour, minute, second, tzinfo=UTC)


def metrics_payload(*metrics: dict[str, Any]) -> dict[str, Any]:
    return {"data": {"metrics": list(metrics)}}


def metric(name: str, units: str, *points: dict[str, Any]) -> dict[str, Any]:
    return {"name": name, "units": units, "data": list(points)}
