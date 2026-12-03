"""Shared helpers for the M3 tool tests (docs/loop/m3-plan.md, brief §9).

All expectations are derived from the plan/brief; seed values come from
``scripts.seed_testdata`` (synthetic data, ``today`` = 2026-12-03, a Thursday).
Output key names (``readiness``, ``days``, ``series`` ...) are not fixed by the plan; the
tests use the names of the first implementation and are marked ASSUMPTION where they do.
"""

from __future__ import annotations

import socket
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.orm import Session

from app.db.models import CalendarEvent
from app.tools.registry import call_tool
from scripts.seed_testdata import seed

BERLIN = ZoneInfo("Europe/Berlin")
TODAY = date(2026, 12, 3)
NOW = datetime(2026, 12, 3, 20, 0, tzinfo=BERLIN)

ToolCaller = Callable[..., dict[str, Any]]


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tool tests must never open a network connection (CLAUDE.md)."""

    def refuse(*_a: Any, **_k: Any) -> None:
        raise AssertionError("network access in a tool test")

    monkeypatch.setattr(socket.socket, "connect", refuse)


@pytest.fixture
def seeded(session: Session) -> Session:
    seed(session, days=60, seed=7, today=TODAY)
    session.commit()
    return session


@pytest.fixture
def call(session: Session) -> ToolCaller:
    """``call(name, args, now=NOW, allow_writes=True)`` against the test session."""

    def _call(
        name: str,
        arguments: dict[str, Any] | None = None,
        now: datetime = NOW,
        allow_writes: bool = True,
    ) -> dict[str, Any]:
        return call_tool(session, name, arguments, now, allow_writes)

    return _call


def berlin(d: date, hh: int, mm: int = 0) -> datetime:
    """Local Berlin wall clock time as tz-aware UTC (storage format)."""
    return datetime.combine(d, time(hh, mm), tzinfo=BERLIN).astimezone(UTC)


def add_event(
    session: Session,
    d: date,
    start: tuple[int, int],
    end: tuple[int, int],
    title: str,
    all_day: bool = False,
) -> None:
    start_ts = berlin(d, *start)
    end_ts = start_ts + timedelta(days=1) if all_day else berlin(d, *end)
    session.add(
        CalendarEvent(
            uid=f"t-{d.isoformat()}-{start[0]:02d}{start[1]:02d}-{title}",
            recurrence_id="",
            calendar="Test",
            title=title,
            start=start_ts,
            end=end_ts,
            all_day=all_day,
            updated_at=berlin(d, 0),
        )
    )
    session.flush()


def numbers(obj: Any) -> Iterator[float]:
    """Every int/float (not bool) anywhere in a nested structure."""
    if isinstance(obj, bool):
        return
    if isinstance(obj, int | float):
        yield float(obj)
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from numbers(v)
    elif isinstance(obj, list | tuple):
        for v in obj:
            yield from numbers(v)


def has_number(obj: Any, value: float, tol: float = 0.051) -> bool:
    return any(abs(n - value) <= tol for n in numbers(obj))


def floats(obj: Any) -> Iterator[float]:
    if isinstance(obj, bool):
        return
    if isinstance(obj, float):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from floats(v)
    elif isinstance(obj, list | tuple):
        for v in obj:
            yield from floats(v)


def assert_rounded(obj: Any, max_digits: int = 2) -> None:
    """Plan 'Ausgaben': numbers rounded (hours 1-2 places, ms/bpm 0-1)."""
    for f in floats(obj):
        assert round(f, max_digits) == f, f"unrounded number {f!r}"
