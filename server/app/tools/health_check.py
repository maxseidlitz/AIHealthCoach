"""request_health_check: create an open health check (push follows in M6)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from pydantic import AwareDatetime, Field
from sqlalchemy.orm import Session

from app.db.models import HealthCheck
from app.tools._common import tz
from app.tools.registry import Tool, ToolError, ToolInput, register

PAST_TOLERANCE = timedelta(hours=1)


class HealthCheckInput(ToolInput):
    kind: Literal["breathing_1min", "outdoor_run_vo2", "checkin"]
    due_at: AwareDatetime = Field(
        description="ISO-8601 mit Zeitzone, z. B. 2026-12-04T07:30:00+01:00"
    )
    reason: str = Field(min_length=1, max_length=500)


def notify(check: HealthCheck) -> None:
    """Push hook. TODO(M6): send Web Push/ntfy here; deliberately no network call in M3."""


def request_health_check(session: Session, args: HealthCheckInput, now: datetime) -> dict[str, Any]:
    if args.due_at < now - PAST_TOLERANCE:
        raise ToolError("due_at liegt mehr als 1 Stunde in der Vergangenheit.")
    check = HealthCheck(
        kind=args.kind,
        requested_at=now.astimezone(UTC),
        due_at=args.due_at.astimezone(UTC),
        reason=args.reason,
        status="open",
    )
    session.add(check)
    session.flush()
    notify(check)
    return {
        "id": check.id,
        "kind": check.kind,
        "due_at": args.due_at.astimezone(tz()).isoformat(timespec="minutes"),
        "status": "open",
    }


register(
    Tool(
        name="request_health_check",
        description=(
            "Legt einen Health-Check an (breathing_1min, outdoor_run_vo2, checkin) mit "
            "Fälligkeit (ISO-8601 mit Zeitzone) und Begründung; der Nutzer wird erinnert."
        ),
        input_model=HealthCheckInput,
        handler=request_health_check,
        writes=True,
    )
)
