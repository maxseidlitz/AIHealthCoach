"""Alembic environment: URL from app.config, batch mode for SQLite.

Docs: https://alembic.sqlalchemy.org/en/latest/batch.html
"""

from logging.config import fileConfig
from typing import Any

from alembic import context

import app.db.models  # noqa: F401  (register all tables on Base.metadata)
from app.config import get_settings
from app.db.base import Base, UTCDateTime
from app.db.session import make_engine

config = context.config
if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def _database_url() -> str:
    # Tests may pass an explicit URL via `config.set_main_option("sqlalchemy.url", ...)`.
    url = config.get_main_option("sqlalchemy.url")
    return url or get_settings().database_url


def _render_item(type_: str, obj: Any, autogen_context: Any) -> str | bool:
    # Render the UTC TypeDecorator as its plain impl so migrations don't import app code.
    if type_ == "type" and isinstance(obj, UTCDateTime):
        return "sa.DateTime(timezone=True)"
    return False


def _common_options() -> dict[str, Any]:
    return {
        "target_metadata": target_metadata,
        "render_as_batch": True,
        "compare_type": True,
        "render_item": _render_item,
    }


def run_migrations_offline() -> None:
    context.configure(
        url=_database_url(),
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        **_common_options(),
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = config.attributes.get("connection")
    if connectable is not None:
        context.configure(connection=connectable, **_common_options())
        with context.begin_transaction():
            context.run_migrations()
        return

    engine = make_engine(_database_url())
    try:
        with engine.connect() as connection:
            context.configure(connection=connection, **_common_options())
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
