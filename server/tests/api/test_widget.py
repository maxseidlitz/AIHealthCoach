"""W1/W2 (docs/loop/m10-plan.md "Server-Vertrag GET /widget/summary"): widget summary endpoint.

Expectations are derived by hand from the contract, not from the implementation:

* Auth: ``Authorization: Bearer <WIDGET_TOKEN>`` (``hmac.compare_digest``); setting missing ->
  503 ``widget not configured``; wrong/missing -> 401; no cookie auth; ``Cache-Control:
  no-store``.
* Values ``null`` when not computable, same sources/logic as ``GET /api/overview``.
* ``brief_line``: first sentence of today's briefing, Markdown stripped, <= 120 chars, else
  shortened with "…"; ``null`` without today's briefing.
* ``next``: today's not-done plan items and open health checks from "now" (Europe/Berlin),
  sorted by time, max. 3; health-check titles are the German display names of
  ``web/src/labels.ts``.
* ``plan``: done/total plan items of today. Empty DB -> ``data_state: "empty"``.
* W2: no health values in log records, no LLM call.

Seed (``scripts.seed_testdata``, brief §14, synthetic): today has two plan items (17:30
"Lockerer Lauf, Zone 2" Training, 18:15 "1-Min-Atmung (Health-Check)" Wellness) and one open
health check ``breathing_1min`` due 18:15 local. Time is frozen (``widget_support.freeze_now``).

Assumptions where the contract is silent (reported to the orchestrator):

* "ab jetzt" is inclusive (an item at exactly ``now`` is still "next").
* Health checks in ``next`` are limited to today (``time`` is ``HH:MM`` without a date).
* ``type`` is the lower-case plan type; a ``breathing_1min`` check has type ``wellness``.
* An empty ``WIDGET_TOKEN`` or one shorter than 32 chars counts as "not configured" (503), like
  the other tokens.
"""

from __future__ import annotations

import logging
import re
import typing
from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, update
from sqlalchemy.orm import Session

from app.db.models import DailySummary, HealthCheck, PlanItem, Setting
from scripts.seed_testdata import seed
from tests.api.conftest import API_TOKEN, BEARER, BERLIN, cookie_header, login_token
from tests.api.widget_support import (
    WIDGET_AUTH,
    WIDGET_TOKEN,
    WIDGET_URL,
    configure_widget_token,
    forbid_llm,
    freeze_now,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
LABELS_TS = REPO_ROOT / "web" / "src" / "labels.ts"

TODAY = date(2026, 12, 4)  # Friday, winter time (CET, UTC+1)
AFTERNOON = datetime(2026, 12, 4, 15, 0, tzinfo=BERLIN)

WIDGET_KEYS = {
    "schema_version",
    "generated_at",
    "date",
    "data_state",
    "readiness",
    "readiness_label",
    "hrv_ms",
    "hrv_baseline",
    "rhr",
    "rhr_baseline",
    "sleep_h",
    "sleep_baseline_h",
    "brief_line",
    "plan",
    "next",
}
SHARED_WITH_OVERVIEW = (
    "date",
    "data_state",
    "readiness",
    "readiness_label",
    "hrv_ms",
    "hrv_baseline",
    "rhr",
    "rhr_baseline",
    "sleep_h",
    "sleep_baseline_h",
)
HEALTH_VALUE_KEYS = (
    "readiness",
    "hrv_ms",
    "hrv_baseline",
    "rhr",
    "rhr_baseline",
    "sleep_h",
    "sleep_baseline_h",
)
# Hand-copied from web/src/labels.ts HEALTH_CHECK_LABELS (the table the contract names).
HEALTH_CHECK_TITLES = {
    "breathing_1min": "1 Min Atmung",
    "outdoor_run_vo2": "Lauf draußen (VO2max)",
    "checkin": "Check-in",
}

Freeze = Callable[[datetime], None]


# --- fixtures ------------------------------------------------------------------------------


@pytest.fixture
def widget(app_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """Client without default credentials; WIDGET_TOKEN and API_TOKEN configured."""
    configure_widget_token(monkeypatch, WIDGET_TOKEN)
    return app_client


@pytest.fixture
def freeze(widget: TestClient, monkeypatch: pytest.MonkeyPatch) -> Freeze:
    """Freeze ``now`` (after the app is imported); default 2026-12-04 15:00 Berlin."""

    def apply(instant: datetime) -> None:
        freeze_now(monkeypatch, instant)

    apply(AFTERNOON)
    return apply


@pytest.fixture
def seeded_day(session: Session) -> date:
    seed(session, days=60, seed=7, today=TODAY)
    session.commit()
    return TODAY


def _get(c: TestClient, headers: dict[str, str] | None = None) -> Any:
    resp = c.get(WIDGET_URL, headers=WIDGET_AUTH if headers is None else headers)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _overview(c: TestClient) -> Any:
    resp = c.get("/api/overview", headers=BEARER)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _utc(day: date, hh: int, mm: int) -> datetime:
    return datetime.combine(day, time(hh, mm), tzinfo=BERLIN).astimezone(UTC)


def _clear_today(session: Session, day: date) -> None:
    session.execute(delete(PlanItem).where(PlanItem.date == day))
    session.execute(delete(HealthCheck))
    session.commit()


def _plan(
    session: Session,
    day: date,
    at: time | None,
    title: str,
    typ: str = "Training",
    done: bool = False,
) -> None:
    session.add(
        PlanItem(
            date=day,
            time=at,
            title=title,
            minutes=20,
            type=typ,
            note=None,
            done=done,
            created_by="user",
        )
    )
    session.commit()


def _check(
    session: Session,
    due: datetime,
    kind: str = "breathing_1min",
    status: str = "open",
    result: dict[str, Any] | None = None,
) -> None:
    session.add(
        HealthCheck(
            kind=kind,
            requested_at=due - timedelta(hours=3),
            due_at=due.astimezone(UTC),
            reason="synthetischer Grund",
            status=status,
            result_json=result,
        )
    )
    session.commit()


def _brief(session: Session, day: date, text: str) -> None:
    session.merge(
        Setting(
            key="brief",
            value={"date": day.isoformat(), "text": text, "created_at": "2026-12-04T05:30:00Z"},
        )
    )
    session.commit()


# --- W1: auth --------------------------------------------------------------------------------


@pytest.mark.parametrize("headers", [{}, WIDGET_AUTH])
def test_widget_503_without_setting(
    app_client: TestClient, monkeypatch: pytest.MonkeyPatch, headers: dict[str, str]
) -> None:
    configure_widget_token(monkeypatch, None)
    resp = app_client.get(WIDGET_URL, headers=headers)
    assert resp.status_code == 503
    assert resp.json()["detail"] == "widget not configured"


def test_widget_503_with_empty_setting(
    app_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # An empty token must never match "Bearer " (assumption: empty == not configured).
    configure_widget_token(monkeypatch, "")
    for headers in ({}, {"Authorization": "Bearer "}, {"Authorization": "Bearer"}):
        assert app_client.get(WIDGET_URL, headers=headers).status_code == 503


def test_widget_503_with_short_setting(
    app_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Like API_TOKEN/MCP_TOKEN: a token shorter than 32 chars counts as not configured,
    # even when the request presents exactly that token.
    short = "x" * 31
    configure_widget_token(monkeypatch, short)
    for headers in ({}, {"Authorization": f"Bearer {short}"}):
        resp = app_client.get(WIDGET_URL, headers=headers)
        assert resp.status_code == 503
        assert resp.json()["detail"] == "widget not configured"
    configure_widget_token(monkeypatch, "y" * 32)
    resp = app_client.get(WIDGET_URL, headers={"Authorization": f"Bearer {'y' * 32}"})
    assert resp.status_code == 200


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": ""},
        {"Authorization": "Bearer"},
        {"Authorization": "Bearer "},
        {"Authorization": "Bearer wrong-token"},
        {"Authorization": f"Bearer {WIDGET_TOKEN[:-1]}"},
        {"Authorization": f"Bearer {WIDGET_TOKEN}x"},
        {"Authorization": f"Basic {WIDGET_TOKEN}"},
        {"Authorization": WIDGET_TOKEN},
        {"Authorization": f"Bearer {API_TOKEN}"},  # the /api token is not a widget token
    ],
    ids=[
        "missing",
        "empty",
        "scheme-only",
        "scheme-space",
        "wrong",
        "prefix",
        "suffix",
        "basic",
        "no-scheme",
        "api-token",
    ],
)
def test_widget_401_wrong_or_missing_token(
    widget: TestClient, seeded_day: date, headers: dict[str, str]
) -> None:
    resp = widget.get(WIDGET_URL, headers=headers)
    assert resp.status_code == 401
    assert "readiness" not in resp.text


def test_widget_rejects_session_cookie(widget: TestClient, seeded_day: date) -> None:
    token = login_token(widget)
    resp = widget.get(WIDGET_URL, headers={**cookie_header(token), "X-Requested-With": "baseline"})
    assert resp.status_code == 401


def test_widget_token_compared_with_compare_digest(
    widget: TestClient, seeded_day: date, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hmac
    import secrets
    import sys

    real = hmac.compare_digest
    seen: list[tuple[Any, Any]] = []

    def spy(a: Any, b: Any) -> bool:
        seen.append((a, b))
        return real(a, b)

    monkeypatch.setattr(hmac, "compare_digest", spy)
    monkeypatch.setattr(secrets, "compare_digest", spy)
    for name, module in list(sys.modules.items()):
        if module is not None and name.startswith("app") and hasattr(module, "compare_digest"):
            monkeypatch.setattr(module, "compare_digest", spy)

    assert widget.get(WIDGET_URL, headers=WIDGET_AUTH).status_code == 200
    assert widget.get(WIDGET_URL, headers={"Authorization": "Bearer nope"}).status_code == 401

    def as_text(v: Any) -> str:
        return v.decode() if isinstance(v, bytes | bytearray) else str(v)

    compared = {as_text(a) for a, b in seen} | {as_text(b) for a, b in seen}
    assert WIDGET_TOKEN in compared
    assert "nope" in compared


def test_widget_200_json_no_store(widget: TestClient, seeded_day: date, freeze: Freeze) -> None:
    resp = widget.get(WIDGET_URL, headers=WIDGET_AUTH)
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("application/json")
    assert "no-store" in resp.headers.get("cache-control", "").lower()
    assert set(resp.json()) == WIDGET_KEYS


# --- W1: values like /api/overview ---------------------------------------------------------


def test_widget_header_fields(widget: TestClient, seeded_day: date, freeze: Freeze) -> None:
    body = _get(widget)
    assert body["schema_version"] == 1
    assert body["generated_at"] == "2026-12-04T14:00:00Z"  # 15:00 CET as UTC with "Z"
    assert body["date"] == "2026-12-04"
    assert body["data_state"] == "ok"


def test_widget_values_equal_overview(widget: TestClient, seeded_day: date, freeze: Freeze) -> None:
    body = _get(widget)
    overview = _overview(widget)
    assert {k: body[k] for k in SHARED_WITH_OVERVIEW} == {
        k: overview[k] for k in SHARED_WITH_OVERVIEW
    }
    # Seed sanity (brief §14): today's HRV 41 ms, sleep 6.2 h, low readiness.
    assert body["hrv_ms"] == pytest.approx(41.0, abs=0.05)
    assert body["sleep_h"] == pytest.approx(6.2, abs=0.01)
    assert body["readiness_label"] in {"good", "limited", "low"}


def test_widget_values_equal_overview_with_fewer_than_10_days(
    widget: TestClient, session: Session, freeze: Freeze
) -> None:
    # Brief §8: baseline needs >= 10 data days in the last 30 days without today, else None.
    seed(session, days=5, seed=7, today=TODAY)
    session.commit()
    body = _get(widget)
    overview = _overview(widget)
    assert {k: body[k] for k in SHARED_WITH_OVERVIEW} == {
        k: overview[k] for k in SHARED_WITH_OVERVIEW
    }
    assert body["data_state"] == "ok"
    assert body["hrv_baseline"] is None
    assert body["rhr_baseline"] is None
    assert body["sleep_baseline_h"] is None


def test_widget_values_equal_overview_when_today_missing(
    widget: TestClient, session: Session, seeded_day: date, freeze: Freeze
) -> None:
    session.execute(delete(DailySummary).where(DailySummary.date == seeded_day))
    session.commit()
    body = _get(widget)
    overview = _overview(widget)
    assert {k: body[k] for k in SHARED_WITH_OVERVIEW} == {
        k: overview[k] for k in SHARED_WITH_OVERVIEW
    }


def test_widget_date_is_berlin_day(widget: TestClient, seeded_day: date, freeze: Freeze) -> None:
    # 23:30 UTC on Dec 4 is 00:30 on Dec 5 in Berlin.
    freeze(datetime(2026, 12, 4, 23, 30, tzinfo=UTC))
    body = _get(widget)
    assert body["date"] == "2026-12-05"
    assert body["generated_at"] == "2026-12-04T23:30:00Z"
    assert body["date"] == _overview(widget)["date"]
    # The seed's plan items belong to Dec 4, so nothing of "today" is left.
    assert body["plan"] == {"done": 0, "total": 0}
    assert all(item["kind"] != "plan" for item in body["next"])


def test_widget_repeated_calls_are_stable(
    widget: TestClient, seeded_day: date, freeze: Freeze
) -> None:
    first = _get(widget)
    second = _get(widget)
    assert first == second


# --- W1: empty database --------------------------------------------------------------------


def test_widget_empty_database(widget: TestClient, freeze: Freeze) -> None:
    body = _get(widget)
    assert set(body) == WIDGET_KEYS
    assert body["schema_version"] == 1
    assert body["data_state"] == "empty"
    assert body["date"] == "2026-12-04"
    for key in (*HEALTH_VALUE_KEYS, "readiness_label", "brief_line"):
        assert body[key] is None, key
    assert body["plan"] == {"done": 0, "total": 0}
    assert body["next"] == []
    assert body["data_state"] == _overview(widget)["data_state"]


# --- W1: plan ------------------------------------------------------------------------------


def test_widget_plan_counts_today_only(
    widget: TestClient, session: Session, seeded_day: date, freeze: Freeze
) -> None:
    assert _get(widget)["plan"] == {"done": 0, "total": 2}  # seed: 2 items today, +2..+5 later
    session.execute(
        update(PlanItem)
        .where(PlanItem.date == seeded_day, PlanItem.title == "Lockerer Lauf, Zone 2")
        .values(done=True)
    )
    _plan(session, seeded_day - timedelta(days=1), time(9, 0), "Gestern", done=True)
    _plan(session, seeded_day + timedelta(days=1), time(9, 0), "Morgen", done=True)
    assert _get(widget)["plan"] == {"done": 1, "total": 2}


# --- W1: next ------------------------------------------------------------------------------


def test_widget_next_from_seed(widget: TestClient, seeded_day: date, freeze: Freeze) -> None:
    items = _get(widget)["next"]
    assert len(items) == 3
    for item in items:
        assert set(item) == {"time", "title", "kind", "type"}
        assert re.fullmatch(r"\d\d:\d\d", item["time"])
        assert item["kind"] in {"plan", "health_check"}
    assert [i["time"] for i in items] == ["17:30", "18:15", "18:15"]
    assert items[0] == {
        "time": "17:30",
        "title": "Lockerer Lauf, Zone 2",
        "kind": "plan",
        "type": "training",
    }
    rest = sorted((i["kind"], i["title"], i["type"]) for i in items[1:])
    assert rest == [
        ("health_check", "1 Min Atmung", "wellness"),
        ("plan", "1-Min-Atmung (Health-Check)", "wellness"),
    ]


def test_widget_matches_plan_example(
    widget: TestClient, session: Session, seeded_day: date, freeze: Freeze
) -> None:
    # The contract example: 07:42 local, the 18:15 plan item already done.
    freeze(datetime(2026, 12, 4, 6, 42, tzinfo=UTC))
    session.execute(
        update(PlanItem)
        .where(PlanItem.date == seeded_day, PlanItem.title == "1-Min-Atmung (Health-Check)")
        .values(done=True)
    )
    session.commit()
    body = _get(widget)
    assert body["generated_at"] == "2026-12-04T06:42:00Z"
    assert body["plan"] == {"done": 1, "total": 2}
    assert body["next"] == [
        {"time": "17:30", "title": "Lockerer Lauf, Zone 2", "kind": "plan", "type": "training"},
        {"time": "18:15", "title": "1 Min Atmung", "kind": "health_check", "type": "wellness"},
    ]


def test_widget_next_excludes_past_items(
    widget: TestClient, seeded_day: date, freeze: Freeze
) -> None:
    freeze(datetime(2026, 12, 4, 17, 45, tzinfo=BERLIN))
    items = _get(widget)["next"]
    assert [i["time"] for i in items] == ["18:15", "18:15"]
    assert "Lockerer Lauf, Zone 2" not in {i["title"] for i in items}
    freeze(datetime(2026, 12, 4, 18, 16, tzinfo=BERLIN))
    assert _get(widget)["next"] == []


def test_widget_next_boundary_now_is_inclusive(
    widget: TestClient, session: Session, seeded_day: date, freeze: Freeze
) -> None:
    _clear_today(session, seeded_day)
    _plan(session, seeded_day, time(14, 59), "Eine Minute vorbei")
    _plan(session, seeded_day, time(15, 0), "Genau jetzt")
    _check(session, _utc(seeded_day, 14, 59), kind="checkin")
    _check(session, _utc(seeded_day, 15, 0))
    items = _get(widget)["next"]  # now = 15:00:00 local
    assert sorted((i["time"], i["kind"], i["title"]) for i in items) == [
        ("15:00", "health_check", "1 Min Atmung"),
        ("15:00", "plan", "Genau jetzt"),
    ]


def test_widget_next_excludes_done_other_days_and_closed_checks(
    widget: TestClient, session: Session, seeded_day: date, freeze: Freeze
) -> None:
    _clear_today(session, seeded_day)
    _plan(session, seeded_day, time(16, 0), "Erledigt", done=True)
    _plan(session, seeded_day - timedelta(days=1), time(16, 0), "Gestern")
    _plan(session, seeded_day + timedelta(days=1), time(16, 0), "Morgen")
    _check(
        session,
        _utc(seeded_day, 16, 0),
        status="done",
        result={"hrv_ms": 50.0, "delta_ms": 1.0, "performed_at": "2026-12-04T13:50:00Z"},
    )
    _check(session, _utc(seeded_day, 16, 30), kind="checkin", status="expired")
    _check(session, _utc(seeded_day + timedelta(days=1), 9, 0))  # tomorrow (assumption)
    _plan(session, seeded_day, time(20, 0), "Offen", typ="Wellness")
    assert _get(widget)["next"] == [
        {"time": "20:00", "title": "Offen", "kind": "plan", "type": "wellness"}
    ]


def test_widget_next_sorted_and_max_three(
    widget: TestClient, session: Session, seeded_day: date, freeze: Freeze
) -> None:
    _clear_today(session, seeded_day)
    _plan(session, seeded_day, time(21, 0), "Spät")
    _plan(session, seeded_day, time(16, 30), "Zweiter", typ="Wellness")
    _check(session, _utc(seeded_day, 19, 0), kind="outdoor_run_vo2")
    _check(session, _utc(seeded_day, 15, 45), kind="checkin")
    _plan(session, seeded_day, time(17, 0), "Dritter")
    items = _get(widget)["next"]
    assert [(i["time"], i["title"]) for i in items] == [
        ("15:45", "Check-in"),
        ("16:30", "Zweiter"),
        ("17:00", "Dritter"),
    ]


def test_widget_health_check_titles_are_german(
    widget: TestClient, session: Session, seeded_day: date, freeze: Freeze
) -> None:
    _clear_today(session, seeded_day)
    for minute, kind in enumerate(HEALTH_CHECK_TITLES):
        _check(session, _utc(seeded_day, 16, minute * 10), kind=kind)
    items = _get(widget)["next"]
    assert [i["kind"] for i in items] == ["health_check"] * 3
    assert [i["title"] for i in items] == list(HEALTH_CHECK_TITLES.values())
    for item in items:
        assert "_" not in item["title"]
        assert item["type"] in {"training", "wellness"}
    assert items[0]["type"] == "wellness"  # breathing_1min, as in the contract example


def test_health_check_label_table_matches_tool_and_pwa() -> None:
    from app.tools.health_check import HealthCheckInput

    kinds = set(typing.get_args(HealthCheckInput.model_fields["kind"].annotation))
    assert set(HEALTH_CHECK_TITLES) == kinds
    block = re.search(r"HEALTH_CHECK_LABELS[^{]*\{([^}]*)\}", LABELS_TS.read_text("utf-8"))
    assert block is not None
    pwa = dict(re.findall(r"(\w+):\s*\"([^\"]*)\"", block.group(1)))
    assert pwa == HEALTH_CHECK_TITLES


def test_widget_next_across_dst_start(widget: TestClient, session: Session, freeze: Freeze) -> None:
    # 2027-03-28: clocks go from 02:00 CET to 03:00 CEST. 08:00 UTC = 10:00 local (UTC+2).
    day = date(2027, 3, 28)
    seed(session, days=30, seed=7, today=day)
    session.commit()
    _clear_today(session, day)
    freeze(datetime(2027, 3, 28, 8, 0, tzinfo=UTC))
    _check(session, datetime(2027, 3, 28, 0, 30, tzinfo=UTC))  # 01:30 CET, already past
    _check(session, datetime(2027, 3, 28, 10, 30, tzinfo=UTC), kind="checkin")  # 12:30 CEST
    _plan(session, day, time(12, 0), "Mittagslauf")
    body = _get(widget)
    assert body["date"] == "2027-03-28"
    assert [(i["time"], i["title"]) for i in body["next"]] == [
        ("12:00", "Mittagslauf"),
        ("12:30", "Check-in"),
    ]
    # 00:30 UTC = 01:30 CET: the 01:30 check is "now", 10:30 UTC is still 12:30 local.
    freeze(datetime(2027, 3, 28, 0, 30, tzinfo=UTC))
    times = [i["time"] for i in _get(widget)["next"] if i["kind"] == "health_check"]
    assert times == ["01:30", "12:30"]


# --- W1: brief_line ------------------------------------------------------------------------


def test_widget_brief_line_null_without_brief(
    widget: TestClient, seeded_day: date, freeze: Freeze
) -> None:
    assert _get(widget)["brief_line"] is None


def test_widget_brief_line_null_for_yesterdays_brief(
    widget: TestClient, session: Session, seeded_day: date, freeze: Freeze
) -> None:
    _brief(session, seeded_day - timedelta(days=1), "Gestern war ein guter Tag. Mehr Text.")
    assert _get(widget)["brief_line"] is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "Heute locker bleiben: Zone-2-Lauf statt Intervallen. Morgen wieder Gas.",
            "Heute locker bleiben: Zone-2-Lauf statt Intervallen.",
        ),
        (
            "**Heute locker bleiben:** Zone-2-Lauf statt Intervallen. Deine HRV liegt unter "
            "der Baseline.",
            "Heute locker bleiben: Zone-2-Lauf statt Intervallen.",
        ),
        (
            "*Heute* locker bleiben: `Zone-2`-Lauf statt __Intervallen__. Rest.",
            "Heute locker bleiben: Zone-2-Lauf statt Intervallen.",
        ),
        ("Nur ein Satz.", "Nur ein Satz."),
    ],
    ids=["plain", "bold", "italic-code-underscore", "single"],
)
def test_widget_brief_line_first_sentence_without_markdown(
    widget: TestClient,
    session: Session,
    seeded_day: date,
    freeze: Freeze,
    text: str,
    expected: str,
) -> None:
    _brief(session, seeded_day, text)
    assert _get(widget)["brief_line"] == expected


def _sentence_of_length(n: int) -> str:
    words: list[str] = []
    out = "Heute"
    while len(out) + 1 < n:
        words.append("ruhig")
        out = "Heute " + " ".join(words)
    out = out[: n - 1].rstrip()
    out = out + "x" * (n - 1 - len(out)) + "."
    assert len(out) == n
    return out


def test_widget_brief_line_exactly_120_chars_unchanged(
    widget: TestClient, session: Session, seeded_day: date, freeze: Freeze
) -> None:
    sentence = _sentence_of_length(120)
    _brief(session, seeded_day, f"{sentence} Zweiter Satz.")
    assert _get(widget)["brief_line"] == sentence


@pytest.mark.parametrize("length", [121, 400])
def test_widget_brief_line_long_sentence_shortened(
    widget: TestClient, session: Session, seeded_day: date, freeze: Freeze, length: int
) -> None:
    sentence = _sentence_of_length(length)
    _brief(session, seeded_day, f"{sentence} Zweiter Satz.")
    line = _get(widget)["brief_line"]
    assert isinstance(line, str)
    assert len(line) <= 120
    assert line.endswith("…")
    stem = line[:-1].rstrip()
    assert stem
    assert sentence.startswith(stem)


# --- W2: logs and LLM ----------------------------------------------------------------------


@pytest.fixture
def _with_brief(session: Session, seeded_day: date) -> None:
    _brief(session, seeded_day, "Heute locker bleiben: Zone-2-Lauf statt Intervallen. Mehr.")


def _number_pattern(value: float) -> re.Pattern[str]:
    variants = {str(value), f"{value:g}"}
    if float(value).is_integer():
        variants |= {str(int(value)), f"{int(value)}.0"}
    alternatives = "|".join(re.escape(v) for v in sorted(variants, key=len, reverse=True))
    return re.compile(rf"(?<![\d.])(?:{alternatives})(?![\d])")


def test_widget_logs_no_health_values(
    widget: TestClient,
    seeded_day: date,
    _with_brief: None,
    freeze: Freeze,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.clear()
    with caplog.at_level(logging.DEBUG):
        body = _get(widget)
    # SQLAlchemy's own engine echo is not application logging (and not enabled in production).
    messages = [r.getMessage() for r in caplog.records if not r.name.startswith("sqlalchemy")]
    text = "\n".join(messages)
    values = [body[k] for k in HEALTH_VALUE_KEYS if body[k] is not None]
    assert values, "seed should yield health values"
    for value in values:
        assert not _number_pattern(value).search(text), f"health value {value} in logs"
    assert body["brief_line"] not in text
    assert WIDGET_TOKEN not in text


def test_widget_never_calls_llm(
    widget: TestClient,
    seeded_day: date,
    _with_brief: None,
    freeze: Freeze,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = forbid_llm(monkeypatch)
    assert _get(widget)["brief_line"] is not None
    assert calls == []


def test_widget_never_calls_llm_without_brief(
    widget: TestClient, seeded_day: date, freeze: Freeze, monkeypatch: pytest.MonkeyPatch
) -> None:
    # No briefing today: the endpoint must answer null, never generate one.
    calls = forbid_llm(monkeypatch)
    assert _get(widget)["brief_line"] is None
    assert calls == []
