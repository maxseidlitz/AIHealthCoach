"""get_plan and save_plan (brief §9; D3 collision rejection; M4 acceptance: a 7-day plan
without collisions is saved completely).

Collision rule (plan): [time, time+minutes) overlaps [start, end) of a non-all-day calendar
event, or another item of the same call; colliding items are rejected, the rest is saved;
the answer lists ``saved`` / ``rejected`` (with reason) and never calendar titles.
ASSUMPTION (output keys): ``saved`` / ``rejected`` lists of items, ``items`` for get_plan,
get_plan arguments ``from`` / ``to``.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import PlanItem
from app.tools.registry import ToolError
from tests.tools.conftest import BERLIN, TODAY, ToolCaller, add_event

PRIVATE_TITLE = "Geheimer Arzttermin"
WINTER = date(2026, 12, 7)


def item(
    d: date, t: str, minutes: int = 30, title: str = "Lauf", typ: str = "Training"
) -> dict[str, Any]:
    return {"date": d.isoformat(), "time": t, "title": title, "minutes": minutes, "type": typ}


def plan_rows(session: Session) -> list[PlanItem]:
    return list(session.scalars(select(PlanItem).order_by(PlanItem.date, PlanItem.time)))


def count(session: Session) -> int:
    return int(session.scalar(select(func.count()).select_from(PlanItem)) or 0)


# ---------------------------------------------------------------- get_plan


def test_get_plan_range(seeded: Session, call: ToolCaller) -> None:
    """Seed plan: 2 items today, 1 on +2, +3, +4, +5."""
    out = call(
        "get_plan", {"from": TODAY.isoformat(), "to": (TODAY + timedelta(days=2)).isoformat()}
    )
    assert [(i["date"], i["time"]) for i in out["items"]] == [
        (TODAY.isoformat(), "17:30"),
        (TODAY.isoformat(), "18:15"),
        ((TODAY + timedelta(days=2)).isoformat(), "18:30"),
    ]


def test_get_plan_inclusive_bounds_and_empty(seeded: Session, call: ToolCaller) -> None:
    d = (TODAY + timedelta(days=5)).isoformat()
    assert len(call("get_plan", {"from": d, "to": d})["items"]) == 1
    far = (TODAY + timedelta(days=40)).isoformat()
    assert call("get_plan", {"from": far, "to": far})["items"] == []


def test_get_plan_to_before_from_rejected(seeded: Session, call: ToolCaller) -> None:
    with pytest.raises(ToolError):
        call("get_plan", {"from": "2026-12-05", "to": "2026-12-03"})


def test_get_plan_invalid_date_rejected(call: ToolCaller) -> None:
    with pytest.raises(ToolError):
        call("get_plan", {"from": "03.12.2026", "to": "2026-12-05"})


# ---------------------------------------------------------------- save_plan: replace


def test_replace_only_coach_items_from_replace_from(session: Session, call: ToolCaller) -> None:
    before = WINTER - timedelta(days=1)
    session.add_all(
        [
            PlanItem(
                date=before,
                time=time(8),
                title="alt-vorher",
                minutes=30,
                type="Training",
                created_by="coach",
            ),
            PlanItem(
                date=WINTER,
                time=time(8),
                title="coach-alt",
                minutes=30,
                type="Training",
                created_by="coach",
            ),
            PlanItem(
                date=WINTER,
                time=time(9),
                title="user-eintrag",
                minutes=30,
                type="Wellness",
                created_by="user",
            ),
        ]
    )
    session.flush()
    out = call(
        "save_plan",
        {"items": [item(WINTER, "18:00", title="neu")], "replace_from": WINTER.isoformat()},
    )
    assert len(out["saved"]) == 1
    assert out["rejected"] == []
    titles = {p.title: p.created_by for p in plan_rows(session)}
    assert titles == {"alt-vorher": "coach", "user-eintrag": "user", "neu": "coach"}


def test_saved_row_fields(session: Session, call: ToolCaller) -> None:
    call(
        "save_plan",
        {
            "items": [{**item(WINTER, "07:15", 45, "Zone 2", "Training"), "note": "locker"}],
            "replace_from": WINTER.isoformat(),
        },
    )
    (row,) = plan_rows(session)
    assert (row.date, row.time, row.title, row.minutes, row.type, row.note) == (
        WINTER,
        time(7, 15),
        "Zone 2",
        45,
        "Training",
        "locker",
    )
    assert row.created_by == "coach"
    assert row.done is False


def test_empty_items_clears_coach_items_only(session: Session, call: ToolCaller) -> None:
    session.add_all(
        [
            PlanItem(
                date=WINTER,
                time=time(8),
                title="c",
                minutes=30,
                type="Training",
                created_by="coach",
            ),
            PlanItem(
                date=WINTER, time=time(9), title="u", minutes=30, type="Wellness", created_by="user"
            ),
        ]
    )
    session.flush()
    out = call("save_plan", {"items": [], "replace_from": WINTER.isoformat()})
    assert out["saved"] == []
    assert [p.title for p in plan_rows(session)] == ["u"]


# ---------------------------------------------------------------- save_plan: collisions


@pytest.mark.parametrize(
    "day",
    [
        date(2026, 12, 7),  # CET (UTC+1)
        date(2026, 7, 6),  # CEST (UTC+2)
        date(2026, 3, 29),  # spring-forward day
        date(2026, 10, 25),  # fall-back day
    ],
)
def test_collision_with_calendar_event_in_local_time(
    session: Session, call: ToolCaller, day: date
) -> None:
    """Event 10:00-11:00 Berlin (stored UTC). Half-open intervals: touching is no collision."""
    add_event(session, day, (10, 0), (11, 0), PRIVATE_TITLE)
    items = [
        item(day, "09:30", 30, "endet-genau-am-start"),  # [09:30,10:00) touches -> saved
        item(day, "09:45", 30, "ueberlappt-anfang"),  # rejected
        item(day, "10:15", 15, "mittendrin"),  # rejected
        item(day, "10:59", 5, "ueberlappt-ende"),  # rejected
        item(day, "11:00", 30, "beginnt-genau-am-ende"),  # saved
        item(day, "09:00", 30, "frei-vorher"),  # saved (wrong +1h offset would collide in DST)
    ]
    now = datetime.combine(day - timedelta(days=1), time(12), tzinfo=BERLIN)  # inside the window
    out = call("save_plan", {"items": items, "replace_from": day.isoformat()}, now=now)
    assert {i["title"] for i in out["saved"]} == {
        "endet-genau-am-start",
        "beginnt-genau-am-ende",
        "frei-vorher",
    }
    assert {i["title"] for i in out["rejected"]} == {
        "ueberlappt-anfang",
        "mittendrin",
        "ueberlappt-ende",
    }
    assert all(i["reason"] for i in out["rejected"])
    assert PRIVATE_TITLE not in str(out)
    assert {p.title for p in plan_rows(session)} == {i["title"] for i in out["saved"]}


def test_rejected_entry_names_item_and_time_only(session: Session, call: ToolCaller) -> None:
    add_event(session, WINTER, (10, 0), (11, 0), PRIVATE_TITLE)
    out = call(
        "save_plan",
        {"items": [item(WINTER, "10:30", title="Mein Lauf")], "replace_from": WINTER.isoformat()},
    )
    (rej,) = out["rejected"]
    assert rej["title"] == "Mein Lauf"
    assert rej["time"] == "10:30"
    assert PRIVATE_TITLE not in str(out)
    assert out["saved"] == []


def test_all_day_event_does_not_block(session: Session, call: ToolCaller) -> None:
    add_event(session, WINTER, (0, 0), (0, 0), "Urlaub", all_day=True)
    out = call("save_plan", {"items": [item(WINTER, "12:00")], "replace_from": WINTER.isoformat()})
    assert len(out["saved"]) == 1
    assert out["rejected"] == []


def test_collision_within_same_call(session: Session, call: ToolCaller) -> None:
    items = [
        item(WINTER, "18:00", 30, "erste"),
        item(WINTER, "18:15", 30, "zweite"),  # overlaps first -> rejected
        item(WINTER, "18:30", 30, "dritte"),  # touches the first -> saved
        item(WINTER + timedelta(days=1), "18:00", 30, "anderer-tag"),  # other day -> saved
    ]
    out = call("save_plan", {"items": items, "replace_from": WINTER.isoformat()})
    assert [i["title"] for i in out["saved"]] == ["erste", "dritte", "anderer-tag"]
    assert [i["title"] for i in out["rejected"]] == ["zweite"]
    assert count(session) == 3


def test_collision_only_rejects_the_colliding_items(session: Session, call: ToolCaller) -> None:
    add_event(session, WINTER, (18, 0), (19, 0), PRIVATE_TITLE)
    out = call(
        "save_plan",
        {
            "items": [item(WINTER, "18:30", title="x"), item(WINTER, "20:00", title="y")],
            "replace_from": WINTER.isoformat(),
        },
    )
    assert [i["title"] for i in out["saved"]] == ["y"]
    assert [i["title"] for i in out["rejected"]] == ["x"]


# ---------------------------------------------------------------- save_plan: atomicity


@pytest.mark.parametrize(
    "bad",
    [
        {**item(WINTER, "25:00")},  # impossible time
        {**item(WINTER, "7:5")},  # not HH:MM
        {**item(WINTER, "18:00", 0)},  # zero minutes
        {**item(WINTER, "18:00", -5)},
        {**item(WINTER, "18:00", typ="Sport")},  # type not Training|Wellness
        {**item(WINTER, "18:00", title="")},
        {**item(WINTER, "18:00"), "extra": 1},  # unknown field on item
        {"date": "2026-12-07", "time": "18:00", "title": "t", "minutes": 30},  # missing type
        {**item(WINTER, "18:00"), "date": "07.12.2026"},
    ],
)
def test_invalid_item_saves_nothing_and_keeps_old_plan(
    session: Session, call: ToolCaller, bad: dict[str, Any]
) -> None:
    session.add(
        PlanItem(
            date=WINTER,
            time=time(8),
            title="bleibt",
            minutes=30,
            type="Training",
            created_by="coach",
        )
    )
    session.flush()
    with pytest.raises(ToolError):
        call(
            "save_plan",
            {
                "items": [item(WINTER, "19:00", title="gueltig"), bad],
                "replace_from": WINTER.isoformat(),
            },
        )
    assert [p.title for p in plan_rows(session)] == ["bleibt"]


def test_invalid_replace_from_rejected(session: Session, call: ToolCaller) -> None:
    with pytest.raises(ToolError):
        call("save_plan", {"items": [], "replace_from": "morgen"})
    with pytest.raises(ToolError):
        call("save_plan", {"items": []})


def test_error_text_has_no_calendar_title(session: Session, call: ToolCaller) -> None:
    add_event(session, WINTER, (10, 0), (11, 0), PRIVATE_TITLE)
    with pytest.raises(ToolError) as exc:
        call(
            "save_plan",
            {"items": [item(WINTER, "99:99")], "replace_from": WINTER.isoformat()},
        )
    assert PRIVATE_TITLE not in str(exc.value)


# ---------------------------------------------------------------- 7-day plan (D3 / M4)


def test_seven_day_plan_without_collisions_is_saved_completely(
    seeded: Session, call: ToolCaller
) -> None:
    """Seed events never start before 08:30, so 07:00 is free on each of the next 7 days.
    Replaces the seed's coach plan from tomorrow on; today's items stay."""
    days = [TODAY + timedelta(days=k) for k in range(1, 8)]
    items = [
        item(d, "07:00", 30, f"Einheit {n}", "Training" if n % 2 else "Wellness")
        for n, d in enumerate(days)
    ]
    out = call("save_plan", {"items": items, "replace_from": days[0].isoformat()})
    assert out["rejected"] == []
    assert len(out["saved"]) == 7
    future = [p for p in plan_rows(seeded) if p.date >= days[0]]
    assert [p.title for p in future] == [f"Einheit {n}" for n in range(7)]
    assert [p.date for p in future] == days
    # today's coach items from the seed were before replace_from -> untouched
    assert len([p for p in plan_rows(seeded) if p.date == TODAY]) == 2


def test_seed_calendar_collision_is_detected(seeded: Session, call: ToolCaller) -> None:
    """Today 08:30-10:00 'Vorlesung' (seed): a 09:00 item collides; 10:00 does not
    (touching); the calendar title does not leak."""
    out = call(
        "save_plan",
        {
            "items": [item(TODAY, "09:00", 30, "a"), item(TODAY, "10:00", 15, "b")],
            "replace_from": TODAY.isoformat(),
        },
    )
    # 10:00-10:15 touches Vorlesung (ends 10:00) but overlaps Projektmeeting 10:15? no: ends 10:15
    assert [i["title"] for i in out["rejected"]] == ["a"]
    assert [i["title"] for i in out["saved"]] == ["b"]
    assert "Vorlesung" not in str(out)


# ---------------------------------------------------------------- guards (fix round 1)

LAST_OK = TODAY + timedelta(days=90)
FIRST_OK = TODAY - timedelta(days=1)


def test_window_bounds_are_inclusive(session: Session, call: ToolCaller) -> None:
    out = call(
        "save_plan",
        {
            "items": [item(FIRST_OK, "07:00"), item(LAST_OK, "07:00")],
            "replace_from": FIRST_OK.isoformat(),
        },
    )
    assert len(out["saved"]) == 2


@pytest.mark.parametrize("offset", [-2, 91, 400])
def test_replace_from_outside_window_rejected(
    session: Session, call: ToolCaller, offset: int
) -> None:
    d = TODAY + timedelta(days=offset)
    session.add(
        PlanItem(
            date=TODAY, time=time(8), title="alt", minutes=30, type="Training", created_by="coach"
        )
    )
    session.flush()
    for items in ([], [item(d, "08:00")]):
        with pytest.raises(ToolError):
            call("save_plan", {"items": items, "replace_from": d.isoformat()})
    assert [p.title for p in plan_rows(session)] == ["alt"]  # nothing deleted


@pytest.mark.parametrize("offset", [-2, 91])
def test_item_date_outside_window_rejected_atomically(
    session: Session, call: ToolCaller, offset: int
) -> None:
    bad = TODAY + timedelta(days=offset)
    with pytest.raises(ToolError):
        call(
            "save_plan",
            {
                "items": [item(WINTER, "08:00"), item(bad, "08:00")],
                "replace_from": FIRST_OK.isoformat(),
            },
        )
    assert count(session) == 0


def test_empty_items_inside_window_allowed(session: Session, call: ToolCaller) -> None:
    out = call("save_plan", {"items": [], "replace_from": TODAY.isoformat()})
    assert out["saved"] == []


def add_user_item(session: Session, d: date, hh: int, minutes: int, title: str) -> None:
    session.add(
        PlanItem(
            date=d, time=time(hh), title=title, minutes=minutes, type="Wellness", created_by="user"
        )
    )
    session.flush()


def test_overlap_with_user_plan_item_rejected_without_title(
    session: Session, call: ToolCaller
) -> None:
    add_user_item(session, WINTER, 18, 60, "Privat-Titel-XYZ")
    out = call(
        "save_plan",
        {
            "items": [
                item(WINTER, "18:30", 30, "kollidiert"),
                item(WINTER, "19:00", 30, "grenzt-an"),  # touches the end: no overlap
                item(WINTER, "17:30", 30, "grenzt-davor"),  # ends at 18:00: no overlap
            ],
            "replace_from": WINTER.isoformat(),
        },
    )
    assert [r["title"] for r in out["rejected"]] == ["kollidiert"]
    assert "Nutzer" in out["rejected"][0]["reason"]
    assert [s["title"] for s in out["saved"]] == ["grenzt-an", "grenzt-davor"]
    assert "Privat-Titel-XYZ" not in str(out)
    assert any(p.title == "Privat-Titel-XYZ" for p in plan_rows(session))  # user item untouched


def test_user_item_running_past_midnight_blocks_next_day(
    session: Session, call: ToolCaller
) -> None:
    add_user_item(session, WINTER, 23, 120, "spät")  # 23:00-01:00
    out = call(
        "save_plan",
        {
            "items": [item(WINTER + timedelta(days=1), "00:30", 15, "früh")],
            "replace_from": WINTER.isoformat(),
        },
    )
    assert len(out["rejected"]) == 1


def test_nonexistent_dst_gap_time_rejected(session: Session, call: ToolCaller) -> None:
    """2026-03-29 02:00 CET jumps to 03:00 CEST: 02:30 does not exist (needs NOW before it)."""
    now = datetime(2026, 3, 20, 12, 0, tzinfo=BERLIN)
    gap = date(2026, 3, 29)
    with pytest.raises(ToolError) as exc:
        call(
            "save_plan",
            {
                "items": [item(gap - timedelta(days=1), "07:00"), item(gap, "02:30")],
                "replace_from": "2026-03-21",
            },
            now=now,
        )
    assert "02:30" in str(exc.value)
    assert "Zeitumstellung" in str(exc.value)
    assert count(session) == 0
    ok = call(
        "save_plan",
        {"items": [item(gap, "03:30"), item(gap, "01:30")], "replace_from": "2026-03-21"},
        now=now,
    )
    assert len(ok["saved"]) == 2


def test_replaced_count_reports_deleted_rows(session: Session, call: ToolCaller) -> None:
    for i in range(3):
        session.add(
            PlanItem(
                date=WINTER,
                time=time(6 + i),
                title=f"c{i}",
                minutes=30,
                type="Training",
                created_by="coach",
            )
        )
    session.flush()
    out = call("save_plan", {"items": [], "replace_from": WINTER.isoformat()})
    assert out["replaced"] == 3
