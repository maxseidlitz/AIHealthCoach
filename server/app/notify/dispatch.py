"""Notification dispatch (plan M6 "Notify-API"): quiet hours, truncation, both channels."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.orm import Session

from app.db.models import AgentLog
from app.notify.ntfy import send_ntfy
from app.notify.quiet import is_quiet
from app.notify.webpush import send_webpush

log = logging.getLogger(__name__)

TITLE_MAX = 60
BODY_MAX = 160
JOB = "notify"


@dataclass(frozen=True)
class NotifyResult:
    sent_webpush: int
    sent_ntfy: int
    suppressed_quiet: bool


def truncate(text: str, limit: int) -> str:
    """Collapse whitespace and cut to ``limit`` characters (last one ``…`` if cut)."""
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _check_url(url: str) -> None:
    if not url.startswith("/") or url.startswith("//") or "\\" in url or "\n" in url:
        raise ValueError("url must be a relative path such as /#coach")


def send_notification(
    session: Session, *, title: str, body: str, url: str, now: datetime, kind: str
) -> NotifyResult:
    """Send a push to all channels unless inside quiet hours. Commits the session.

    ``url`` is a relative app path. A failing channel never blocks the other. ``agent_log``
    receives ``{kind, channels, counts}`` only; no message content is logged anywhere.
    """
    _check_url(url)
    removed = 0
    if is_quiet(session, now):
        result = NotifyResult(0, 0, True)
    else:
        t, b = truncate(title, TITLE_MAX), truncate(body, BODY_MAX)
        payload = json.dumps({"title": t, "body": b, "url": url}, ensure_ascii=False)
        sent_wp = sent_ntfy = 0
        try:
            sent_wp, removed = send_webpush(session, payload)
        except Exception as exc:
            log.warning("web push channel error (%s)", type(exc).__name__)
        try:
            sent_ntfy = send_ntfy(t, b)
        except Exception as exc:
            log.warning("ntfy channel error (%s)", type(exc).__name__)
        result = NotifyResult(sent_wp, sent_ntfy, False)
    channels = [
        name
        for name, count in (("webpush", result.sent_webpush), ("ntfy", result.sent_ntfy))
        if count
    ]
    detail: dict[str, object] = {
        "kind": kind,
        "channels": channels,
        "counts": {
            "webpush": result.sent_webpush,
            "ntfy": result.sent_ntfy,
            "removed_subscriptions": removed,
        },
        "suppressed_quiet": result.suppressed_quiet,
    }
    session.add(
        AgentLog(
            job=JOB,
            action="suppressed_quiet" if result.suppressed_quiet else "sent",
            detail=json.dumps(detail),
            at=now,
        )
    )
    session.commit()
    return result
