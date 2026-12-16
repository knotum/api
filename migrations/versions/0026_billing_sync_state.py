"""add billing.sync_state

Revision ID: 0026_billing_sync_state
Revises: 0025_billing_cancellation_reason
Create Date: 2026-12-16 00:00:00.000000

How current billing's copies are (billing spec, decision AJ; SF4-4): one row per source - ``calendar_import`` now,
``invoice_refresh`` with SF6-5 - its key the source, which ``ck_sync_state_source`` keeps to the two. A row holds when
a run last succeeded and when one last ran, the failing run's error class and the last success's counts; never a
message, an id or a name. Nothing to backfill: the first run writes the row. The downgrade drops the table; it has no
enum type.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0026_billing_sync_state"
down_revision: str | None = "0025_billing_cancellation_reason"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "sync_state",
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("succeeded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("failure", sa.Text(), nullable=True),
        sa.Column("counts", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("source IN ('calendar_import', 'invoice_refresh')", name="ck_sync_state_source"),
        sa.PrimaryKeyConstraint("source"),
        schema="billing",
    )


def downgrade() -> None:
    op.drop_table("sync_state", schema="billing")
