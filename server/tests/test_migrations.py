"""Alembic migration covers the full data model (plan M0 A4, brief §6)."""

from __future__ import annotations

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import Engine, create_engine, inspect, text

# Brief §6: exactly these 15 tables.
EXPECTED_TABLES = frozenset(
    {
        "raw_payloads",
        "samples",
        "sleep_sessions",
        "workouts",
        "calendar_events",
        "checkins",
        "daily_summary",
        "health_checks",
        "plan_items",
        "chat_messages",
        "coach_memory",
        "insights",
        "agent_log",
        "settings",
        "push_subscriptions",
    }
)


def test_expected_table_count() -> None:
    assert len(EXPECTED_TABLES) == 15


def test_upgrade_head_creates_all_tables(engine: Engine) -> None:
    tables = set(inspect(engine).get_table_names())
    assert tables == EXPECTED_TABLES | {"alembic_version"}


def test_metadata_declares_exactly_the_spec_tables() -> None:
    import app.db.models  # noqa: F401  (registers mappers)
    from app.db.base import Base

    assert set(Base.metadata.tables) == EXPECTED_TABLES


def test_downgrade_base_removes_all_tables(engine: Engine, alembic_cfg: Config) -> None:
    command.downgrade(alembic_cfg, "base")
    engine.dispose()
    remaining = set(inspect(engine).get_table_names())
    assert remaining <= {"alembic_version"}


def test_upgrade_after_downgrade_roundtrip(engine: Engine, alembic_cfg: Config) -> None:
    command.downgrade(alembic_cfg, "base")
    command.upgrade(alembic_cfg, "head")
    engine.dispose()
    assert set(inspect(engine).get_table_names()) == EXPECTED_TABLES | {"alembic_version"}


def test_upgrade_head_is_idempotent(engine: Engine, alembic_cfg: Config) -> None:
    command.upgrade(alembic_cfg, "head")
    assert set(inspect(engine).get_table_names()) == EXPECTED_TABLES | {"alembic_version"}


def test_head_revision_is_0002_raw_payload_marker(engine: Engine) -> None:
    with engine.connect() as conn:
        rev = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert rev.startswith("0002")


def test_raw_payload_migration_marks_existing_rows_processed(
    alembic_cfg: Config, db_url: str
) -> None:
    command.upgrade(alembic_cfg, "0001")
    eng = create_engine(db_url)
    with eng.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO raw_payloads (source, received_at, body) "
                "VALUES ('hae', '2026-01-01 00:00:00', '{}')"
            )
        )
    command.upgrade(alembic_cfg, "head")
    with eng.connect() as conn:
        row = conn.execute(text("SELECT status, processed_at FROM raw_payloads")).one()
    eng.dispose()
    assert row[0] == "processed"
    assert row[1] is not None


def test_no_diff_between_metadata_and_migrated_db(engine: Engine) -> None:
    import app.db.models  # noqa: F401
    from app.db.base import Base

    with engine.connect() as conn:
        ctx = MigrationContext.configure(
            conn, opts={"compare_type": True, "compare_server_default": False}
        )
        diff = compare_metadata(ctx, Base.metadata)
    assert diff == []


def test_unique_constraints_exist_in_migrated_db(engine: Engine) -> None:
    insp = inspect(engine)

    def unique_column_sets(table: str) -> set[frozenset[str]]:
        sets = {frozenset(c["column_names"]) for c in insp.get_unique_constraints(table)}
        sets |= {
            frozenset(c for c in i["column_names"] if c is not None)
            for i in insp.get_indexes(table)
            if i["unique"]
        }
        return sets

    for table in ("samples", "sleep_sessions", "workouts"):
        assert frozenset({"source", "source_id"}) in unique_column_sets(table), table
    assert frozenset({"uid", "recurrence_id"}) in unique_column_sets("calendar_events")
    assert frozenset({"dedupe_key"}) in unique_column_sets("insights")


def test_make_engine_enables_wal_and_foreign_keys(db_url: str) -> None:
    from app.db.session import make_engine

    eng = make_engine(db_url)
    try:
        with eng.connect() as conn:
            mode = conn.execute(text("PRAGMA journal_mode")).scalar_one()
            fks = conn.execute(text("PRAGMA foreign_keys")).scalar_one()
        assert str(mode).lower() == "wal"
        assert fks == 1
    finally:
        eng.dispose()


def test_plain_engine_is_not_wal_by_accident(db_url: str) -> None:
    """Sanity check for the WAL test: a fresh file without make_engine is not WAL."""
    plain = create_engine(db_url.replace("test.db", "plain.db"))
    try:
        with plain.connect() as conn:
            mode = conn.execute(text("PRAGMA journal_mode")).scalar_one()
        assert str(mode).lower() != "wal"
    finally:
        plain.dispose()
