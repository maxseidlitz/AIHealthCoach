"""E2 (plan M5 "Trends", brief §9 get_trend/get_patterns/get_calendar, §12.1): trend, patterns,
workouts, calendar endpoints.

Expectations are recomputed from the seeded ``daily_summary``/``workouts``/``calendar_events``
rows (the plan says the trend comes "direkt aus daily_summary").
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db.models import CalendarEvent, DailySummary, Setting, Workout
from tests.api.conftest import BERLIN, local_today

COLUMN = {
    "hrv": "hrv_ms",
    "sleep": "sleep_h",
    "rhr": "rhr",
    "cal": "cal_h",
    "steps": "steps",
    "stress": "stress",
}


def _rows(session: Session) -> dict[date, DailySummary]:
    session.expire_all()
    return {r.date: r for r in session.scalars(select(DailySummary))}


def _local(day: date, at: time) -> datetime:
    return datetime.combine(day, at, tzinfo=BERLIN).astimezone(UTC)


# --- trend ---------------------------------------------------------------------------------


@pytest.mark.parametrize("metric", list(COLUMN))
@pytest.mark.parametrize("days", [14, 30, 60, 90])
def test_trend_matches_daily_summary(
    api: TestClient, session: Session, metric: str, days: int
) -> None:
    resp = api.get("/api/trend", params={"metric": metric, "days": days})
    assert resp.status_code == 200
    body = resp.json()
    assert set(body) == {"metric", "unit", "points", "avg", "min", "max", "baseline"}
    assert body["metric"] == metric
    assert isinstance(body["unit"], str)
    today = local_today()
    expected_dates = [(today - timedelta(days=days - 1 - i)).isoformat() for i in range(days)]
    assert [p["date"] for p in body["points"]] == expected_dates
    rows = _rows(session)
    values: list[float] = []
    for point in body["points"]:
        row = rows.get(date.fromisoformat(point["date"]))
        raw = getattr(row, COLUMN[metric]) if row is not None else None
        if raw is None:
            assert point["value"] is None
        else:
            assert point["value"] == pytest.approx(raw, abs=0.06)
            values.append(float(raw))
    tol = 0.51 if metric == "steps" else 0.06  # steps are rounded to whole numbers
    assert body["avg"] == pytest.approx(sum(values) / len(values), abs=tol)
    assert body["min"] == pytest.approx(min(values), abs=tol)
    assert body["max"] == pytest.approx(max(values), abs=tol)


def test_trend_hrv_values_from_seed(api: TestClient) -> None:
    points = api.get("/api/trend", params={"metric": "hrv", "days": 14}).json()["points"]
    assert [p["value"] for p in points[-4:]] == [47, 45, 43, 41]  # seed: declining last 4 days


def test_trend_baseline_equals_overview_baseline(api: TestClient) -> None:
    overview = api.get("/api/overview").json()
    for metric, key in (
        ("hrv", "hrv_baseline"),
        ("rhr", "rhr_baseline"),
        ("sleep", "sleep_baseline_h"),
    ):
        body = api.get("/api/trend", params={"metric": metric, "days": 30}).json()
        assert body["baseline"] == pytest.approx(overview[key], abs=0.06), metric


def test_trend_missing_days_are_null_points(api: TestClient, session: Session) -> None:
    today = local_today()
    gap = [today - timedelta(days=d) for d in (3, 4, 5)]
    session.execute(delete(DailySummary).where(DailySummary.date.in_(gap)))
    session.commit()
    body = api.get("/api/trend", params={"metric": "hrv", "days": 14}).json()
    by_date = {p["date"]: p["value"] for p in body["points"]}
    assert len(body["points"]) == 14
    for d in gap:
        assert by_date[d.isoformat()] is None
    present = [v for v in by_date.values() if v is not None]
    assert len(present) == 11
    assert body["avg"] == pytest.approx(sum(present) / 11, abs=0.06)


def test_trend_window_longer_than_history(api: TestClient) -> None:
    body = api.get("/api/trend", params={"metric": "steps", "days": 90}).json()
    assert len(body["points"]) == 90
    assert [p["value"] for p in body["points"][:30]] == [None] * 30  # only 60 days seeded
    assert all(p["value"] is not None for p in body["points"][30:])


def test_trend_empty_database(empty_api: TestClient) -> None:
    body = empty_api.get("/api/trend", params={"metric": "hrv", "days": 14}).json()
    assert body["metric"] == "hrv"
    assert all(p["value"] is None for p in body["points"])
    assert body["avg"] is None
    assert body["min"] is None
    assert body["max"] is None
    assert body["baseline"] is None


def test_trend_with_fewer_than_10_days_has_no_baseline(
    empty_api: TestClient, session: Session
) -> None:
    from scripts.seed_testdata import seed

    seed(session, days=9, seed=7, today=local_today())  # 8 prior days: below the 10-day minimum
    session.commit()
    body = empty_api.get("/api/trend", params={"metric": "hrv", "days": 14}).json()
    assert body["baseline"] is None
    assert body["avg"] is not None


@pytest.mark.parametrize(
    "params",
    [
        {"metric": "weight", "days": 14},
        {"metric": "", "days": 14},
        {"days": 14},
        {"metric": "hrv", "days": 7},
        {"metric": "hrv", "days": 91},
        {"metric": "hrv", "days": 0},
        {"metric": "hrv", "days": -14},
        {"metric": "hrv", "days": "viele"},
    ],
)
def test_trend_invalid_params_422(api: TestClient, params: dict[str, Any]) -> None:
    resp = api.get("/api/trend", params=params)
    assert resp.status_code == 422


def test_trend_not_blocked_by_share_daily_data_false(api: TestClient, session: Session) -> None:
    session.add(Setting(key="share_daily_data", value=False))
    session.commit()
    body = api.get("/api/trend", params={"metric": "hrv", "days": 14}).json()
    assert body["points"][-1]["value"] == pytest.approx(41.0, abs=0.05)
    assert body["avg"] is not None


# --- patterns ------------------------------------------------------------------------------


def test_patterns_load_effect_equals_overview(api: TestClient) -> None:
    patterns = api.get("/api/patterns")
    assert patterns.status_code == 200
    assert set(patterns.json()) == {"load_effect"}
    assert patterns.json()["load_effect"] == api.get("/api/overview").json()["load_effect"]


def test_patterns_empty_database(empty_api: TestClient) -> None:
    assert empty_api.get("/api/patterns").json() == {"load_effect": None}


def test_patterns_not_blocked_by_share_daily_data_false(api: TestClient, session: Session) -> None:
    expected = api.get("/api/patterns").json()
    session.add(Setting(key="share_daily_data", value=False))
    session.commit()
    resp = api.get("/api/patterns")
    assert resp.status_code == 200
    assert resp.json() == expected


# --- workouts ------------------------------------------------------------------------------


def test_workouts_newest_first_and_shape(api: TestClient, session: Session) -> None:
    resp = api.get("/api/workouts", params={"days": 90})
    assert resp.status_code == 200
    items = resp.json()
    db = session.scalars(select(Workout)).all()
    assert len(items) == len(db) > 0
    for item in items:
        assert set(item) == {"date", "type", "minutes", "start"}
        assert item["type"] in {"Lauf Zone 2", "Intervalle", "Langer Lauf"}
        assert item["minutes"] in (35, 45, 70)
        assert item["start"].endswith("Z")
        start = datetime.fromisoformat(item["start"].replace("Z", "+00:00"))
        assert item["date"] == start.astimezone(BERLIN).date().isoformat()
    starts = [i["start"] for i in items]
    assert starts == sorted(starts, reverse=True)


def test_workouts_day_window(api: TestClient, session: Session) -> None:
    today = local_today()
    items = api.get("/api/workouts", params={"days": 14}).json()
    dates = {date.fromisoformat(i["date"]) for i in items}
    assert all(today - timedelta(days=14) <= d <= today for d in dates)
    required = [
        w
        for w in session.scalars(select(Workout)).all()
        if w.start.astimezone(BERLIN).date() >= today - timedelta(days=13)
    ]
    assert len(items) >= len(required)


def test_workouts_local_date_near_midnight(empty_api: TestClient, session: Session) -> None:
    yesterday = local_today() - timedelta(days=1)
    start = _local(yesterday, time(0, 30))  # UTC date is the day before yesterday
    session.add(
        Workout(
            type="Spaziergang",
            start=start,
            end=start + timedelta(minutes=20),
            duration_min=20.0,
            source="test",
            source_id="w-edge",
        )
    )
    session.commit()
    items = empty_api.get("/api/workouts", params={"days": 7}).json()
    assert [(i["date"], i["minutes"]) for i in items] == [(yesterday.isoformat(), 20)]


def test_workouts_days_limit(api: TestClient) -> None:
    assert api.get("/api/workouts", params={"days": 91}).status_code == 422
    assert api.get("/api/workouts", params={"days": 0}).status_code == 422
    assert api.get("/api/workouts").status_code == 200


def test_workouts_empty_database(empty_api: TestClient) -> None:
    assert empty_api.get("/api/workouts").json() == []


# --- calendar ------------------------------------------------------------------------------


def test_calendar_today_and_following_days(api: TestClient, session: Session) -> None:
    today = local_today()
    resp = api.get("/api/calendar", params={"days": 14})
    assert resp.status_code == 200
    days = resp.json()
    assert [d["date"] for d in days] == sorted(d["date"] for d in days)
    assert all(set(d) == {"date", "events"} for d in days)
    assert days[0]["date"] == today.isoformat()
    first = days[0]["events"]
    assert [(e["start_local"], e["minutes"], e["title"]) for e in first] == [
        ("08:30", 90, "Vorlesung"),
        ("10:15", 60, "Projektmeeting"),
        ("11:30", 30, "Jour fixe"),
        ("13:00", 90, "Workshop"),
        ("14:45", 30, "Team-Call"),
        ("15:30", 60, "Review"),
        ("16:45", 30, "Lerngruppe"),
    ]
    assert all(set(e) >= {"start", "start_local", "minutes", "title", "all_day"} for e in first)
    last = today + timedelta(days=13)
    assert all(today <= date.fromisoformat(d["date"]) <= last for d in days)
    window_end = _local(today + timedelta(days=14), time(0))
    total = session.scalars(
        select(CalendarEvent).where(
            CalendarEvent.start >= _local(today, time(0)), CalendarEvent.start < window_end
        )
    ).all()
    assert sum(len(d["events"]) for d in days) == len(total)


def test_calendar_days_parameter_limits_window(api: TestClient) -> None:
    today = local_today()
    days = api.get("/api/calendar", params={"days": 2}).json()
    assert all(today <= date.fromisoformat(d["date"]) <= today + timedelta(days=1) for d in days)


def test_calendar_days_limit(api: TestClient) -> None:
    assert api.get("/api/calendar", params={"days": 15}).status_code == 422
    assert api.get("/api/calendar", params={"days": 0}).status_code == 422


def test_calendar_excludes_past_events(api: TestClient) -> None:
    today = local_today()
    days = api.get("/api/calendar", params={"days": 14}).json()
    assert all(date.fromisoformat(d["date"]) >= today for d in days)


def test_calendar_empty_database(empty_api: TestClient) -> None:
    days = empty_api.get("/api/calendar").json()
    assert all(d["events"] == [] for d in days)
