"""ORM models for all tables of the data model (docs/AGENT_BRIEF.md §6).

All timestamps are stored as UTC (`UTCDateTime`, ADR 0002). Calendar-local values
(`plan_items.date/time`, `daily_summary.date`) are dates/times in the configured
`TIMEZONE` (Europe/Berlin) and carry no offset.
"""

import datetime as dt
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    Float,
    Index,
    Integer,
    String,
    Text,
    Time,
    UniqueConstraint,
    false,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, UTCDateTime


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


class RawPayload(Base):
    """Every ingest body as received (replay/debug, 30 days retention)."""

    __tablename__ = "raw_payloads"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(String(32))
    received_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    body: Mapped[Any] = mapped_column(JSON)
    # Processing marker (ADR 0007): "pending" -> "processed" | "failed"; only processed
    # payloads are purged after the retention period.
    status: Mapped[str] = mapped_column(String(16), default="pending", server_default="pending")
    processed_at: Mapped[dt.datetime | None] = mapped_column(UTCDateTime)


class Sample(Base):
    __tablename__ = "samples"
    __table_args__ = (
        UniqueConstraint("source", "source_id"),
        Index("ix_samples_metric_start", "metric", "start"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    metric: Mapped[str] = mapped_column(String(64))
    start: Mapped[dt.datetime] = mapped_column(UTCDateTime)
    end: Mapped[dt.datetime] = mapped_column(UTCDateTime)
    value: Mapped[float] = mapped_column(Float)
    unit: Mapped[str | None] = mapped_column(String(32))
    source: Mapped[str] = mapped_column(String(32))
    source_id: Mapped[str] = mapped_column(String(128))


class SleepSession(Base):
    __tablename__ = "sleep_sessions"
    __table_args__ = (UniqueConstraint("source", "source_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    start: Mapped[dt.datetime] = mapped_column(UTCDateTime, index=True)
    end: Mapped[dt.datetime] = mapped_column(UTCDateTime, index=True)
    asleep_min: Mapped[float] = mapped_column(Float)
    deep_min: Mapped[float | None] = mapped_column(Float)
    rem_min: Mapped[float | None] = mapped_column(Float)
    core_min: Mapped[float | None] = mapped_column(Float)
    awake_min: Mapped[float | None] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(32))
    source_id: Mapped[str] = mapped_column(String(128))


class Workout(Base):
    __tablename__ = "workouts"
    __table_args__ = (UniqueConstraint("source", "source_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    type: Mapped[str] = mapped_column(String(64))
    start: Mapped[dt.datetime] = mapped_column(UTCDateTime, index=True)
    end: Mapped[dt.datetime] = mapped_column(UTCDateTime)
    duration_min: Mapped[float] = mapped_column(Float)
    energy_kcal: Mapped[float | None] = mapped_column(Float)
    avg_hr: Mapped[float | None] = mapped_column(Float)
    distance_km: Mapped[float | None] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(32))
    source_id: Mapped[str] = mapped_column(String(128))


class CalendarEvent(Base):
    """One calendar occurrence, identified by (UID, RECURRENCE-ID).

    RFC 5545 §3.8.4.7 (UID) and §3.8.4.4 (RECURRENCE-ID),
    https://www.rfc-editor.org/rfc/rfc5545#section-3.8.4.4: all instances of a
    recurring event share the UID; an instance is identified by its RECURRENCE-ID.
    ``recurrence_id`` is ``""`` for non-recurring events (and the master), otherwise
    the RECURRENCE-ID as UTC ISO-8601 string (ADR 0002).
    """

    __tablename__ = "calendar_events"
    __table_args__ = (UniqueConstraint("uid", "recurrence_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    uid: Mapped[str] = mapped_column(String(255))
    recurrence_id: Mapped[str] = mapped_column(String(64), default="", server_default="")
    calendar: Mapped[str] = mapped_column(String(128))
    title: Mapped[str] = mapped_column(Text, default="")
    start: Mapped[dt.datetime] = mapped_column(UTCDateTime, index=True)
    end: Mapped[dt.datetime] = mapped_column(UTCDateTime, index=True)
    all_day: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    updated_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class Checkin(Base):
    __tablename__ = "checkins"
    __table_args__ = (
        CheckConstraint("stress BETWEEN 1 AND 5", name="stress_range"),
        CheckConstraint("energy BETWEEN 1 AND 5", name="energy_range"),
        CheckConstraint("mood IS NULL OR mood BETWEEN 1 AND 5", name="mood_range"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[dt.datetime] = mapped_column(UTCDateTime, index=True)
    stress: Mapped[int] = mapped_column(Integer)
    energy: Mapped[int] = mapped_column(Integer)
    mood: Mapped[int | None] = mapped_column(Integer)
    note: Mapped[str | None] = mapped_column(Text)


class DailySummary(Base):
    """Per-day aggregates (local date in TIMEZONE), recomputed after each ingest (M1)."""

    __tablename__ = "daily_summary"

    date: Mapped[dt.date] = mapped_column(Date, primary_key=True)
    sleep_h: Mapped[float | None] = mapped_column(Float)
    hrv_ms: Mapped[float | None] = mapped_column(Float)
    rhr: Mapped[float | None] = mapped_column(Float)
    steps: Mapped[int | None] = mapped_column(Integer)
    cal_h: Mapped[float | None] = mapped_column(Float)
    meetings: Mapped[int | None] = mapped_column(Integer)
    work_h: Mapped[float | None] = mapped_column(Float)
    workout_min: Mapped[float | None] = mapped_column(Float)
    stress: Mapped[float | None] = mapped_column(Float)
    energy: Mapped[float | None] = mapped_column(Float)
    readiness: Mapped[int | None] = mapped_column(Integer)
    computed_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=utcnow)


class HealthCheck(Base):
    __tablename__ = "health_checks"
    __table_args__ = (
        CheckConstraint("status IN ('open', 'done', 'expired')", name="status_valid"),
        Index("ix_health_checks_status_due_at", "status", "due_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(32))
    requested_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    due_at: Mapped[dt.datetime] = mapped_column(UTCDateTime)
    reason: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="open", server_default="open")
    result_json: Mapped[Any | None] = mapped_column(JSON)


class PlanItem(Base):
    __tablename__ = "plan_items"
    __table_args__ = (
        CheckConstraint("type IN ('Training', 'Wellness')", name="type_valid"),
        CheckConstraint("created_by IN ('coach', 'user')", name="created_by_valid"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    date: Mapped[dt.date] = mapped_column(Date, index=True)
    time: Mapped[dt.time | None] = mapped_column(Time)
    title: Mapped[str] = mapped_column(String(255))
    minutes: Mapped[int] = mapped_column(Integer)
    type: Mapped[str] = mapped_column(String(16))
    note: Mapped[str | None] = mapped_column(Text)
    done: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    created_by: Mapped[str] = mapped_column(String(16), default="coach")
    calendar_uid: Mapped[str | None] = mapped_column(String(255))


class ChatMessage(Base):
    __tablename__ = "chat_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    role: Mapped[str] = mapped_column(String(16))
    content: Mapped[str] = mapped_column(Text, default="")
    tool_calls_json: Mapped[Any | None] = mapped_column(JSON)
    created_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)


class CoachMemory(Base):
    """User-editable coach memory (goals, injuries, preferences)."""

    __tablename__ = "coach_memory"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value: Mapped[str] = mapped_column(Text)


class Insight(Base):
    __tablename__ = "insights"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    kind: Mapped[str] = mapped_column(String(64))
    severity: Mapped[str] = mapped_column(String(16))
    title: Mapped[str] = mapped_column(String(255))
    body: Mapped[str] = mapped_column(Text)
    dedupe_key: Mapped[str] = mapped_column(String(128), unique=True)
    delivered_at: Mapped[dt.datetime | None] = mapped_column(UTCDateTime)


class AgentLog(Base):
    """Agent activity; `detail` holds metadata only, never raw health values."""

    __tablename__ = "agent_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    job: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(64))
    detail: Mapped[str | None] = mapped_column(Text)


class Setting(Base):
    """Key/value settings; `value` is JSON so flags and numbers keep their type."""

    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value: Mapped[Any] = mapped_column(JSON)


class PushSubscription(Base):
    """Web Push subscription; `keys` holds the `p256dh`/`auth` object from the browser."""

    __tablename__ = "push_subscriptions"

    endpoint: Mapped[str] = mapped_column(String(1024), primary_key=True)
    keys: Mapped[Any] = mapped_column(JSON)
    created_at: Mapped[dt.datetime] = mapped_column(UTCDateTime, default=utcnow)
