"""Helpers shared by the tool modules."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analytics.timeutil import local_day
from app.config import get_settings
from app.db.models import DailySummary
from app.tools.registry import ToolError
from app.tools.settings import flag_enabled

LOCKED_MESSAGE = "Tageswerte sind vom Nutzer gesperrt (share_daily_data=false)."
# daily_summary window for baseline (30 d), 7-day debt and HRV streaks.
BASELINE_LOOKBACK_DAYS = 61


def tz() -> ZoneInfo:
    return ZoneInfo(get_settings().timezone)


def today_of(now: datetime) -> date:
    return local_day(now, tz())


def hhmm(ts: datetime) -> str:
    """Local ``HH:MM`` of an aware datetime."""
    return ts.astimezone(tz()).strftime("%H:%M")


def daily_data_shared(session: Session) -> bool:
    """Fail closed: only a stored ``True`` (or no row, default True) means shared."""
    return flag_enabled(session, "share_daily_data")


def require_daily_data(session: Session) -> None:
    if not daily_data_shared(session):
        raise ToolError(LOCKED_MESSAGE)


def summaries(session: Session, first: date, last: date) -> dict[date, DailySummary]:
    return {
        row.date: row
        for row in session.scalars(
            select(DailySummary).where(DailySummary.date >= first, DailySummary.date <= last)
        )
    }


def lookback(today: date, days: int = BASELINE_LOOKBACK_DAYS) -> date:
    return today - timedelta(days=days)


def rnd(value: float | None, ndigits: int) -> float | None:
    return None if value is None else round(value, ndigits)


def neutralise(text: str, limit: int) -> str:
    """Truncate untrusted text and replace angle brackets (same as ``prompts.clean_data``)."""
    return text[:limit].replace("<", "(").replace(">", ")")
