"""Shared helpers for the M7 iOS ingest tests (docs/loop/m7-plan.md, "Server-Vertrag").

All data is synthetic. Times are relative to "today" because the plausibility window
(2000 ... now + 2 days) and the recompute range (730 days) depend on the real clock;
the helpers only use UTC hours 03:00 ... 20:00 for events whose local day (Europe/Berlin)
must equal the UTC date, so the expected day does not depend on DST.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import Base
from app.db.models import DailySummary
from tests.ingest.helpers import TEST_TOKEN

IOS_URL = "/ingest/ios"
HAE_URL = "/ingest/hae"
AUTH = {"Authorization": f"Bearer {TEST_TOKEN}"}

SERVER_FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "ios" / "payload_v1.json"

# Local day of all "same day" events below (10 days ago, a winter or summer day alike).
BASE = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=10)
DAY = BASE.date()


def at(hour: int, minute: int = 0, second: int = 0, days: int = 0) -> datetime:
    return BASE + timedelta(days=days, hours=hour, minutes=minute, seconds=second)


def iso(ts: datetime) -> str:
    return ts.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def hae_time(ts: datetime) -> str:
    return ts.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S +0000")


def aware(ts: datetime) -> datetime:
    return ts if ts.tzinfo is not None else ts.replace(tzinfo=UTC)


# --- iOS payload builders --------------------------------------------------------------


def sample(
    type_: str,
    uuid: str,
    start: datetime,
    value: float,
    unit: str,
    end: datetime | None = None,
) -> dict[str, Any]:
    return {
        "type": type_,
        "uuid": uuid,
        "start": iso(start),
        "end": iso(end if end is not None else start),
        "value": value,
        "unit": unit,
    }


def steps(uuid: str, start: datetime, end: datetime, value: float) -> dict[str, Any]:
    return sample("steps", uuid, start, value, "count", end)


def sleep_session(
    uuid: str,
    start: datetime,
    end: datetime,
    asleep: float = 412,
    deep: float = 62,
    rem: float = 95,
    core: float = 255,
    awake: float = 18,
) -> dict[str, Any]:
    return {
        "uuid": uuid,
        "start": iso(start),
        "end": iso(end),
        "asleep_min": asleep,
        "deep_min": deep,
        "rem_min": rem,
        "core_min": core,
        "awake_min": awake,
    }


def workout(
    uuid: str,
    type_: str,
    start: datetime,
    end: datetime,
    duration_min: float = 42.5,
    energy: float = 410,
    avg_hr: float = 151,
    distance_km: float = 7.2,
) -> dict[str, Any]:
    return {
        "uuid": uuid,
        "type": type_,
        "start": iso(start),
        "end": iso(end),
        "duration_min": duration_min,
        "energy_kcal": energy,
        "avg_hr": avg_hr,
        "distance_km": distance_km,
    }


def ios_payload(
    samples: Any = None,
    sleeps: list[dict[str, Any]] | None = None,
    workouts: list[dict[str, Any]] | None = None,
    deleted: list[str] | None = None,
    **extra: Any,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "schema_version": 1,
        "samples": samples or [],
        "sleep": sleeps or [],
        "workouts": workouts or [],
        "deleted": deleted or [],
    }
    body.update(extra)
    return body


def post_ios(client: TestClient, body: Any, headers: dict[str, str] | None = None) -> Any:
    return client.post(IOS_URL, json=body, headers=AUTH if headers is None else headers)


# --- HAE payload builders ---------------------------------------------------------------


def hae_steps_payload(*points: tuple[datetime, float]) -> dict[str, Any]:
    return {
        "data": {
            "metrics": [
                {
                    "name": "step_count",
                    "units": "count",
                    "data": [
                        {"date": hae_time(t), "qty": q, "source": "iPhone"} for t, q in points
                    ],
                }
            ]
        }
    }


def hae_metric_payload(name: str, units: str, *points: tuple[datetime, float]) -> dict[str, Any]:
    return {
        "data": {
            "metrics": [
                {
                    "name": name,
                    "units": units,
                    "data": [
                        {"date": hae_time(t), "qty": q, "source": "Apple Watch"} for t, q in points
                    ],
                }
            ]
        }
    }


def hae_heart_rate_payload(t: datetime, avg: float) -> dict[str, Any]:
    point = {"date": hae_time(t), "Min": avg - 5, "Avg": avg, "Max": avg + 5, "source": "Watch"}
    return {"data": {"metrics": [{"name": "heart_rate", "units": "count/min", "data": [point]}]}}


def hae_sleep_payload(start: datetime, end: datetime) -> dict[str, Any]:
    total_h = (end - start).total_seconds() / 3600
    point = {
        "date": hae_time(end),
        "totalSleep": total_h,
        "sleepStart": hae_time(start),
        "sleepEnd": hae_time(end),
        "source": "Apple Watch",
    }
    return {"data": {"metrics": [{"name": "sleep_analysis", "units": "hr", "data": [point]}]}}


def hae_workout_payload(
    wid: str, name: str, start: datetime, end: datetime, duration_min: float = 42.5
) -> dict[str, Any]:
    return {
        "data": {
            "workouts": [
                {
                    "id": wid,
                    "name": name,
                    "start": hae_time(start),
                    "end": hae_time(end),
                    "duration": duration_min * 60,
                }
            ]
        }
    }


def post_hae(client: TestClient, body: Any) -> Any:
    return client.post(HAE_URL, json=body, headers=AUTH)


# --- DB readers --------------------------------------------------------------------------


def rows(session: Session, model: type[Base], source: str | None = None) -> list[Any]:
    session.expire_all()
    stmt = select(model)
    if source is not None:
        stmt = stmt.where(model.source == source)  # type: ignore[attr-defined]
    return list(session.scalars(stmt.order_by(model.id)))  # type: ignore[attr-defined]


def summary(session: Session, day: date) -> DailySummary | None:
    session.expire_all()
    return session.get(DailySummary, day)


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))
