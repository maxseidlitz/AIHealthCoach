"""E2 (plan M5 "Heute", brief §8, §12.1): ``GET /api/overview`` and the check-in endpoints.

Expectations are derived by hand from the spec: the seed (``scripts.seed_testdata``, brief §14)
fixes today's HRV (41 ms, the last of the declining 47/45/43/41), sleep (6.2 h), the 7 agenda
items of today (6.5 h) and the open health check; baselines/readiness follow brief §8 and are
recomputed here from ``daily_summary`` rows.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import CalendarEvent, Checkin, DailySummary, Insight, Setting
from tests.api.conftest import BERLIN, cookie_header, local_today, login_token

OVERVIEW_KEYS = {
    "date",
    "data_state",
    "readiness",
    "readiness_label",
    "hrv_ms",
    "hrv_latest_ms",
    "hrv_baseline",
    "rhr",
    "rhr_baseline",
    "sleep_h",
    "sleep_baseline_h",
    "meetings",
    "cal_h",
    "work_h",
    "hrv_streak",
    "sleep_debt_h",
    "preview",
    "load_effect",
    "checkin",
    "goal",
    "events_today",
    "insights",
    "health_checks",
    "brief",
}
TODAY_AGENDA = [
    ("08:30", 90, "Vorlesung"),
    ("10:15", 60, "Projektmeeting"),
    ("11:30", 30, "Jour fixe"),
    ("13:00", 90, "Workshop"),
    ("14:45", 30, "Team-Call"),
    ("15:30", 60, "Review"),
    ("16:45", 30, "Lerngruppe"),
]


def _local_to_utc(day: date, at: time) -> datetime:
    return datetime.combine(day, at, tzinfo=BERLIN).astimezone(UTC)


def _summaries(session: Session) -> dict[date, DailySummary]:
    session.expire_all()
    return {r.date: r for r in session.scalars(select(DailySummary))}


# --- empty state ---------------------------------------------------------------------------


def test_overview_empty_database(empty_api: TestClient) -> None:
    resp = empty_api.get("/api/overview")
    assert resp.status_code == 200
    body = resp.json()
    assert set(body) == OVERVIEW_KEYS
    assert body["data_state"] == "empty"
    assert body["date"] == local_today().isoformat()
    for key in (
        "readiness",
        "readiness_label",
        "hrv_ms",
        "hrv_latest_ms",
        "hrv_baseline",
        "rhr",
        "rhr_baseline",
        "sleep_h",
        "sleep_baseline_h",
        "load_effect",
        "checkin",
        "goal",
        "brief",
    ):
        assert body[key] is None, key
    assert body["hrv_streak"] == 0
    assert body["events_today"] == []
    assert body["insights"] == []
    assert body["health_checks"] == []


def test_overview_empty_state_after_login_cookie(
    app_client: TestClient,
) -> None:
    token = login_token(app_client)
    body = app_client.get("/api/overview", headers=cookie_header(token)).json()
    assert body["data_state"] == "empty"


# --- seeded --------------------------------------------------------------------------------


def test_overview_shape_and_types(api: TestClient, seeded: date) -> None:
    body = api.get("/api/overview").json()
    assert set(body) == OVERVIEW_KEYS
    assert body["data_state"] == "ok"
    assert body["date"] == seeded.isoformat()
    assert isinstance(body["readiness"], int)
    assert 5 <= body["readiness"] <= 99  # brief §8 clamp
    assert body["readiness_label"] in {"good", "limited", "low"}
    for key in ("hrv_ms", "hrv_baseline", "rhr", "rhr_baseline", "sleep_h", "sleep_baseline_h"):
        assert isinstance(body[key], int | float), key
    assert isinstance(body["hrv_streak"], int)
    assert isinstance(body["sleep_debt_h"], int | float)
    assert set(body["preview"]) == {"hours", "events"}
    assert isinstance(body["events_today"], list)
    assert isinstance(body["insights"], list)
    assert isinstance(body["health_checks"], list)


def test_overview_today_values_from_seed(api: TestClient) -> None:
    body = api.get("/api/overview").json()
    assert body["hrv_ms"] == pytest.approx(41.0, abs=0.05)  # seed: last of 47/45/43/41
    assert body["sleep_h"] == pytest.approx(6.2, abs=0.01)  # seed: 372 asleep minutes
    assert body["meetings"] == 7  # seed: 7 agenda items today
    assert body["cal_h"] == pytest.approx(6.5, abs=0.01)  # 1.5+1+.5+1.5+.5+1+.5
    assert body["work_h"] in (None, 0, 0.0)  # no WORK_CALENDARS configured
    assert 55 <= body["rhr"] <= 59  # 54 + (52-41)*0.25 +- 1


def test_overview_baselines_follow_brief_8(api: TestClient, session: Session) -> None:
    body = api.get("/api/overview").json()
    rows = _summaries(session)
    today = local_today()
    window = [today - timedelta(days=i) for i in range(1, 31)]  # last 30 days without today

    def mean(field: str) -> float:
        values: list[float] = [
            v for d in window if d in rows and (v := getattr(rows[d], field)) is not None
        ]
        assert len(values) >= 10
        return float(sum(values) / len(values))

    assert body["hrv_baseline"] == pytest.approx(mean("hrv_ms"), abs=0.06)
    assert body["rhr_baseline"] == pytest.approx(mean("rhr"), abs=0.06)
    assert body["sleep_baseline_h"] == pytest.approx(mean("sleep_h"), abs=0.06)


def test_overview_readiness_matches_formula(api: TestClient) -> None:
    b = api.get("/api/overview").json()
    expected = (
        62
        + (b["hrv_ms"] - b["hrv_baseline"]) * 1.6
        + (b["sleep_h"] - 7.4) * 9
        - (b["rhr"] - b["rhr_baseline"]) * 2
        - max(0.0, b["cal_h"] - 4) * 2.5
    )
    expected = max(5.0, min(99.0, expected))
    assert b["readiness"] == pytest.approx(expected, abs=1.1)


def test_overview_hrv_streak_consistent_with_threshold(api: TestClient) -> None:
    b = api.get("/api/overview").json()
    # Brief §8: streak counts consecutive days up to today with HRV < baseline - 3 ms.
    below_today = b["hrv_ms"] < b["hrv_baseline"] - 3
    assert (b["hrv_streak"] >= 1) == below_today
    assert b["hrv_streak"] >= 1  # seed: 41 ms vs. a baseline around 50


def test_overview_sleep_debt_matches_formula(api: TestClient, session: Session) -> None:
    b = api.get("/api/overview").json()
    rows = _summaries(session)
    today = local_today()
    sleeps: list[float] = [
        v
        for d in (today - timedelta(days=i) for i in range(7))
        if d in rows and (v := rows[d].sleep_h) is not None
    ]
    expected = sum(max(0.0, 7.5 - h) for h in sleeps)
    assert b["sleep_debt_h"] == pytest.approx(expected, abs=0.06)


def test_overview_preview_is_next_five_days(api: TestClient, session: Session) -> None:
    b = api.get("/api/overview").json()
    today = local_today()
    first = _local_to_utc(today + timedelta(days=1), time(0))
    last = _local_to_utc(today + timedelta(days=6), time(0))
    session.expire_all()
    events = session.scalars(
        select(CalendarEvent).where(CalendarEvent.start >= first, CalendarEvent.start < last)
    ).all()
    assert b["preview"]["events"] == len(events)
    hours = sum((e.end - e.start).total_seconds() for e in events) / 3600
    assert b["preview"]["hours"] == pytest.approx(hours, abs=0.1)  # events do not overlap


def test_overview_events_today_agenda(api: TestClient) -> None:
    events = api.get("/api/overview").json()["events_today"]
    assert [(e["start_local"], e["minutes"], e["title"]) for e in events] == TODAY_AGENDA
    for e in events:
        assert set(e) >= {"start", "start_local", "minutes", "title", "all_day"}
        assert e["all_day"] is False
        assert e["start"].endswith("Z")
        utc = datetime.fromisoformat(e["start"].replace("Z", "+00:00"))
        assert utc.astimezone(BERLIN).strftime("%H:%M") == e["start_local"]


def test_overview_events_today_respect_local_day_boundaries(
    api: TestClient, session: Session
) -> None:
    today = local_today()
    session.add_all(
        [
            # 00:30 local today: stored in UTC of the previous calendar day in winter/summer.
            CalendarEvent(
                uid="edge-1",
                calendar="t",
                title="Mitternacht",
                start=_local_to_utc(today, time(0, 30)),
                end=_local_to_utc(today, time(0, 50)),
            ),
            # 23:45 local yesterday: belongs to yesterday although its UTC date may be today.
            CalendarEvent(
                uid="edge-2",
                calendar="t",
                title="Gestern spät",
                start=_local_to_utc(today - timedelta(days=1), time(23, 45)),
                end=_local_to_utc(today, time(0, 0)),
            ),
            CalendarEvent(
                uid="edge-3",
                calendar="t",
                title="Ganztägig",
                start=_local_to_utc(today, time(0)),
                end=_local_to_utc(today + timedelta(days=1), time(0)),
                all_day=True,
            ),
        ]
    )
    session.commit()
    events = api.get("/api/overview").json()["events_today"]
    by_title = {e["title"]: e for e in events}
    assert by_title["Mitternacht"]["start_local"] == "00:30"
    assert by_title["Mitternacht"]["minutes"] == 20
    assert "Gestern spät" not in by_title
    assert by_title["Ganztägig"]["all_day"] is True
    starts = [e["start"] for e in events]
    assert starts == sorted(starts)


def test_overview_load_effect_matches_brief_8(api: TestClient, session: Session) -> None:
    rows = _summaries(session)
    high: list[float] = []
    normal: list[float] = []
    for day, row in rows.items():
        nxt = rows.get(day + timedelta(days=1))
        if row.cal_h is None or nxt is None or nxt.hrv_ms is None:
            continue
        (high if row.cal_h > 5 else normal).append(nxt.hrv_ms)
    effect = api.get("/api/overview").json()["load_effect"]
    if len(high) >= 8 and len(normal) >= 8:
        assert effect is not None
        assert set(effect) == {"mean_hrv_high", "mean_hrv_normal", "diff", "n_high", "n_normal"}
        assert effect["n_high"] == len(high)
        assert effect["n_normal"] == len(normal)
        assert effect["mean_hrv_high"] == pytest.approx(sum(high) / len(high), abs=0.06)
        assert effect["mean_hrv_normal"] == pytest.approx(sum(normal) / len(normal), abs=0.06)
        # diff = mean(normal) - mean(high): the HRV drop after busy days (app.analytics.patterns).
        assert effect["diff"] == pytest.approx(
            effect["mean_hrv_normal"] - effect["mean_hrv_high"], abs=0.11
        )
    else:
        assert effect is None  # brief §8: only with >= 8 days per group


def test_overview_load_effect_null_with_too_few_days(
    empty_api: TestClient, session: Session
) -> None:
    from scripts.seed_testdata import seed

    seed(session, days=9, seed=7, today=local_today())
    session.commit()
    body = empty_api.get("/api/overview").json()
    assert body["load_effect"] is None
    assert body["hrv_baseline"] is None  # brief §8: baseline needs >= 10 data days (8 prior)
    assert body["data_state"] == "ok"


def test_overview_goal_from_coach_memory(api: TestClient) -> None:
    assert api.get("/api/overview").json()["goal"] is None
    assert api.put("/api/memory/goal", json={"value": "Halbmarathon unter 2 h"}).status_code in (
        200,
        204,
    )
    assert api.get("/api/overview").json()["goal"] == "Halbmarathon unter 2 h"


def test_overview_insights_today_max_10(api: TestClient, session: Session) -> None:
    now = datetime.now(UTC)
    for n in range(12):
        session.add(
            Insight(
                created_at=now - timedelta(seconds=n),
                kind="hrv_streak",
                severity="medium",
                title=f"Titel {n}",
                body="Text",
                dedupe_key=f"k-{n}",
            )
        )
    session.add(
        Insight(
            created_at=now - timedelta(days=2),
            kind="sleep_debt",
            severity="low",
            title="alt",
            body="Text",
            dedupe_key="old",
        )
    )
    session.commit()
    insights = api.get("/api/overview").json()["insights"]
    assert len(insights) == 10
    assert all(i["title"] != "alt" for i in insights)
    assert set(insights[0]) >= {"id", "kind", "severity", "title", "body", "created_at"}
    assert insights[0]["created_at"].endswith("Z")


def test_overview_health_checks_open_seeded(api: TestClient) -> None:
    checks = api.get("/api/overview").json()["health_checks"]
    assert len(checks) == 1
    check = checks[0]
    assert check["kind"] == "breathing_1min"
    assert check["status"] == "open"
    assert check["performed_at"] is None
    assert check["result"] is None
    assert check["due_at"].endswith("Z")
    assert "Erholung" in check["reason"]


def test_overview_not_blocked_by_share_daily_data_false(api: TestClient, session: Session) -> None:
    session.add(Setting(key="share_daily_data", value=False))
    session.commit()
    body = api.get("/api/overview").json()
    assert body["data_state"] == "ok"
    assert body["hrv_ms"] == pytest.approx(41.0, abs=0.05)
    assert isinstance(body["readiness"], int)
    assert len(body["events_today"]) == 7


# --- check-ins -----------------------------------------------------------------------------


def test_checkin_post_updates_daily_summary_and_overview(
    api: TestClient, session: Session, seeded: date
) -> None:
    assert api.get("/api/overview").json()["checkin"] is None  # seed: no check-in today
    resp = api.post(
        "/api/checkins", json={"stress": 4, "energy": 2, "mood": 3, "note": "synthetic"}
    )
    assert resp.status_code == 201
    assert api.get("/api/overview").json()["checkin"] == {"stress": 4, "energy": 2, "mood": 3}
    row = _summaries(session)[seeded]
    assert row.stress == pytest.approx(4.0)
    assert row.energy == pytest.approx(2.0)
    stored = session.scalars(select(Checkin).order_by(Checkin.id.desc())).first()
    assert stored is not None
    assert (stored.stress, stored.energy, stored.mood, stored.note) == (4, 2, 3, "synthetic")


def test_checkin_without_mood_is_null(api: TestClient) -> None:
    assert api.post("/api/checkins", json={"stress": 1, "energy": 5}).status_code == 201
    assert api.get("/api/overview").json()["checkin"] == {"stress": 1, "energy": 5, "mood": None}


@pytest.mark.parametrize("value", [1, 5])
def test_checkin_boundaries_ok(api: TestClient, value: int) -> None:
    resp = api.post("/api/checkins", json={"stress": value, "energy": value, "mood": value})
    assert resp.status_code == 201


@pytest.mark.parametrize(
    "body",
    [
        {"stress": 0, "energy": 3},
        {"stress": 6, "energy": 3},
        {"stress": 3, "energy": 0},
        {"stress": 3, "energy": 6},
        {"stress": 3, "energy": 3, "mood": 0},
        {"stress": 3, "energy": 3, "mood": 6},
        {"stress": 3},
        {"energy": 3},
        {"stress": "hoch", "energy": 3},
        {"stress": 3, "energy": 3, "note": "x" * 501},
    ],
)
def test_checkin_invalid_422(api: TestClient, body: dict[str, Any], session: Session) -> None:
    before = len(session.scalars(select(Checkin)).all())
    assert api.post("/api/checkins", json=body).status_code == 422
    session.expire_all()
    assert len(session.scalars(select(Checkin)).all()) == before


def test_checkin_note_of_exactly_500_chars_ok(api: TestClient) -> None:
    resp = api.post("/api/checkins", json={"stress": 3, "energy": 3, "note": "x" * 500})
    assert resp.status_code == 201


def test_checkins_list(api: TestClient) -> None:
    api.post("/api/checkins", json={"stress": 4, "energy": 2, "mood": 3})
    resp = api.get("/api/checkins", params={"days": 7})
    assert resp.status_code == 200
    items = resp.json()
    assert isinstance(items, list)
    assert any(i["stress"] == 4 and i["energy"] == 2 and i["mood"] == 3 for i in items)
    assert api.get("/api/checkins", params={"days": 90}).status_code == 200


def test_checkins_list_days_limit_and_window(api: TestClient) -> None:
    assert api.get("/api/checkins", params={"days": 91}).status_code == 422
    assert api.get("/api/checkins", params={"days": 0}).status_code == 422
    # Seed has check-ins on ~70 % of the 59 prior days: 1 day window is a subset of 90 days.
    one = api.get("/api/checkins", params={"days": 1}).json()
    ninety = api.get("/api/checkins", params={"days": 90}).json()
    assert len(one) <= len(ninety)
    assert len(ninety) > 10


def test_checkins_empty_database(empty_api: TestClient) -> None:
    assert empty_api.get("/api/checkins").json() == []


def test_checkin_on_empty_database_marks_data_state(empty_api: TestClient) -> None:
    assert empty_api.post("/api/checkins", json={"stress": 2, "energy": 4}).status_code == 201
    body = empty_api.get("/api/overview").json()
    assert body["checkin"] == {"stress": 2, "energy": 4, "mood": None}
