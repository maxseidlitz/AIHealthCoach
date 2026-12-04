"""F3 (plan M6, brief §11 "Quiet Hours"): no push (Web Push *and* ntfy) inside the quiet window.

Window = setting ``quiet_hours`` ``{"start":"22:00","end":"07:00"}`` in local time (Europe/Berlin),
default 22:00-07:00. Start is inclusive, end exclusive; start > end wraps over midnight. Expected
values are derived by hand from the tz rules: Berlin is UTC+1 (CET) until the last Sunday of March
(2027-03-28, 02:00 -> 03:00), then UTC+2 (CEST) until the last Sunday of October (2027-10-31,
03:00 -> 02:00). Job-level quiet-hour behaviour (briefing/follow-up) is in
``tests/agent/test_quiet_hours_jobs.py``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app.db.models import Setting
from app.notify.dispatch import send_notification
from tests.notify.helpers import (
    FCM,
    FakeHttp,
    FakePush,
    add_subscription,
    configure_ntfy,
    configure_vapid,
    local,
    utc,
)


@pytest.fixture
def channels(
    session: Session, monkeypatch: pytest.MonkeyPatch, push: FakePush, http: FakeHttp
) -> None:
    configure_vapid(monkeypatch)
    configure_ntfy(monkeypatch)
    add_subscription(session, FCM)


def _set_window(session: Session, start: str, end: str) -> None:
    session.merge(Setting(key="quiet_hours", value={"start": start, "end": end}))
    session.commit()


def _send(session: Session, now: datetime) -> Any:
    return send_notification(
        session, title="Titel", body="Text", url="/#heute", now=now, kind="test"
    )


def _assert_suppressed(result: Any, push: FakePush, http: FakeHttp) -> None:
    assert result.suppressed_quiet is True
    assert (result.sent_webpush, result.sent_ntfy) == (0, 0)
    assert push.calls == []
    assert http.calls == []


def _assert_sent(result: Any, push: FakePush, http: FakeHttp) -> None:
    assert result.suppressed_quiet is False
    assert (result.sent_webpush, result.sent_ntfy) == (1, 1)
    assert len(push.calls) == 1
    assert len(http.calls) == 1


# 2026-12-03 is a CET day (UTC+1). (local time, suppressed?) with the default window.
DEFAULT_WINDOW = [
    ((21, 59, 59), False),
    ((22, 0, 0), True),  # start inclusive
    ((23, 59, 59), True),
    ((0, 0, 0), True),  # after midnight (next local day)
    ((3, 30, 0), True),
    ((6, 59, 59), True),
    ((7, 0, 0), False),  # end exclusive
    ((12, 0, 0), False),
]


@pytest.mark.parametrize(("hms", "suppressed"), DEFAULT_WINDOW)
def test_default_window_22_to_07(
    session: Session,
    channels: None,
    push: FakePush,
    http: FakeHttp,
    hms: tuple[int, int, int],
    suppressed: bool,
) -> None:
    now = local(2026, 12, 4, *hms)  # no stored setting -> default 22:00-07:00
    result = _send(session, now)
    if suppressed:
        _assert_suppressed(result, push, http)
    else:
        _assert_sent(result, push, http)


@pytest.mark.parametrize(
    ("hms", "suppressed"),
    [
        ((12, 59, 59), False),
        ((13, 0, 0), True),
        ((14, 59, 59), True),
        ((15, 0, 0), False),
        ((22, 30, 0), False),  # the default window must NOT apply once a custom one is stored
        ((3, 0, 0), False),
    ],
)
def test_custom_same_day_window(
    session: Session,
    channels: None,
    push: FakePush,
    http: FakeHttp,
    hms: tuple[int, int, int],
    suppressed: bool,
) -> None:
    _set_window(session, "13:00", "15:00")
    result = _send(session, local(2026, 12, 3, *hms))
    if suppressed:
        _assert_suppressed(result, push, http)
    else:
        _assert_sent(result, push, http)


@pytest.mark.parametrize(
    ("hms", "suppressed"),
    [((23, 0, 0), False), ((0, 0, 0), True), ((6, 59, 59), True), ((7, 0, 0), False)],
)
def test_window_starting_at_midnight(
    session: Session,
    channels: None,
    push: FakePush,
    http: FakeHttp,
    hms: tuple[int, int, int],
    suppressed: bool,
) -> None:
    _set_window(session, "00:00", "07:00")
    result = _send(session, local(2026, 12, 3, *hms))
    if suppressed:
        _assert_suppressed(result, push, http)
    else:
        _assert_sent(result, push, http)


@pytest.mark.parametrize(
    ("now", "suppressed"),
    [
        # Spring forward: 2027-03-28 02:00 CET -> 03:00 CEST (01:00 UTC).
        (utc(2027, 3, 27, 20, 59, 59), False),  # 21:59:59 CET
        (utc(2027, 3, 27, 21, 0, 0), True),  # 22:00 CET (start)
        (utc(2027, 3, 28, 4, 30, 0), True),  # 06:30 CEST (a fixed +1 offset would say 05:30)
        (utc(2027, 3, 28, 4, 59, 59), True),  # 06:59:59 CEST
        (utc(2027, 3, 28, 5, 0, 0), False),  # 07:00 CEST (a fixed +1 offset would say 06:00)
        (utc(2027, 3, 28, 19, 59, 59), False),  # 21:59:59 CEST
        (utc(2027, 3, 28, 20, 0, 0), True),  # 22:00 CEST
        # Fall back: 2027-10-31 03:00 CEST -> 02:00 CET (01:00 UTC).
        (utc(2027, 10, 30, 19, 59, 59), False),  # 21:59:59 CEST
        (utc(2027, 10, 30, 20, 0, 0), True),  # 22:00 CEST
        (utc(2027, 10, 31, 0, 30, 0), True),  # 02:30 CEST (first pass)
        (utc(2027, 10, 31, 1, 30, 0), True),  # 02:30 CET (second pass)
        (utc(2027, 10, 31, 5, 30, 0), True),  # 06:30 CET (a fixed +2 offset would say 07:30)
        (utc(2027, 10, 31, 5, 59, 59), True),  # 06:59:59 CET
        (utc(2027, 10, 31, 6, 0, 0), False),  # 07:00 CET
    ],
)
def test_default_window_across_dst_changes(
    session: Session,
    channels: None,
    push: FakePush,
    http: FakeHttp,
    now: datetime,
    suppressed: bool,
) -> None:
    result = _send(session, now)
    if suppressed:
        _assert_suppressed(result, push, http)
    else:
        _assert_sent(result, push, http)


@pytest.mark.parametrize(
    ("now", "suppressed"),
    [
        (utc(2027, 3, 28, 0, 59, 59), False),  # 01:59:59 CET, before the gap
        (utc(2027, 3, 28, 1, 0, 0), True),  # 03:00 CEST: local clock is past 02:30
    ],
)
def test_window_start_inside_the_spring_gap(
    session: Session,
    channels: None,
    push: FakePush,
    http: FakeHttp,
    now: datetime,
    suppressed: bool,
) -> None:
    """02:30 does not exist on 2027-03-28; the wall clock decides (01:59 < 02:30 <= 03:00)."""
    _set_window(session, "02:30", "07:00")
    result = _send(session, now)
    if suppressed:
        _assert_suppressed(result, push, http)
    else:
        _assert_sent(result, push, http)


def test_suppression_blocks_both_channels(
    session: Session, channels: None, push: FakePush, http: FakeHttp
) -> None:
    result = _send(session, local(2026, 12, 3, 23, 0))
    _assert_suppressed(result, push, http)


def test_window_is_read_on_every_call(
    session: Session, channels: None, push: FakePush, http: FakeHttp
) -> None:
    now = local(2026, 12, 3, 12, 0)
    _set_window(session, "11:00", "13:00")
    _assert_suppressed(_send(session, now), push, http)
    _set_window(session, "14:00", "16:00")
    _assert_sent(_send(session, now), push, http)


@pytest.mark.parametrize(
    "broken",
    [None, "22:00-07:00", {"start": "22:00"}, {"start": "25:00", "end": "07:00"}, [], 5],
)
def test_unusable_setting_falls_back_to_the_default_window(
    session: Session, channels: None, push: FakePush, http: FakeHttp, broken: Any
) -> None:
    session.merge(Setting(key="quiet_hours", value=broken))
    session.commit()
    _assert_suppressed(_send(session, local(2026, 12, 3, 23, 0)), push, http)
    push.calls.clear()
    http.calls.clear()
    _assert_sent(_send(session, local(2026, 12, 3, 12, 0)), push, http)
