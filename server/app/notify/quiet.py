"""Quiet hours: local-time window.

Setting ``quiet_hours`` = ``{"start": "22:00", "end": "07:00"}``.

The window is evaluated on the local wall clock (``Settings.timezone``), so a window across
midnight and daylight-saving changes behave as the clock on the wall does. ``start`` is
inclusive, ``end`` exclusive.
"""

from __future__ import annotations

import re
from datetime import datetime, time
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.config import get_settings
from app.tools.settings import get_setting

SETTING_KEY = "quiet_hours"
DEFAULT_QUIET_HOURS: dict[str, str] = {"start": "22:00", "end": "07:00"}
_HHMM = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def parse_hhmm(value: object) -> time | None:
    """``"HH:MM"`` (24 h, zero padded) -> ``time``; anything else -> ``None``."""
    if not isinstance(value, str):
        return None
    match = _HHMM.fullmatch(value)
    if match is None:
        return None
    return time(int(match.group(1)), int(match.group(2)))


def quiet_hours_setting(session: Session) -> dict[str, str]:
    """Stored window; malformed or equal start/end falls back to the default."""
    raw: Any = get_setting(session, SETTING_KEY, None)
    if isinstance(raw, dict):
        start, end = parse_hhmm(raw.get("start")), parse_hhmm(raw.get("end"))
        if start is not None and end is not None and start != end:
            return {"start": str(raw["start"]), "end": str(raw["end"])}
    return dict(DEFAULT_QUIET_HOURS)


def in_window(local_time: time, start: time, end: time) -> bool:
    if start < end:
        return start <= local_time < end
    return local_time >= start or local_time < end


def is_quiet(session: Session, now: datetime) -> bool:
    """Is ``now`` (timezone-aware) inside the configured quiet window?"""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    window = quiet_hours_setting(session)
    start, end = parse_hhmm(window["start"]), parse_hhmm(window["end"])
    assert start is not None and end is not None  # noqa: S101 (validated above)
    local = now.astimezone(ZoneInfo(get_settings().timezone)).time()
    return in_window(local, start, end)
