"""iOS sync app import: schema v1, mapping, upsert, deletions (brief §7.2, plan M7 P1, ADR 0006).

The app (``ios/BaselineSync``) reads HealthKit and posts JSON batches. HealthKit types and units
(https://developer.apple.com/documentation/healthkit):
- HRV: ``heartRateVariabilitySDNN``, ms
  (https://developer.apple.com/documentation/healthkit/hkquantitytypeidentifier/heartratevariabilitysdnn)
- resting / heart rate: ``restingHeartRate`` / ``heartRate``, count/min
  (https://developer.apple.com/documentation/healthkit/hkquantitytypeidentifier/restingheartrate)
- steps: ``stepCount``, count; active energy: ``activeEnergyBurned``, kcal
  (https://developer.apple.com/documentation/healthkit/hkquantitytypeidentifier/stepcount)
- VO2max: ``vo2Max``, mL/(kg*min)
  (https://developer.apple.com/documentation/healthkit/hkquantitytypeidentifier/vo2max)
- respiratory rate: ``respiratoryRate``, count/min
  (https://developer.apple.com/documentation/healthkit/hkquantitytypeidentifier/respiratoryrate)
- sleep: ``sleepAnalysis`` categories, aggregated into sessions by the app
  (https://developer.apple.com/documentation/healthkit/hkcategoryvaluesleepanalysis)
- workouts: ``HKWorkout``; deletions: ``HKAnchoredObjectQuery`` ``deletedObjects``
  (https://developer.apple.com/documentation/healthkit/hkanchoredobjectquery)

``source_id`` is the HealthKit UUID (``HKObject.uuid``). Unit/plausibility rules are shared with
``ingest/hae.py``. Never log health values or UUIDs: counts only.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo

from pydantic import (
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    Field,
    ValidationError,
)
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.analytics.summary import recompute_days
from app.analytics.timeutil import local_day
from app.config import get_settings
from app.db.models import Sample, SleepSession, Workout
from app.ingest.dedupe import IOS_SOURCE, delete_superseded_hae_rows
from app.ingest.hae import (
    UNIT_RULES,
    UPSERT_CHUNK,
    aware,
    convert,
    dedupe_rows,
    is_plausible_time,
    norm_unit,
    stored_days,
    upsert_rows,
)

logger = logging.getLogger(__name__)

SOURCE = IOS_SOURCE
SCHEMA_VERSION = 1
MAX_ITEMS = 5000  # samples / workouts / deleted per request
MAX_SLEEP_ITEMS = 500  # sleep sessions per request (overlap check is pairwise)
# Interval length caps: longer rows are dropped, so a bogus huge interval cannot supersede
# (delete) HAE rows (ADR 0006). Sleep sessions: HealthKit nights, well below 24 h.
MAX_SAMPLE_SPAN = timedelta(hours=24)
MAX_SLEEP_SPAN = timedelta(hours=24)
MAX_WORKOUT_SPAN = timedelta(hours=48)


def _require_str(value: Any) -> Any:
    """Timestamps must be ISO-8601 strings (pydantic would also accept unix numbers)."""
    if not isinstance(value, str):
        raise ValueError("timestamp must be a string")
    return value


Timestamp = Annotated[AwareDatetime, BeforeValidator(_require_str)]
Number = Annotated[float, Field(strict=True, allow_inf_nan=False)]
NonNegative = Annotated[float, Field(strict=True, allow_inf_nan=False, ge=0)]
Uuid = Annotated[str, Field(min_length=1, max_length=64)]

MetricType = Literal[
    "hrv", "resting_hr", "heart_rate", "steps", "active_energy", "vo2max", "respiratory_rate"
]


class _Interval(BaseModel):
    """Start/end; order and plausibility window are checked per row in ``parse_ios``."""

    start: Timestamp
    end: Timestamp


class IosSample(_Interval):
    type: MetricType
    uuid: Uuid
    value: Number
    unit: Annotated[str, Field(max_length=32)]


class IosSleep(_Interval):
    uuid: Uuid
    asleep_min: NonNegative
    deep_min: NonNegative | None = None
    rem_min: NonNegative | None = None
    core_min: NonNegative | None = None
    awake_min: NonNegative | None = None


class IosWorkout(_Interval):
    uuid: Uuid
    type: Annotated[str, Field(min_length=1, max_length=64)]
    duration_min: NonNegative
    energy_kcal: NonNegative | None = None
    avg_hr: NonNegative | None = None
    distance_km: NonNegative | None = None


class IosPayload(BaseModel):
    schema_version: Literal[1]
    device: Annotated[str, Field(max_length=64)] | None = None
    samples: Annotated[list[IosSample], Field(max_length=MAX_ITEMS)] = []
    sleep: Annotated[list[IosSleep], Field(max_length=MAX_SLEEP_ITEMS)] = []
    workouts: Annotated[list[IosWorkout], Field(max_length=MAX_ITEMS)] = []
    deleted: Annotated[list[Uuid], Field(max_length=MAX_ITEMS)] = []


class UnsupportedSchemaVersion(ValueError):
    """``schema_version`` missing or not 1."""


def validate_payload(body: Any) -> IosPayload:
    """Validate ``body``; raises ``UnsupportedSchemaVersion`` or pydantic ``ValidationError``."""
    version = body.get("schema_version") if isinstance(body, Mapping) else None
    if isinstance(version, bool) or version != SCHEMA_VERSION:
        raise UnsupportedSchemaVersion("unsupported schema_version")
    return IosPayload.model_validate(body)


class ParsedIos:
    """Rows ready for upsert (column dicts) plus counts (no values)."""

    def __init__(self) -> None:
        self.samples: list[dict[str, Any]] = []
        self.sleep_sessions: list[dict[str, Any]] = []
        self.workouts: list[dict[str, Any]] = []
        self.skipped = 0
        self.rejected_units: set[str] = set()  # metric types only (validated literals)


def _valid_interval(start: datetime, end: datetime, max_span: timedelta) -> bool:
    """``0 <= end - start <= max_span`` and both inside the HAE plausibility window."""
    return start <= end <= start + max_span and is_plausible_time(start) and is_plausible_time(end)


def parse_ios(payload: IosPayload, excluded: frozenset[str] = frozenset()) -> ParsedIos:
    """Map a validated payload to rows; rows with bad unit or implausible times are dropped."""
    out = ParsedIos()
    for sample in payload.samples:
        if sample.uuid in excluded:
            continue
        if not _valid_interval(sample.start, sample.end, MAX_SAMPLE_SPAN):
            out.skipped += 1
            continue
        rule = UNIT_RULES[sample.type].get(norm_unit(sample.unit))
        if rule is None:
            out.rejected_units.add(sample.type)
            out.skipped += 1
            continue
        unit, factor = rule
        out.samples.append(
            {
                "metric": sample.type,
                "start": sample.start.astimezone(UTC),
                "end": sample.end.astimezone(UTC),
                "value": convert(sample.value, factor),
                "unit": unit,
                "source": SOURCE,
                "source_id": sample.uuid,
            }
        )
    for sleep in payload.sleep:
        if sleep.uuid in excluded:
            continue
        if not _valid_interval(sleep.start, sleep.end, MAX_SLEEP_SPAN):
            out.skipped += 1
            continue
        out.sleep_sessions.append(
            {
                "start": sleep.start.astimezone(UTC),
                "end": sleep.end.astimezone(UTC),
                "asleep_min": sleep.asleep_min,
                "deep_min": sleep.deep_min,
                "rem_min": sleep.rem_min,
                "core_min": sleep.core_min,
                "awake_min": sleep.awake_min,
                "source": SOURCE,
                "source_id": sleep.uuid,
            }
        )
    for workout in payload.workouts:
        if workout.uuid in excluded:
            continue
        if not _valid_interval(workout.start, workout.end, MAX_WORKOUT_SPAN):
            out.skipped += 1
            continue
        out.workouts.append(
            {
                "type": workout.type,
                "start": workout.start.astimezone(UTC),
                "end": workout.end.astimezone(UTC),
                "duration_min": workout.duration_min,
                "energy_kcal": workout.energy_kcal,
                "avg_hr": workout.avg_hr,
                "distance_km": workout.distance_km,
                "source": SOURCE,
                "source_id": workout.uuid,
            }
        )
    return out


def _delete_ios_rows(session: Session, ids: Sequence[str], tz: ZoneInfo) -> tuple[int, set[date]]:
    """Delete iOS rows with these HealthKit UUIDs; return (count, local days they were on)."""
    days: set[date] = set()
    count = 0
    for model, attr in ((Sample, "start"), (SleepSession, "end"), (Workout, "start")):
        column = getattr(model, attr)
        for i in range(0, len(ids), UPSERT_CHUNK):
            chunk = list(ids[i : i + UPSERT_CHUNK])
            where = (model.source == SOURCE, model.source_id.in_(chunk))
            days |= {local_day(aware(v), tz) for v in session.scalars(select(column).where(*where))}
            result = session.execute(
                delete(model).where(*where).execution_options(synchronize_session=False)
            )
            count += int(getattr(result, "rowcount", 0) or 0)
    return count, days


def import_ios_payload(session: Session, payload: IosPayload) -> set[date]:
    """Apply ``payload``; return the touched local days (``TIMEZONE``).

    Order: rows whose UUID is also in ``deleted`` are ignored, remaining rows are upserted,
    stored HAE rows overlapping them are deleted (ADR 0006), then ``deleted`` UUIDs are removed.
    Does not commit and does not recompute.
    """
    tz = ZoneInfo(get_settings().timezone)
    parsed = parse_ios(payload, frozenset(payload.deleted))
    for name in sorted(parsed.rejected_units):
        # Client-supplied unit strings are not logged (log injection); the type is a literal.
        logger.warning("ios: unexpected unit for %s (rows dropped)", name)

    samples = dedupe_rows(parsed.samples)
    sleeps = dedupe_rows(parsed.sleep_sessions)
    workouts = dedupe_rows(parsed.workouts)
    # Rows whose start/end moves to another local day on re-import: recompute the old day too.
    days = stored_days(session, Sample, samples, "start", tz, SOURCE)
    days |= stored_days(session, SleepSession, sleeps, "end", tz, SOURCE)
    days |= stored_days(session, Workout, workouts, "start", tz, SOURCE)
    upsert_rows(session, Sample, samples)
    upsert_rows(session, SleepSession, sleeps)
    upsert_rows(session, Workout, workouts)

    replaced, hae_days = delete_superseded_hae_rows(session, samples, sleeps, workouts)
    days |= hae_days
    deleted, deleted_days = _delete_ios_rows(session, list(dict.fromkeys(payload.deleted)), tz)
    days |= deleted_days
    logger.info(
        "ios: upserted samples=%d sleep_sessions=%d workouts=%d skipped=%d "
        "deleted=%d replaced_hae=%d",
        len(samples),
        len(sleeps),
        len(workouts),
        parsed.skipped,
        deleted,
        replaced,
    )

    days |= {local_day(r["start"], tz) for r in samples}
    days |= {local_day(r["end"], tz) for r in sleeps}
    days |= {local_day(r["start"], tz) for r in workouts}
    return days


def process_ios_payload(session: Session, body: Any, now: datetime) -> set[date]:
    """Validate + import ``body``, recompute ``daily_summary`` for touched days. No commit."""
    days = import_ios_payload(session, validate_payload(body))
    if days:
        recompute_days(session, days, now)
    return days


__all__ = [
    "IosPayload",
    "UnsupportedSchemaVersion",
    "ValidationError",
    "import_ios_payload",
    "process_ios_payload",
    "validate_payload",
]
