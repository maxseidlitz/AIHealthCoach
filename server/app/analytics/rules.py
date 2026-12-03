"""Rule engine: turns analytics into ``insights`` (brief §8, docs/loop/m1-plan.md).

Every rule fires at most once per local day: ``dedupe_key = f"{rule}:{T.isoformat()}"``;
an existing key suppresses a new insight. Titles and bodies follow ``alerts()`` in
docs/prototype/index.html. Nothing here logs health values.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analytics.baselines import BASELINE_WINDOW_DAYS
from app.analytics.patterns import hrv_streak, preview_load, sleep_debt
from app.analytics.timeutil import day_bounds, local_day
from app.config import get_settings
from app.db.models import CalendarEvent, Checkin, DailySummary, HealthCheck, Insight

HRV_STREAK_MIN = 3
HRV_STREAK_HIGH = 5
SLEEP_DEBT_MIN_H = 3.0
HEAVY_WEEK_MIN_H = 24.0
PREVIEW_DAYS = 5
CHECKIN_REMINDER_AT = time(19, 0)
# daily_summary is loaded only for [today - SUMMARY_LOOKBACK_DAYS, today]: enough for
# the 30-day baseline, the 7-day sleep debt and an HRV streak of up to 31 days.
SUMMARY_LOOKBACK_DAYS = BASELINE_WINDOW_DAYS + 31
RULES: tuple[str, ...] = (
    "hrv_streak",
    "sleep_debt",
    "heavy_week",
    "missing_checkin",
    "missing_measurement",
)


def _fmt_num(v: float) -> str:
    """Number like JavaScript's default string conversion (``6.5``, ``6``)."""
    return str(int(v)) if float(v).is_integer() else f"{v:g}"


def _h2m(h: float) -> str:
    """Hours as ``H:MM`` like ``h2m`` in the prototype."""
    hours = math.floor(h)
    minutes = math.floor((h % 1) * 60 + 0.5)
    if minutes == 60:
        hours, minutes = hours + 1, 0
    return f"{hours}:{minutes:02d}"


def dedupe_key(rule: str, day: date) -> str:
    return f"{rule}:{day.isoformat()}"


def _summaries(session: Session, today: date) -> dict[date, DailySummary]:
    return {
        row.date: row
        for row in session.scalars(
            select(DailySummary).where(
                DailySummary.date >= today - timedelta(days=SUMMARY_LOOKBACK_DAYS),
                DailySummary.date <= today,
            )
        )
    }


def evaluate_rules(session: Session, now: datetime) -> list[Insight]:
    """Evaluate all rules for the local day of ``now``; return only newly created insights.

    Reads ``daily_summary``, ``calendar_events``, ``checkins`` and ``health_checks``.
    New insights are added to the session and flushed, not committed.
    """
    tz = ZoneInfo(get_settings().timezone)
    today = local_day(now, tz)
    rows = _summaries(session, today)
    existing = set(
        session.scalars(
            select(Insight.dedupe_key).where(
                Insight.dedupe_key.in_([dedupe_key(rule, today) for rule in RULES])
            )
        )
    )

    created: list[Insight] = []

    def emit(rule: str, severity: str, title: str, body: str) -> None:
        key = dedupe_key(rule, today)
        if key in existing:
            return
        existing.add(key)
        insight = Insight(
            created_at=now,
            kind=rule,
            severity=severity,
            title=title,
            body=body,
            dedupe_key=key,
            delivered_at=None,
        )
        session.add(insight)
        created.append(insight)

    rules: tuple[Callable[[], None], ...] = (
        lambda: _rule_hrv_streak(rows, today, emit),
        lambda: _rule_sleep_debt(rows, today, emit),
        lambda: _rule_heavy_week(session, today, tz, emit),
        lambda: _rule_missing_checkin(session, now, today, tz, emit),
        lambda: _rule_missing_measurement(session, now, tz, emit),
    )
    for rule in rules:
        rule()
    if created:
        session.flush()
    return created


_Emit = Callable[[str, str, str, str], None]


def _rule_hrv_streak(rows: dict[date, DailySummary], today: date, emit: _Emit) -> None:
    # The loaded window holds at most SUMMARY_LOOKBACK_DAYS + 1 days.
    streak = hrv_streak(
        {d: r.hrv_ms for d, r in rows.items()}, today, max_days=SUMMARY_LOOKBACK_DAYS + 1
    )
    if streak < HRV_STREAK_MIN:
        return
    row = rows.get(today)
    meetings = row.meetings if row is not None and row.meetings is not None else 0
    cal_h = row.cal_h if row is not None and row.cal_h is not None else 0.0
    emit(
        "hrv_streak",
        "high" if streak >= HRV_STREAK_HIGH else "medium",
        f"HRV seit {streak} Tagen unter Baseline",
        f"Heute {meetings} Termine ({_fmt_num(cal_h)} h). Intensität raus, Zone 2 rein.",
    )


def _rule_sleep_debt(rows: dict[date, DailySummary], today: date, emit: _Emit) -> None:
    debt = sleep_debt({d: r.sleep_h for d, r in rows.items()}, today)
    if debt < SLEEP_DEBT_MIN_H:
        return
    emit(
        "sleep_debt",
        "medium",
        f"Schlafdefizit {_h2m(debt)} h in 7 Tagen",
        "Zielzeit fürs Licht aus: 22:45.",
    )


def _rule_heavy_week(session: Session, today: date, tz: ZoneInfo, emit: _Emit) -> None:
    window_start, _ = day_bounds(today + timedelta(days=1), tz)
    _, window_end = day_bounds(today + timedelta(days=PREVIEW_DAYS), tz)
    events = session.execute(
        select(CalendarEvent.start, CalendarEvent.end, CalendarEvent.all_day).where(
            CalendarEvent.start < window_end, CalendarEvent.end > window_start
        )
    ).all()
    preview = preview_load(
        ((s, e, all_day) for s, e, all_day in events), today, tz, days=PREVIEW_DAYS
    )
    if preview.hours < HEAVY_WEEK_MIN_H:
        return
    emit(
        "heavy_week",
        "medium",
        f"Volle Woche voraus: {preview.events} Termine",
        f"{_fmt_num(round(preview.hours, 1))} h in den nächsten {PREVIEW_DAYS} Tagen. "
        "Ich plane Erholung hinter den letzten Termin.",
    )


def _rule_missing_checkin(
    session: Session, now: datetime, today: date, tz: ZoneInfo, emit: _Emit
) -> None:
    if now.astimezone(tz).time() < CHECKIN_REMINDER_AT:
        return
    start, end = day_bounds(today, tz)
    has_checkin = session.execute(
        select(Checkin.id).where(Checkin.at >= start, Checkin.at < end).limit(1)
    ).first()
    if has_checkin is not None:
        return
    emit(
        "missing_checkin",
        "low",
        "Check-in fehlt heute",
        "Wie gestresst bist du? Zwei Taps reichen.",
    )


def _rule_missing_measurement(session: Session, now: datetime, tz: ZoneInfo, emit: _Emit) -> None:
    due = session.scalars(
        select(HealthCheck.due_at)
        .where(HealthCheck.status == "open", HealthCheck.due_at < now)
        .order_by(HealthCheck.due_at)
        .limit(1)
    ).first()
    if due is None:
        return
    local_due = due.astimezone(tz)
    since = (
        f"{local_due:%H:%M}"
        if local_due.date() == now.astimezone(tz).date()
        else f"{local_due:%d.%m. %H:%M}"
    )
    emit(
        "missing_measurement",
        "low",
        "Messung steht noch aus",
        f"Seit {since} Uhr fällig. Eine Minute reicht.",
    )
