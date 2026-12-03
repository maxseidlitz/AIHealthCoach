"""Access to the ``settings`` table (JSON values) with defaults.

Semantics of ``get_setting(session, key, default=MISSING)``:

* stored row -> its value, whatever it is (no coercion);
* no row and ``default`` omitted -> ``DEFAULTS[key]`` (``None`` for unknown keys);
* no row and ``default`` given (``None`` included) -> exactly that ``default``.

Feature switches/locks must be read with ``flag_enabled``: it fails closed, i.e. only a stored
value of exactly ``True`` (or, without a row, the ``DEFAULTS`` entry being ``True``) counts as
enabled. Anything else (``false``, ``0``, ``"true"``, ``null``, lists ...) is "off".
"""

from typing import Any, Final

from sqlalchemy.orm import Session

from app.db.models import Setting

DEFAULTS: dict[str, Any] = {
    "share_daily_data": True,
    "mcp_write_tools": True,
    # Maximum Anthropic calls per local day (every call counts, tool rounds included).
    "llm_daily_limit": 60,
}


class _Missing:
    def __repr__(self) -> str:  # pragma: no cover
        return "MISSING"


MISSING: Final = _Missing()


def get_setting(session: Session, key: str, default: Any = MISSING) -> Any:
    """Stored value of ``key``; without a row ``default`` if given, else ``DEFAULTS.get(key)``."""
    row = session.get(Setting, key)
    if row is not None:
        return row.value
    if isinstance(default, _Missing):
        return DEFAULTS.get(key)
    return default


def flag_enabled(session: Session, key: str) -> bool:
    """Fail-closed boolean switch: True only for a stored ``True`` or a ``True`` default."""
    return get_setting(session, key) is True


def set_setting(session: Session, key: str, value: Any) -> None:
    """Upsert ``key``. Flushes, does not commit."""
    row = session.get(Setting, key)
    if row is None:
        session.add(Setting(key=key, value=value))
    else:
        row.value = value
    session.flush()
