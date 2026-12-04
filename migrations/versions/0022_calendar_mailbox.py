"""add calendar.mailbox

Revision ID: 0022_calendar_mailbox
Revises: 0021_system_job
Create Date: 2026-11-28 00:00:00.000000

The lesson mailboxes as data (calendar-categories spec, decision J; P0-5). ``uq_mailbox_address_lower`` keeps one
mailbox per address whatever its case - the arbiter of ``create_mailbox``'s ``ON CONFLICT``, so its expression must
stay the one ``app/services/calendar/mailboxes.py`` names.

The ``calendar`` schema is a model package, so ``migrations/env.py`` creates it on every run (``get_schemata``); this
revision only fills it, and its downgrade drops the table and leaves the schema behind, empty, as ``0015`` does for
``billing``.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0022_calendar_mailbox"
down_revision: str | None = "0021_system_job"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "mailbox",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("address", sa.Text(), nullable=False),
        sa.Column("active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("rules", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("client_state_digest", sa.LargeBinary(), nullable=True),
        sa.Column("subscription_id", sa.Text(), nullable=True),
        sa.Column("subscription_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("delta_link", sa.Text(), nullable=True),
        sa.Column("delta_window_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("subscription_id"),
        schema="calendar",
    )
    op.create_index(
        "uq_mailbox_address_lower",
        "mailbox",
        [sa.literal_column("lower(address)")],
        unique=True,
        schema="calendar",
    )


def downgrade() -> None:
    op.drop_index("uq_mailbox_address_lower", table_name="mailbox", schema="calendar")
    op.drop_table("mailbox", schema="calendar")
