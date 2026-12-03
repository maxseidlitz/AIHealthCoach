"""Routes of the "Trends" screen, read from ``daily_summary`` and the raw tables."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analytics.baselines import BASELINE_WINDOW_DAYS, baseline
from app.analytics.timeutil import day_bounds, local_day
from app.api.auth import require_api_auth
from app.api.common import iso_z
from app.api.overview import event_out, load_effect_out
from app.db.models import CalendarEvent, Workout
from app.db.session import get_session
from app.tools._common import rnd, summaries, today_of, tz
from app.tools.trend import COLUMN, DIGITS

router = APIRouter(prefix="/api", tags=["trends"], dependencies=[Depends(require_api_auth)])

TREND_DAYS = (14, 30, 60, 90)
# UI metric -> (metric name of ``app.tools.trend``, unit)
METRICS: dict[str, tuple[str, str]] = {
    "hrv": ("hrv", "ms"),
    "sleep": ("sleep_h", "h"),
    "rhr": ("rhr", "bpm"),
    "cal": ("cal_h", "h"),
    "steps": ("steps", "Schritte"),
    "stress": ("stress", "1-5"),
}


@router.get("/trend")
def get_trend(
    session: Annotated[Session, Depends(get_session)],
    metric: Annotated[Literal["hrv", "sleep", "rhr", "cal", "steps", "stress"], Query()],
    days: Annotated[int, Query()] = 30,
) -> dict[str, Any]:
    if days not in TREND_DAYS:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="invalid days")
    tool_metric, unit = METRICS[metric]
    digits = DIGITS[tool_metric]
    today = today_of(datetime.now(UTC))
    first = today - timedelta(days=days - 1)
    rows = summaries(session, first - timedelta(days=BASELINE_WINDOW_DAYS), today)
    series: dict[date, float | None] = {}
    for d, row in rows.items():
        value = getattr(row, COLUMN[tool_metric])
        series[d] = None if value is None else float(value)
    points = [
        {"date": d.isoformat(), "value": rnd(series.get(d), digits)}
        for d in (first + timedelta(days=i) for i in range(days))
    ]
    values = [v for d, v in series.items() if d >= first and v is not None]
    return {
        "metric": metric,
        "unit": unit,
        "points": points,
        "avg": rnd(sum(values) / len(values), max(digits, 1)) if values else None,
        "min": rnd(min(values), digits) if values else None,
        "max": rnd(max(values), digits) if values else None,
        "baseline": rnd(baseline(series, today), digits),
    }


@router.get("/patterns")
def get_patterns(session: Annotated[Session, Depends(get_session)]) -> dict[str, Any]:
    return {"load_effect": load_effect_out(session, today_of(datetime.now(UTC)))}


@router.get("/workouts")
def get_workouts(
    session: Annotated[Session, Depends(get_session)],
    days: Annotated[int, Query(ge=1, le=90)] = 30,
) -> list[dict[str, Any]]:
    """Workouts of the last ``days`` local days, newest first."""
    first, _ = day_bounds(today_of(datetime.now(UTC)) - timedelta(days=days - 1), tz())
    rows = session.scalars(
        select(Workout).where(Workout.start >= first).order_by(Workout.start.desc(), Workout.id)
    ).all()
    return [
        {
            "date": local_day(w.start, tz()).isoformat(),
            "type": w.type,
            "minutes": round(w.duration_min),
            "start": iso_z(w.start),
        }
        for w in rows
    ]


@router.get("/calendar")
def get_calendar(
    session: Annotated[Session, Depends(get_session)],
    days: Annotated[int, Query(ge=1, le=14)] = 7,
) -> list[dict[str, Any]]:
    """Events of today and the following days, grouped by local start day (days with events)."""
    zone = tz()
    today = today_of(datetime.now(UTC))
    start, _ = day_bounds(today, zone)
    _, end = day_bounds(today + timedelta(days=days - 1), zone)
    rows = session.scalars(
        select(CalendarEvent)
        .where(CalendarEvent.end > start, CalendarEvent.start < end)
        .order_by(CalendarEvent.start, CalendarEvent.id)
    ).all()
    grouped: dict[date, list[dict[str, Any]]] = {}
    for ev in rows:
        grouped.setdefault(max(local_day(ev.start, zone), today), []).append(event_out(ev))
    return [{"date": d.isoformat(), "events": grouped[d]} for d in sorted(grouped)]
