"""get_overview: today's readiness, baselines, streak, sleep debt, load, check-in, goal.

If ``share_daily_data`` is not exactly true (fail closed) the raw per-day values (today's
sleep/HRV/RHR, check-in, baselines) are omitted; readiness, streak, sleep debt, calendar load,
goal and date remain, plus ``locked: true``.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analytics.baselines import baseline
from app.analytics.patterns import hrv_streak, preview_load, sleep_debt
from app.analytics.timeutil import day_bounds
from app.db.models import CalendarEvent, Checkin, CoachMemory
from app.tools._common import (
    BASELINE_LOOKBACK_DAYS,
    daily_data_shared,
    hhmm,
    lookback,
    rnd,
    summaries,
    today_of,
    tz,
)
from app.tools.registry import Tool, ToolInput, register

PREVIEW_DAYS = 5


class OverviewInput(ToolInput):
    pass


def get_overview(session: Session, args: OverviewInput, now: datetime) -> dict[str, Any]:
    # Fail closed (see app.tools.settings.flag_enabled).
    return build_overview(session, now, shared=daily_data_shared(session))


def build_overview(session: Session, now: datetime, *, shared: bool) -> dict[str, Any]:
    """The overview dict; ``shared=False`` omits the raw per-day values (AI tool lock).

    The PWA reads it with ``shared=True``: the lock only restricts what the AI may see.
    """
    zone = tz()
    today = today_of(now)
    rows = summaries(session, lookback(today), today)
    hrv = {d: r.hrv_ms for d, r in rows.items()}
    rhr = {d: r.rhr for d, r in rows.items()}
    sleep = {d: r.sleep_h for d, r in rows.items()}
    row = rows.get(today)

    window_start, _ = day_bounds(today + timedelta(days=1), zone)
    _, window_end = day_bounds(today + timedelta(days=PREVIEW_DAYS), zone)
    events = session.execute(
        select(CalendarEvent.start, CalendarEvent.end, CalendarEvent.all_day).where(
            CalendarEvent.end > window_start, CalendarEvent.start < window_end
        )
    ).all()
    preview = preview_load([(s, e, a) for s, e, a in events], today, zone, PREVIEW_DAYS)

    start, end = day_bounds(today, zone)
    checkin = session.scalars(
        select(Checkin).where(Checkin.at >= start, Checkin.at < end).order_by(Checkin.at.desc())
    ).first()
    goal = session.get(CoachMemory, "goal")

    out: dict[str, Any] = {
        "date": today.isoformat(),
        "locked": not shared,
        "readiness": row.readiness if row else None,
        "hrv_streak_days": hrv_streak(hrv, today, max_days=BASELINE_LOOKBACK_DAYS),
        "sleep_debt_h": sleep_debt(sleep, today),
        "load": {
            "today_cal_h": rnd(row.cal_h, 2) if row else None,
            "today_meetings": row.meetings if row else None,
            "next_days": PREVIEW_DAYS,
            "next_days_cal_h": preview.hours,
            "next_days_events": preview.events,
        },
        "goal": goal.value if goal else None,
    }
    if shared:
        out["today"] = {
            "sleep_h": rnd(row.sleep_h, 2) if row else None,
            "hrv_ms": rnd(row.hrv_ms, 1) if row else None,
            "rhr": rnd(row.rhr, 1) if row else None,
        }
        out["baselines"] = {
            "hrv_ms": rnd(baseline(hrv, today), 1),
            "rhr": rnd(baseline(rhr, today), 1),
            "sleep_h": rnd(baseline(sleep, today), 2),
        }
        out["checkin_today"] = (
            {
                "time": hhmm(checkin.at),
                "stress": checkin.stress,
                "energy": checkin.energy,
                "mood": checkin.mood,
            }
            if checkin
            else None
        )
    return out


register(
    Tool(
        name="get_overview",
        description=(
            "Heutiger Überblick: Readiness (0-100), Baselines (HRV, Ruhepuls, Schlaf), "
            "HRV-Streak, Schlafdefizit (7 Tage), Termin-Last heute und Vorschau der "
            "nächsten 5 Tage, heutiger Check-in und Ziel. Nur Aggregate; bei gesperrten "
            "Tageswerten (locked=true) ohne Rohwerte, Baselines und Check-in."
        ),
        input_model=OverviewInput,
        handler=get_overview,
    )
)
