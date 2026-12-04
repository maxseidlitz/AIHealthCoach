"""Web Push delivery with VAPID (pywebpush 2.5.0).

* pywebpush: https://github.com/web-push-libs/pywebpush (``webpush(subscription_info, data,
  vapid_private_key, vapid_claims, ttl, timeout, requests_session)``; status > 202 raises
  ``WebPushException`` with ``.response``).
* Protocols: Web Push https://www.rfc-editor.org/rfc/rfc8030, VAPID
  https://www.rfc-editor.org/rfc/rfc8292, message encryption https://www.rfc-editor.org/rfc/rfc8291.
* ``vapid_private_key`` is the base64url raw 32-byte key (``scripts/gen_vapid.py``); py_vapid
  ``Vapid.from_string`` accepts it. ``vapid_claims["sub"]`` must be ``mailto:`` or ``https:``.
* 404/410 from the push service mean "subscription gone" (RFC 8030 section 5.2 / 7.3).

All HTTP goes through ``app.notify.ssrf.GuardedSession``. Nothing from the message, the endpoint
or the keys is logged (only counts and status codes).
"""

from __future__ import annotations

import logging

from pywebpush import WebPusher, WebPushException, webpush  # type: ignore[import-untyped]
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models import PushSubscription
from app.notify.ssrf import GuardedSession, UnsafeEndpointError, validate_push_endpoint

log = logging.getLogger(__name__)

TTL_SECONDS = 6 * 3600
TIMEOUT_SECONDS = 10.0
GONE_STATUS = (404, 410)

__all__ = ["WebPusher", "send_webpush", "vapid_configured"]


def vapid_configured() -> bool:
    s = get_settings()
    key = s.vapid_private_key.get_secret_value() if s.vapid_private_key else ""
    return bool(key and s.vapid_subject)


def send_webpush(session: Session, payload: str) -> tuple[int, int]:
    """Send ``payload`` (JSON text) to all subscriptions.

    Returns ``(sent, removed)``. Deletes subscriptions answered with 404/410 (flush only, the
    caller commits). Skips the channel without VAPID configuration.
    """
    if not vapid_configured():
        return 0, 0
    settings = get_settings()
    assert settings.vapid_private_key is not None  # noqa: S101 (vapid_configured)
    private_key = settings.vapid_private_key.get_secret_value()
    subscriptions = list(session.scalars(select(PushSubscription)))
    if not subscriptions:
        return 0, 0
    http = GuardedSession()
    sent = removed = failed = 0
    try:
        for sub in subscriptions:
            try:
                validate_push_endpoint(sub.endpoint)
                webpush(
                    subscription_info={"endpoint": sub.endpoint, "keys": dict(sub.keys)},
                    data=payload,
                    vapid_private_key=private_key,
                    # A fresh dict per call: pywebpush mutates the claims (aud, exp).
                    vapid_claims={"sub": settings.vapid_subject},
                    ttl=TTL_SECONDS,
                    timeout=TIMEOUT_SECONDS,
                    requests_session=http,
                )
                sent += 1
            except WebPushException as exc:
                status = exc.response.status_code if exc.response is not None else None
                if status in GONE_STATUS:
                    session.delete(sub)
                    removed += 1
                else:
                    failed += 1
                    log.warning("web push failed (status=%s)", status)
            except UnsafeEndpointError:
                failed += 1
                log.warning("web push endpoint rejected by SSRF guard")
            except Exception as exc:
                failed += 1
                log.warning("web push error (%s)", type(exc).__name__)
    finally:
        http.close()
    session.flush()
    if failed:
        log.warning("web push: %d failed", failed)
    return sent, removed
