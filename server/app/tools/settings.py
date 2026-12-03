"""Access to the ``settings`` table (JSON values) with defaults."""

from typing import Any

from sqlalchemy.orm import Session

from app.db.models import Setting

DEFAULTS: dict[str, Any] = {
    "share_daily_data": True,
    "mcp_write_tools": True,
}


def get_setting(session: Session, key: str, default: Any = None) -> Any:
    """Stored value of ``key``; otherwise ``default`` (falling back to ``DEFAULTS``)."""
    row = session.get(Setting, key)
    if row is not None:
        return row.value
    if default is not None:
        return default
    return DEFAULTS.get(key)


def set_setting(session: Session, key: str, value: Any) -> None:
    """Upsert ``key``. Flushes, does not commit."""
    row = session.get(Setting, key)
    if row is None:
        session.add(Setting(key=key, value=value))
    else:
        row.value = value
    session.flush()
