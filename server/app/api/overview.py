"""``GET /api/overview``: the "Heute" screen, read directly from the database.

Built on ``app.tools.overview.build_overview`` (same readiness, baselines, streak, debt and
preview) with ``shared=True``: ``share_daily_data`` restricts the AI tools only, never the
user's own UI (brief §13, docs/loop/m5-plan.md).
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analytics.patterns import LOAD_EFFECT_DAYS, load_effect
from app.analytics.timeutil import day_bounds
from app.api.common import iso_z
from app.api.health_checks import overview_checks
from app.db.models import CalendarEvent, DailySummary, Insight, Sample, Setting
from app.tools._common import BASELINE_LOOKBACK_DAYS, hhmm, lookback, rnd, summaries, today_of, tz
from app.tools.overview import build_overview

MAX_INSIGHTS = 10
READINESS_GOOD = 80
READINESS_LIMITED = 60


def readiness_label(value: int | None) -> str | None:
    """Thresholds of ``readyText`` in docs/prototype/index.html."""
    if value is None:
        return None
    if value >= READINESS_GOOD:
        return "good"
    return "limited" if value >= READINESS_LIMITED else "low"


def event_out(ev: CalendarEvent) -> dict[str, Any]:
    return {
        "start": iso_z(ev.start),
        "start_local": "00:00" if ev.all_day else hhmm(ev.start),
        "minutes": 0 if ev.all_day else round((ev.end - ev.start).total_seconds() / 60),
        "title": ev.title,
        "all_day": ev.all_day,
    }


def load_effect_out(session: Session, today: date) -> dict[str, Any] | None:
    rows = summaries(session, lookback(today, LOAD_EFFECT_DAYS + BASELINE_LOOKBACK_DAYS), today)
    effect = load_effect(
        {d: r.cal_h for d, r in rows.items()}, {d: r.hrv_ms for d, r in rows.items()}, today
    )
    if effect is None:
        return None
    return {
        "mean_hrv_high": rnd(effect.mean_hrv_high, 1),
        "mean_hrv_normal": rnd(effect.mean_hrv_normal, 1),
        "diff": rnd(effect.diff, 1),
        "n_high": effect.n_high,
        "n_normal": effect.n_normal,
    }


def _brief(session: Session, today_iso: str) -> dict[str, str] | None:
    row = session.get(Setting, "brief")
    value = row.value if row is not None else None
    if (
        isinstance(value, dict)
        and value.get("date") == today_iso
        and isinstance(value.get("text"), str)
        and isinstance(value.get("created_at"), str)
    ):
        return {"text": value["text"], "created_at": value["created_at"]}
    return None


def get_ui_overview(session: Session, now: datetime) -> dict[str, Any]:
    base = build_overview(session, now, shared=True)
    today = today_of(now)
    zone = tz()
    start, end = day_bounds(today, zone)
    today_vals = base["today"]
    baselines = base["baselines"]
    load = base["load"]
    row = summaries(session, today, today).get(today)

    latest = session.scalars(
        select(Sample)
        .where(Sample.metric == "hrv", Sample.start >= start, Sample.start < end)
        .order_by(Sample.start.desc())
        .limit(1)
    ).first()
    events = session.scalars(
        select(CalendarEvent)
        .where(CalendarEvent.end > start, CalendarEvent.start < end)
        .order_by(CalendarEvent.start, CalendarEvent.id)
    ).all()
    insights = session.scalars(
        select(Insight)
        .where(Insight.created_at >= start, Insight.created_at < end)
        .order_by(Insight.created_at.desc(), Insight.id.desc())
        .limit(MAX_INSIGHTS)
    ).all()
    has_data = session.scalars(select(DailySummary.date).limit(1)).first() is not None
    checkin = base["checkin_today"]
    readiness: int | None = base["readiness"]
    return {
        "date": base["date"],
        "data_state": "ok" if has_data else "empty",
        "readiness": readiness,
        "readiness_label": readiness_label(readiness),
        "hrv_ms": today_vals["hrv_ms"],
        "hrv_latest_ms": rnd(latest.value, 1) if latest else None,
        "hrv_baseline": baselines["hrv_ms"],
        "rhr": today_vals["rhr"],
        "rhr_baseline": baselines["rhr"],
        "sleep_h": today_vals["sleep_h"],
        "sleep_baseline_h": baselines["sleep_h"],
        "meetings": load["today_meetings"],
        "cal_h": load["today_cal_h"],
        "work_h": rnd(row.work_h, 2) if row else None,
        "hrv_streak": base["hrv_streak_days"],
        "sleep_debt_h": base["sleep_debt_h"],
        "preview": {"hours": load["next_days_cal_h"], "events": load["next_days_events"]},
        "load_effect": load_effect_out(session, today),
        "checkin": (
            {"stress": checkin["stress"], "energy": checkin["energy"], "mood": checkin["mood"]}
            if checkin
            else None
        ),
        "goal": base["goal"],
        "events_today": [event_out(e) for e in events],
        "insights": [
            {
                "id": i.id,
                "kind": i.kind,
                "severity": i.severity,
                "title": i.title,
                "body": i.body,
                "created_at": iso_z(i.created_at),
            }
            for i in insights
        ],
        "health_checks": overview_checks(session, start, end),
        "brief": _brief(session, base["date"]),
    }
