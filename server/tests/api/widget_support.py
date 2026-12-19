"""Helpers for the M10 widget tests (docs/loop/m10-plan.md "Server-Vertrag GET /widget/summary").

* ``freeze_now``: the API reads the real clock (``datetime.now(UTC)``); the ``next`` rule
  ("ab jetzt", Europe/Berlin) needs a fixed instant. Every ``app.*`` module that holds the
  ``datetime``/``date`` class (``from datetime import datetime``) or the ``datetime`` module
  (``import datetime as dt``) gets a stand-in whose ``now()``/``today()`` return the frozen
  instant; ``isinstance`` keeps working against the real classes. Same "rebind in every app
  module" approach as ``SessionLocal`` in ``tests/api/conftest.py``.
* ``forbid_llm``: records every call of the Anthropic client factory (plan W2: no LLM call).

All data is synthetic. No network access.
"""

from __future__ import annotations

import datetime as _dt
import sys
import types
from collections.abc import Callable
from typing import Any

import anthropic
import pytest

from app.config import get_settings

WIDGET_TOKEN = "synthetic-widget-token-0123456789-abcdefghijklmn"  # noqa: S105 (>= 32 chars)
WIDGET_AUTH = {"Authorization": f"Bearer {WIDGET_TOKEN}"}
WIDGET_URL = "/widget/summary"

_REAL_DATETIME = _dt.datetime
_REAL_DATE = _dt.date


class _DelegatingMeta(type):
    """``isinstance(x, Frozen)`` answers like ``isinstance(x, real class)``."""

    _real: type

    def __get_pydantic_core_schema__(cls, source: Any, handler: Any) -> Any:
        # Annotations resolved against a patched module (FastAPI routes) keep the real schema.
        return handler.generate_schema(cls._real)

    def __instancecheck__(cls, obj: object) -> bool:
        return isinstance(obj, cls._real)

    def __subclasscheck__(cls, sub: type) -> bool:
        return issubclass(sub, cls._real)


def _frozen_classes(instant: _dt.datetime) -> tuple[type, type]:
    assert instant.tzinfo is not None, "freeze with an aware instant"
    utc_instant = instant.astimezone(_dt.UTC)

    class FrozenDatetime(_REAL_DATETIME, metaclass=_DelegatingMeta):
        _real = _REAL_DATETIME
        _frozen_kind = "datetime"

        @classmethod
        def now(cls, tz: _dt.tzinfo | None = None) -> _dt.datetime:  # type: ignore[override]
            if tz is None:
                return utc_instant.astimezone().replace(tzinfo=None)
            return utc_instant.astimezone(tz)

        @classmethod
        def utcnow(cls) -> _dt.datetime:  # type: ignore[override]
            return utc_instant.replace(tzinfo=None)

        @classmethod
        def today(cls) -> _dt.datetime:  # type: ignore[override]
            return cls.now()

    class FrozenDate(_REAL_DATE, metaclass=_DelegatingMeta):
        _real = _REAL_DATE
        _frozen_kind = "date"

        @classmethod
        def today(cls) -> _dt.date:  # type: ignore[override]
            return utc_instant.astimezone().date()

    return FrozenDatetime, FrozenDate


def freeze_now(monkeypatch: pytest.MonkeyPatch, instant: _dt.datetime) -> None:
    """Freeze ``now`` for every already imported ``app.*`` module (call after importing app)."""
    frozen_datetime, frozen_date = _frozen_classes(instant)
    fake_module = types.ModuleType("datetime")
    fake_module.__dict__.update(vars(_dt))
    fake_module.datetime = frozen_datetime  # type: ignore[attr-defined]
    fake_module.date = frozen_date  # type: ignore[attr-defined]
    fake_module._frozen_kind = "module"  # type: ignore[attr-defined]
    for name, module in list(sys.modules.items()):
        if module is None or not (name == "app" or name.startswith("app.")):
            continue
        for attr, value in list(vars(module).items()):
            # A second call in the same test replaces the stand-ins of the first one.
            kind = (
                getattr(value, "_frozen_kind", None)
                if isinstance(value, type | types.ModuleType)
                else None
            )
            if value is _REAL_DATETIME or kind == "datetime":
                monkeypatch.setattr(module, attr, frozen_datetime)
            elif value is _REAL_DATE or kind == "date":
                monkeypatch.setattr(module, attr, frozen_date)
            elif value is _dt or kind == "module":
                monkeypatch.setattr(module, attr, fake_module)


def configure_widget_token(monkeypatch: pytest.MonkeyPatch, token: str | None) -> None:
    if token is None:
        monkeypatch.delenv("WIDGET_TOKEN", raising=False)
    else:
        monkeypatch.setenv("WIDGET_TOKEN", token)
    get_settings.cache_clear()


def forbid_llm(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Make every Anthropic client factory record its call; returns the (shared) call list.

    ``ANTHROPIC_API_KEY`` is set so that a factory would succeed if it were called; the FastAPI
    dependency ``get_llm_client`` is overridden as well.
    """
    import app.coach.client as client_module
    from app.main import app

    calls: list[str] = []
    original_dependency = client_module.get_llm_client

    def recorder(name: str) -> Callable[..., Any]:
        def record(*_a: Any, **_k: Any) -> Any:
            calls.append(name)
            raise AssertionError(f"LLM client factory {name} called by the widget endpoint")

        return record

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-anthropic-key-not-a-secret")
    get_settings.cache_clear()
    factories = ("get_llm_client", "build_client_or_none", "_client_for", "_build_client")
    originals = {getattr(client_module, n) for n in factories if hasattr(client_module, n)}
    for name, module in list(sys.modules.items()):
        if module is None or not (name == "app" or name.startswith("app.")):
            continue
        for attr, value in list(vars(module).items()):
            if attr in factories and value in originals:
                monkeypatch.setattr(module, attr, recorder(attr))
    monkeypatch.setattr(anthropic, "Anthropic", recorder("anthropic.Anthropic"))

    def override() -> Any:
        calls.append("dependency get_llm_client")
        raise AssertionError("get_llm_client dependency resolved by the widget endpoint")

    app.dependency_overrides[original_dependency] = override
    return calls
