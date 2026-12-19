"""``GET /widget/summary``: read-only summary for the iOS home-screen widgets (M10, ADR 0009).

Auth: ``Authorization: Bearer <WIDGET_TOKEN>`` (constant-time compare); 503 when the setting is
unset or shorter than ``MIN_TOKEN_LENGTH`` (32), 401 when the token is missing or wrong. No
cookie auth, no LLM call, nothing is logged.
All values come from ``get_ui_overview`` (same sources and formulas as ``GET /api/overview``,
including the lazy health-check resolution); this module only selects and reshapes them.
Contract: docs/loop/m10-plan.md ("Server-Vertrag").
"""

from __future__ import annotations

import hmac
import re
from datetime import UTC, date, datetime, time
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.auth import MIN_TOKEN_LENGTH
from app.api.common import iso_z
from app.api.overview import get_ui_overview
from app.config import get_settings
from app.db.models import PlanItem
from app.db.session import get_session
from app.tools._common import tz

SCHEMA_VERSION = 1
MAX_NEXT = 3
BRIEF_LINE_MAX = 120
ELLIPSIS = "…"

# German display names of health-check kinds; mirrors HEALTH_CHECK_LABELS in web/src/labels.ts
# (keys = ``RequestHealthCheckArgs.kind`` in app/tools/health_check.py).
HEALTH_CHECK_LABELS: dict[str, str] = {
    "breathing_1min": "1 Min Atmung",
    "outdoor_run_vo2": "Lauf draußen (VO2max)",
    "checkin": "Check-in",
}

_bearer = HTTPBearer(auto_error=False)
_NO_STORE = {"Cache-Control": "no-store"}


def require_widget_token(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> None:
    """503 if ``WIDGET_TOKEN`` is unset or too short, 401 if missing or wrong (constant-time)."""
    configured = get_settings().widget_token
    expected = configured.get_secret_value() if configured is not None else ""
    if len(expected) < MIN_TOKEN_LENGTH:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="widget not configured",
            headers=_NO_STORE,
        )
    given = credentials.credentials if credentials is not None else ""
    if not hmac.compare_digest(given.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid token",
            headers={"WWW-Authenticate": "Bearer", **_NO_STORE},
        )


router = APIRouter(prefix="/widget", tags=["widget"], dependencies=[Depends(require_widget_token)])


def health_check_label(kind: str) -> str:
    """Display name; unknown kinds get the neutral fallback of ``fallbackLabel`` (labels.ts)."""
    known = HEALTH_CHECK_LABELS.get(kind)
    if known is not None:
        return known
    s = " ".join(re.sub(r"[_-]+", " ", kind).split())
    return s[:1].upper() + s[1:] if s else "Unbekannt"


_MD_HEADING = re.compile(r"^\s*#{1,6}(?:\s|$)")
_MD_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_MD_LINE_PREFIX = re.compile(r"^\s*(?:>\s*|[-*+]\s+|\d+[.)]\s+)")
_MD_MARKS = re.compile(r"[*_`~]+")
_SENTENCE_END = re.compile(r"[.!?](?=\s|$)")


def brief_line(text: str | None) -> str | None:
    """First sentence of the briefing without headings and Markdown, at most 120 chars ("…")."""
    if not text:
        return None
    for raw in text.splitlines():
        if _MD_HEADING.match(raw):  # a heading is a title, not the first sentence
            continue
        line = _MD_MARKS.sub("", _MD_LINK.sub(r"\1", _MD_LINE_PREFIX.sub("", raw)))
        line = " ".join(line.split())
        if line:
            break
    else:
        return None
    end = _SENTENCE_END.search(line)
    sentence = line[: end.end()] if end else line
    if len(sentence) > BRIEF_LINE_MAX:
        sentence = sentence[: BRIEF_LINE_MAX - len(ELLIPSIS)].rstrip() + ELLIPSIS
    return sentence


def _next_items(
    plan: list[PlanItem], checks: list[dict[str, Any]], today: date, now: datetime
) -> list[dict[str, Any]]:
    """Open plan items and open health checks of today from ``now`` on, by time, at most 3.

    Plan items without a time have no place on the timeline and are left out (the contract
    has ``time`` as ``HH:MM``; they still count in ``plan``). Health checks already performed
    (waiting for watch data) are not "next" any more.
    """
    zone = tz()
    local_now = now.astimezone(zone)
    cutoff = time(local_now.hour, local_now.minute)
    keyed: list[tuple[tuple[str, int], dict[str, Any]]] = []
    for p in plan:
        if p.done or p.time is None or p.time < cutoff:
            continue
        hhmm = p.time.strftime("%H:%M")
        item = {"time": hhmm, "title": p.title, "kind": "plan", "type": p.type.lower()}
        keyed.append(((hhmm, 0), item))
    for c in checks:
        if c["status"] != "open" or c["performed_at"] is not None:
            continue
        due = datetime.fromisoformat(c["due_at"]).astimezone(zone)
        if due.date() != today or due < local_now.replace(second=0, microsecond=0):
            continue
        hhmm = due.strftime("%H:%M")
        item = {
            "time": hhmm,
            "title": health_check_label(c["kind"]),
            "kind": "health_check",
            "type": "wellness",
        }
        keyed.append(((hhmm, 1), item))
    keyed.sort(key=lambda pair: pair[0])
    return [item for _, item in keyed[:MAX_NEXT]]


def build_summary(session: Session, now: datetime) -> dict[str, Any]:
    overview = get_ui_overview(session, now)
    today = date.fromisoformat(overview["date"])
    plan = list(
        session.scalars(
            select(PlanItem).where(PlanItem.date == today).order_by(PlanItem.time, PlanItem.id)
        ).all()
    )
    brief = overview["brief"]
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": iso_z(now),
        "date": overview["date"],
        "data_state": overview["data_state"],
        "readiness": overview["readiness"],
        "readiness_label": overview["readiness_label"],
        "hrv_ms": overview["hrv_ms"],
        "hrv_baseline": overview["hrv_baseline"],
        "rhr": overview["rhr"],
        "rhr_baseline": overview["rhr_baseline"],
        "sleep_h": overview["sleep_h"],
        "sleep_baseline_h": overview["sleep_baseline_h"],
        "brief_line": brief_line(brief["text"]) if brief is not None else None,
        "plan": {"done": sum(1 for p in plan if p.done), "total": len(plan)},
        "next": _next_items(plan, overview["health_checks"], today, now),
    }


@router.get("/summary")
def get_summary(
    response: Response, session: Annotated[Session, Depends(get_session)]
) -> dict[str, Any]:
    response.headers.update(_NO_STORE)
    return build_summary(session, datetime.now(UTC))
