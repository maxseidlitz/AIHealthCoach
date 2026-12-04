"""Health Auto Export (HAE) JSON import: parse, map, upsert (brief §7.1, plan M2 P1).

Format reference: docs/research/hae-format.md. Primary sources:
- Top level / time format: https://help.healthyapps.dev/en/health-auto-export/export-format
- Metrics (incl. ``heart_rate`` Min/Avg/Max and ``sleep_analysis``):
  https://help.healthyapps.dev/en/health-auto-export/export-format/health-metrics
- Workouts (Version 2 with ``id`` and ``duration`` in seconds):
  https://help.healthyapps.dev/en/health-auto-export/export-format/workouts
- Metric names: https://github.com/HealthyApps/health-auto-export-server/blob/main/server/src/models/MetricName.ts

Rows are upserted on ``(source, source_id)`` with value update, because HAE resends the
previous and the current day several times a day with growing values
(https://github.com/Lybron/health-auto-export/wiki/Configuration-&-Deep-Linking).

Never log health values: log messages carry metric names, units and counts only.
"""

from __future__ import annotations

import hashlib
import logging
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.analytics.summary import recompute_days
from app.analytics.timeutil import local_day
from app.config import get_settings
from app.db.base import Base
from app.db.models import RawPayload, Sample, SleepSession, Workout
from app.ingest.dedupe import drop_superseded_rows

logger = logging.getLogger(__name__)

SOURCE = "hae"
RAW_RETENTION_DAYS = 30
# Payloads that never reached ``processed`` are kept longer (replay/debugging), then purged too.
RAW_UNPROCESSED_RETENTION_DAYS = 90
RAW_PENDING = "pending"
RAW_PROCESSED = "processed"
RAW_FAILED = "failed"

# "yyyy-MM-dd HH:mm:ss Z", e.g. "2024-02-06 14:30:00 -0800"
# (https://help.healthyapps.dev/en/health-auto-export/export-format).
TIME_FORMAT = "%Y-%m-%d %H:%M:%S %z"
# Aggregated sleep ``date`` may also be a plain date (older wiki format,
# https://github.com/Lybron/health-auto-export/wiki/API-Export---JSON-Format/6a5dae2b56a69684b740469be7b86335370d6631).
DATE_FORMAT = "%Y-%m-%d"

# HAE metric name → internal ``samples.metric``. ``vo2max`` and ``vo2_max`` both occur
# (health-auto-export-server MetricName.ts vs. health-auto-export-mcp-server docs).
METRIC_MAP: dict[str, str] = {
    "heart_rate_variability": "hrv",
    "resting_heart_rate": "resting_hr",
    "heart_rate": "heart_rate",
    "step_count": "steps",
    "active_energy": "active_energy",
    "vo2max": "vo2max",
    "vo2_max": "vo2max",
    "respiratory_rate": "respiratory_rate",
}
SLEEP_METRIC = "sleep_analysis"

KJ_PER_KCAL = 4.184  # thermochemical calorie, NIST SP 811 Appendix B.8
KM_PER_MILE = 1.609344  # international mile, NIST SP 811 Appendix B.8

_PER_MIN = {"count/min": ("count/min", 1.0)}
# Accepted units per internal metric: normalized HAE unit → (stored unit, factor).
# ``bpm`` is listed by https://github.com/meltforce/FreeReps/blob/main/server/specs/hae-rest-api.md;
# VO2max unit per HealthKit: mL/(kg*min),
# https://developer.apple.com/documentation/healthkit/hkquantitytypeidentifier/vo2max
UNIT_RULES: dict[str, dict[str, tuple[str, float]]] = {
    "hrv": {"ms": ("ms", 1.0)},
    "resting_hr": {**_PER_MIN, "bpm": ("count/min", 1.0)},
    "heart_rate": {**_PER_MIN, "bpm": ("count/min", 1.0)},
    "steps": {"count": ("count", 1.0)},
    "active_energy": {"kcal": ("kcal", 1.0), "kj": ("kcal", 1.0 / KJ_PER_KCAL)},
    "vo2max": {
        "ml/(kg*min)": ("ml/(kg·min)", 1.0),
        "ml/kg*min": ("ml/(kg·min)", 1.0),
        "ml/(min*kg)": ("ml/(kg·min)", 1.0),
        "ml/min*kg": ("ml/(kg·min)", 1.0),
    },
    "respiratory_rate": dict(_PER_MIN),
}
SLEEP_UNIT = "hr"
ENERGY_UNITS: dict[str, float] = {"kcal": 1.0, "kj": 1.0 / KJ_PER_KCAL}
DISTANCE_UNITS: dict[str, float] = {"km": 1.0, "mi": KM_PER_MILE, "m": 0.001}

# Unaggregated sleep segments further apart than this belong to different sessions.
SLEEP_SESSION_GAP = timedelta(minutes=60)
# Segment ``value`` → SleepSession column (https://help.healthyapps.dev/en/health-auto-export/export-format/health-metrics).
# "In Bed" is ignored: sessions span sleep, matching sleepStart/sleepEnd of the aggregated form.
_SEGMENT_FIELD: dict[str, str] = {
    "Core": "core_min",
    "Deep": "deep_min",
    "REM": "rem_min",
    "Awake": "awake_min",
    "Asleep": "asleep_only",
    "Unspecified": "asleep_only",
}
UPSERT_CHUNK = 500
# Plausible timestamp range: [2000-01-01, now + 2 days].
_MIN_TIME = datetime(2000, 1, 1, tzinfo=UTC)
_MAX_FUTURE = timedelta(days=2)


@dataclass
class ParsedPayload:
    """Rows ready for upsert (column dicts) plus bookkeeping counts (no values)."""

    samples: list[dict[str, Any]] = field(default_factory=list)
    sleep_sessions: list[dict[str, Any]] = field(default_factory=list)
    workouts: list[dict[str, Any]] = field(default_factory=list)
    skipped: int = 0
    unknown_metrics: set[str] = field(default_factory=set)
    rejected_units: set[tuple[str, str]] = field(default_factory=set)


# --- primitives -------------------------------------------------------------------------


def norm_unit(unit: Any) -> str:
    if not isinstance(unit, str):
        return ""
    return unit.strip().lower().replace(" ", "").replace("·", "*")


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def convert(value: float, factor: float) -> float:
    """Unit conversion; converted values are rounded to 3 decimals (kJ → kcal noise)."""
    return value if factor == 1.0 else round(value * factor, 3)


def is_plausible_time(ts: datetime) -> bool:
    """Plausibility window shared with the iOS import: [2000-01-01, now + 2 days]."""
    return _MIN_TIME <= ts <= datetime.now(UTC) + _MAX_FUTURE


def parse_time(value: Any) -> datetime | None:
    """HAE timestamp → aware datetime (offset kept); ``None`` if malformed."""
    if not isinstance(value, str):
        return None
    try:
        ts = datetime.strptime(value.strip(), TIME_FORMAT)
        # Implausible timestamps (1970 epoch zero, year 9999) would break UTC conversion
        # and recompute ranges; drop them (counted as skipped by the callers).
        if not is_plausible_time(ts):
            return None
    except (ValueError, OverflowError):
        return None
    return ts


def _parse_sleep_date(value: Any, tz: ZoneInfo) -> datetime | None:
    """Full timestamp, or a plain date interpreted as local midnight in ``tz``."""
    ts = parse_time(value)
    if ts is not None or not isinstance(value, str):
        return ts
    try:
        day = datetime.strptime(value.strip(), DATE_FORMAT).date()
    except ValueError:
        return None
    return datetime.combine(day, time.min, tzinfo=tz)


def _utc_iso(ts: datetime) -> str:
    return ts.astimezone(UTC).isoformat()


def _key(*parts: str) -> str:
    return hashlib.sha256("|".join(("hae", *parts)).encode("utf-8")).hexdigest()


def _source_name(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _quantity(obj: Any) -> tuple[float, str] | None:
    """``{"qty": <number>, "units": <str>}`` → (qty, normalized unit)."""
    if not isinstance(obj, Mapping):
        return None
    qty = _number(obj.get("qty"))
    if qty is None:
        return None
    return qty, norm_unit(obj.get("units"))


# --- metrics ----------------------------------------------------------------------------


def _parse_metric(metric: Mapping[str, Any], out: ParsedPayload, tz: ZoneInfo) -> None:
    name = metric.get("name")
    points = metric.get("data")
    if not isinstance(name, str):
        out.skipped += 1
        return
    if not isinstance(points, list):
        return  # "data": null → metric without values
    if name == SLEEP_METRIC:
        _parse_sleep(metric, points, out, tz)
        return
    internal = METRIC_MAP.get(name)
    if internal is None:
        out.unknown_metrics.add(name)
        return
    rule = UNIT_RULES[internal].get(norm_unit(metric.get("units")))
    if rule is None:
        out.rejected_units.add((name, str(metric.get("units"))))
        out.skipped += len(points)
        return
    unit, factor = rule
    for point in points:
        if not isinstance(point, Mapping):
            out.skipped += 1
            continue
        ts = parse_time(point.get("date"))
        # heart_rate carries Min/Avg/Max instead of qty; the stored value is Avg.
        raw = point.get("Avg") if internal == "heart_rate" and "Avg" in point else point.get("qty")
        value = _number(raw)
        if ts is None or value is None:
            out.skipped += 1
            continue
        out.samples.append(
            {
                "metric": internal,
                "start": ts,
                "end": ts,
                "value": convert(value, factor),
                "unit": unit,
                "source": SOURCE,
                "source_id": _key(name, _utc_iso(ts), _source_name(point.get("source"))),
            }
        )


def _parse_sleep(
    metric: Mapping[str, Any], points: Sequence[Any], out: ParsedPayload, tz: ZoneInfo
) -> None:
    if norm_unit(metric.get("units")) != SLEEP_UNIT:
        out.rejected_units.add((SLEEP_METRIC, str(metric.get("units"))))
        out.skipped += len(points)
        return
    segments: list[Mapping[str, Any]] = []
    for point in points:
        if not isinstance(point, Mapping):
            out.skipped += 1
        elif "totalSleep" in point:
            row = _aggregated_sleep(point, tz)
            if row is None:
                out.skipped += 1
            else:
                out.sleep_sessions.append(row)
        elif "value" in point or "startDate" in point:
            segments.append(point)
        else:
            out.skipped += 1
    if segments:
        out.sleep_sessions.extend(_segment_sessions(segments, out))


def _hours_to_min(value: Any) -> float | None:
    hours = _number(value)
    return None if hours is None else hours * 60.0


def _aggregated_sleep(point: Mapping[str, Any], tz: ZoneInfo) -> dict[str, Any] | None:
    day = _parse_sleep_date(point.get("date"), tz)
    start = parse_time(point.get("sleepStart"))
    end = parse_time(point.get("sleepEnd"))
    if day is None or start is None or end is None or end < start:
        return None
    core = _hours_to_min(point.get("core"))
    deep = _hours_to_min(point.get("deep"))
    rem = _hours_to_min(point.get("rem"))
    asleep = _hours_to_min(point.get("totalSleep"))
    if asleep is None:
        # ``asleep`` is sleep without a stage, not total sleep (help center, health-metrics).
        parts = [core, deep, rem, _hours_to_min(point.get("asleep"))]
        if all(p is None for p in parts):
            return None
        asleep = sum(p for p in parts if p is not None)
    return {
        "start": start,
        "end": end,
        "asleep_min": asleep,
        "deep_min": deep,
        "rem_min": rem,
        "core_min": core,
        "awake_min": _hours_to_min(point.get("awake")),
        "source": SOURCE,
        "source_id": _key(SLEEP_METRIC, _utc_iso(day), _source_name(point.get("source"))),
    }


def _segment_sessions(
    segments: Iterable[Mapping[str, Any]], out: ParsedPayload
) -> list[dict[str, Any]]:
    """Merge unaggregated segments per device source; a gap > 60 min starts a new session."""
    by_source: dict[str, list[tuple[datetime, datetime, str]]] = {}
    for seg in segments:
        start = parse_time(seg.get("startDate", seg.get("start", seg.get("date"))))
        end = parse_time(seg.get("endDate", seg.get("end")))
        value = seg.get("value")
        if value == "In Bed":
            continue
        kind = _SEGMENT_FIELD.get(value) if isinstance(value, str) else None
        if start is None or end is None or end < start or kind is None:
            out.skipped += 1
            continue
        by_source.setdefault(_source_name(seg.get("source")), []).append((start, end, kind))

    sessions: list[dict[str, Any]] = []
    for source, items in by_source.items():
        items.sort(key=lambda item: item[0])
        group: list[tuple[datetime, datetime, str]] = []
        for item in items:
            if group and item[0] - max(e for _, e, _ in group) > SLEEP_SESSION_GAP:
                sessions.append(_session_from_segments(group, source))
                group = []
            group.append(item)
        if group:
            sessions.append(_session_from_segments(group, source))
    return sessions


def _session_from_segments(
    group: Sequence[tuple[datetime, datetime, str]], source: str
) -> dict[str, Any]:
    minutes: dict[str, float] = {}
    for start, end, kind in group:
        minutes[kind] = minutes.get(kind, 0.0) + (end - start).total_seconds() / 60.0
    start = min(s for s, _, _ in group)
    end = max(e for _, e, _ in group)
    asleep = sum(minutes.get(k, 0.0) for k in ("core_min", "deep_min", "rem_min", "asleep_only"))
    return {
        "start": start,
        "end": end,
        "asleep_min": asleep,
        "deep_min": minutes.get("deep_min"),
        "rem_min": minutes.get("rem_min"),
        "core_min": minutes.get("core_min"),
        "awake_min": minutes.get("awake_min"),
        "source": SOURCE,
        "source_id": _key(SLEEP_METRIC, "segments", _utc_iso(start), source),
    }


# --- workouts ---------------------------------------------------------------------------


def _parse_workout(workout: Mapping[str, Any], out: ParsedPayload) -> None:
    name = workout.get("name")
    start = parse_time(workout.get("start"))
    end = parse_time(workout.get("end"))
    if not isinstance(name, str) or not name or start is None or end is None or end < start:
        out.skipped += 1
        return
    duration_s = _number(workout.get("duration"))
    duration_min = duration_s / 60.0 if duration_s is not None else _minutes(start, end)

    wid = workout.get("id")
    if isinstance(wid, str) and wid.strip():
        source_id = wid.strip()
    else:
        # Version 1 (legacy) workouts have no id; fall back to name|start|end.
        source_id = _key(name, _utc_iso(start), _utc_iso(end))

    energy: float | None = None
    # v2: activeEnergyBurned, v1: activeEnergy (object); help center, workouts.
    for key in ("activeEnergyBurned", "activeEnergy"):
        qty = _quantity(workout.get(key))
        if qty is not None and qty[1] in ENERGY_UNITS:
            energy = convert(qty[0], ENERGY_UNITS[qty[1]])
            break
        if qty is not None:
            out.rejected_units.add((f"workout.{key}", qty[1]))

    avg_hr: float | None = None
    heart_rate = workout.get("heartRate")
    hr_avg = heart_rate.get("avg") if isinstance(heart_rate, Mapping) else None
    for candidate in (workout.get("avgHeartRate"), hr_avg):
        qty = _quantity(candidate)
        if qty is not None:
            avg_hr = qty[0]
            break

    distance: float | None = None
    dist = _quantity(workout.get("distance"))
    if dist is not None:
        if dist[1] in DISTANCE_UNITS:
            distance = convert(dist[0], DISTANCE_UNITS[dist[1]])
        else:
            out.rejected_units.add(("workout.distance", dist[1]))

    out.workouts.append(
        {
            "type": name[:64],
            "start": start,
            "end": end,
            "duration_min": duration_min,
            "energy_kcal": energy,
            "avg_hr": avg_hr,
            "distance_km": distance,
            "source": SOURCE,
            "source_id": source_id[:128],
        }
    )


def _minutes(start: datetime, end: datetime) -> float:
    return (end - start).total_seconds() / 60.0


# --- payload ----------------------------------------------------------------------------


def parse_payload(body: Any, tz: ZoneInfo | None = None) -> ParsedPayload:
    """Map an HAE payload (``{"data": {"metrics": [...], "workouts": [...]}}``) to rows.

    Malformed points are skipped and counted; other top-level arrays are ignored.
    """
    zone = tz or ZoneInfo(get_settings().timezone)
    out = ParsedPayload()
    data = body.get("data") if isinstance(body, Mapping) else None
    if not isinstance(data, Mapping):
        return out
    metrics = data.get("metrics")
    if isinstance(metrics, list):
        for metric in metrics:
            if isinstance(metric, Mapping):
                _parse_metric(metric, out, zone)
            else:
                out.skipped += 1
    workouts = data.get("workouts")
    if isinstance(workouts, list):
        for workout in workouts:
            if isinstance(workout, Mapping):
                _parse_workout(workout, out)
            else:
                out.skipped += 1
    return out


def dedupe_rows(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Last row per source_id wins (same key twice in one payload)."""
    unique: dict[str, dict[str, Any]] = {}
    for row in rows:
        unique[row["source_id"]] = row
    return list(unique.values())


def _update_value(model: type[Base], excluded: Any, col: str) -> Any:
    """New value; for nullable columns keep the stored one if the new payload lacks it.

    A later export without e.g. heart-rate data must not erase a workout's ``avg_hr``.
    """
    column = model.__table__.c[col]
    if column.nullable:
        return func.coalesce(excluded[col], column)
    return excluded[col]


def upsert_rows(session: Session, model: type[Base], rows: Sequence[dict[str, Any]]) -> None:
    """INSERT … ON CONFLICT (source, source_id) DO UPDATE (https://www.sqlite.org/lang_upsert.html)."""
    if not rows:
        return
    update_cols = [c for c in rows[0] if c not in ("source", "source_id")]
    for i in range(0, len(rows), UPSERT_CHUNK):
        stmt = sqlite_insert(model).values(list(rows[i : i + UPSERT_CHUNK]))
        stmt = stmt.on_conflict_do_update(
            index_elements=["source", "source_id"],
            set_={col: _update_value(model, stmt.excluded, col) for col in update_cols},
        )
        session.execute(stmt)


def stored_days(
    session: Session,
    model: type[Base],
    rows: Sequence[dict[str, Any]],
    attr: str,
    tz: ZoneInfo,
    source: str = SOURCE,
) -> set[date]:
    """Local days of the already stored ``source`` rows for the ``source_id``s in ``rows``."""
    ids = [r["source_id"] for r in rows]
    column = getattr(model, attr)
    days: set[date] = set()
    for i in range(0, len(ids), UPSERT_CHUNK):
        stmt = select(
            column
        ).where(
            model.source == source,  # type: ignore[attr-defined]
            model.source_id.in_(ids[i : i + UPSERT_CHUNK]),  # type: ignore[attr-defined]
        )
        days |= {local_day(aware(v), tz) for v in session.scalars(stmt)}
    return days


def aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def import_hae_payload(session: Session, body: Any) -> set[date]:
    """Upsert all rows of ``body``; return the touched local days (``TIMEZONE``).

    Flushes via the executed statements, does not commit and does not recompute.
    """
    tz = ZoneInfo(get_settings().timezone)
    parsed = parse_payload(body, tz)
    if parsed.unknown_metrics:
        logger.info("hae: ignored unknown metrics: %s", ", ".join(sorted(parsed.unknown_metrics)))
    for name, unit in sorted(parsed.rejected_units):
        logger.warning("hae: unexpected unit for %s: %s (rows dropped)", name, unit)

    samples = dedupe_rows(parsed.samples)
    sleeps = dedupe_rows(parsed.sleep_sessions)
    workouts = dedupe_rows(parsed.workouts)
    # iOS rows win (ADR 0006): HAE rows overlapping a stored iOS row are not written.
    samples, sleeps, workouts, superseded = drop_superseded_rows(session, samples, sleeps, workouts)
    # Rows whose start/end moves to another local day on re-import: recompute the old day too.
    days = stored_days(session, Sample, samples, "start", tz)
    days |= stored_days(session, SleepSession, sleeps, "end", tz)
    days |= stored_days(session, Workout, workouts, "start", tz)
    upsert_rows(session, Sample, samples)
    upsert_rows(session, SleepSession, sleeps)
    upsert_rows(session, Workout, workouts)
    logger.info(
        "hae: upserted samples=%d sleep_sessions=%d workouts=%d skipped=%d superseded_by_ios=%d",
        len(samples),
        len(sleeps),
        len(workouts),
        parsed.skipped,
        superseded,
    )

    # Same day attribution as app.analytics.summary: samples/workouts by start, sleep by end.
    days |= {local_day(r["start"], tz) for r in samples}
    days |= {local_day(r["end"], tz) for r in sleeps}
    days |= {local_day(r["start"], tz) for r in workouts}
    return days


def process_hae_payload(session: Session, body: Any, now: datetime) -> set[date]:
    """Import ``body`` and recompute ``daily_summary`` for the touched days. No commit."""
    days = import_hae_payload(session, body)
    if days:
        recompute_days(session, days, now)
    return days


# --- raw payloads -----------------------------------------------------------------------


def store_raw_payload(session: Session, body: Any, now: datetime, source: str = SOURCE) -> int:
    """Persist ``body`` in ``raw_payloads`` and commit; return its id."""
    raw = RawPayload(source=source, received_at=now, body=body)
    session.add(raw)
    session.commit()
    return raw.id


def mark_raw_payload(session: Session, raw: RawPayload, status: str, now: datetime) -> None:
    """Set the processing marker of ``raw`` (``RAW_PROCESSED`` / ``RAW_FAILED``). No commit."""
    raw.status = status
    raw.processed_at = now


def purge_raw_payloads(
    session: Session,
    now: datetime,
    days: int = RAW_RETENTION_DAYS,
    unprocessed_days: int = RAW_UNPROCESSED_RETENTION_DAYS,
) -> int:
    """Delete raw payloads received before the cutoff of their status. No commit.

    ``processed`` payloads go after ``days``; ``pending``/``failed`` ones are kept for
    ``unprocessed_days`` (ADR 0007) so that they can still be inspected or replayed.
    """
    processed_cutoff = now - timedelta(days=days)
    unprocessed_cutoff = now - timedelta(days=unprocessed_days)
    result = session.execute(
        delete(RawPayload)
        .where(
            or_(
                and_(RawPayload.status == RAW_PROCESSED, RawPayload.received_at < processed_cutoff),
                and_(
                    RawPayload.status != RAW_PROCESSED, RawPayload.received_at < unprocessed_cutoff
                ),
            )
        )
        .execution_options(synchronize_session=False)
    )
    return int(getattr(result, "rowcount", 0) or 0)
