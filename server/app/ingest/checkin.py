"""Subjective check-ins (stress, energy, mood): service shared by ingest and PWA routes.

Spec: docs/AGENT_BRIEF.md §7.4, docs/loop/m2-plan.md ("Check-ins").
"""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.analytics.summary import recompute_days
from app.analytics.timeutil import local_day
from app.config import get_settings
from app.db.models import Checkin

NOTE_MAX_LENGTH = 500


class CheckinIn(BaseModel):
    """Request body of a check-in. ``at`` defaults to the time of receipt."""

    model_config = ConfigDict(extra="forbid")

    stress: int = Field(ge=1, le=5)
    energy: int = Field(ge=1, le=5)
    mood: int | None = Field(default=None, ge=1, le=5)
    note: str | None = Field(default=None, max_length=NOTE_MAX_LENGTH)
    at: AwareDatetime | None = None


def create_checkin(
    session: Session,
    *,
    stress: int,
    energy: int,
    mood: int | None = None,
    note: str | None = None,
    at: datetime | None = None,
    now: datetime,
) -> Checkin:
    """Store a check-in and recompute the summary of its local day (and the days after).

    ``at`` and ``now`` must be timezone-aware; ``at`` defaults to ``now``. Values are
    validated again here because the service is also used without ``CheckinIn``.
    Flushes, does not commit.
    """
    for name, value in (("stress", stress), ("energy", energy), ("mood", mood)):
        if value is not None and not 1 <= value <= 5:
            raise ValueError(f"{name} must be between 1 and 5")
    if note is not None and len(note) > NOTE_MAX_LENGTH:
        raise ValueError(f"note must be at most {NOTE_MAX_LENGTH} characters")
    when = now if at is None else at
    if when.tzinfo is None or when.utcoffset() is None:
        raise ValueError("timezone-aware datetime required")

    checkin = Checkin(at=when.astimezone(UTC), stress=stress, energy=energy, mood=mood, note=note)
    session.add(checkin)
    session.flush()
    tz = ZoneInfo(get_settings().timezone)
    recompute_days(session, [local_day(checkin.at, tz)], now)
    return checkin
