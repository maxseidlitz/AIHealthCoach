"""Raw payload processing marker (`status`, `processed_at`), ADR 0007.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-04 12:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("raw_payloads", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("status", sa.String(length=16), server_default="pending", nullable=False)
        )
        batch_op.add_column(sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True))
    # Rows from before the marker were handled by the old background task (or failed and were
    # logged); treat them as processed so that the retention purge keeps working.
    op.execute(
        "UPDATE raw_payloads SET status = 'processed', processed_at = received_at "
        "WHERE status = 'pending'"
    )


def downgrade() -> None:
    with op.batch_alter_table("raw_payloads", schema=None) as batch_op:
        batch_op.drop_column("processed_at")
        batch_op.drop_column("status")
