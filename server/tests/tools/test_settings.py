"""get_setting / flag_enabled semantics (app/tools/settings.py)."""

from __future__ import annotations

import pytest
from sqlalchemy.orm import Session

from app.tools.settings import flag_enabled, get_setting, set_setting


def test_missing_row_uses_documented_default(session: Session) -> None:
    assert get_setting(session, "share_daily_data") is True
    assert get_setting(session, "mcp_write_tools") is True


def test_unknown_key_without_default_is_none(session: Session) -> None:
    assert get_setting(session, "nope") is None


def test_explicit_default_wins_over_defaults_table_even_when_none(session: Session) -> None:
    assert get_setting(session, "share_daily_data", False) is False
    assert get_setting(session, "share_daily_data", None) is None
    assert get_setting(session, "nope", 5) == 5


def test_stored_value_is_returned_uncoerced(session: Session) -> None:
    set_setting(session, "share_daily_data", "true")
    assert get_setting(session, "share_daily_data", True) == "true"


@pytest.mark.parametrize("key", ["share_daily_data", "mcp_write_tools"])
def test_flag_missing_row_follows_default(session: Session, key: str) -> None:
    assert flag_enabled(session, key) is True


def test_flag_unknown_key_is_off(session: Session) -> None:
    assert flag_enabled(session, "nope") is False


@pytest.mark.parametrize("stored", [False, 0, 1, "true", None, [], {"a": 1}, "yes"])
@pytest.mark.parametrize("key", ["share_daily_data", "mcp_write_tools"])
def test_flag_fails_closed_for_anything_but_true(
    session: Session, key: str, stored: object
) -> None:
    set_setting(session, key, stored)
    assert flag_enabled(session, key) is False


@pytest.mark.parametrize("key", ["share_daily_data", "mcp_write_tools"])
def test_flag_true_when_stored_true(session: Session, key: str) -> None:
    set_setting(session, key, True)
    assert flag_enabled(session, key) is True
