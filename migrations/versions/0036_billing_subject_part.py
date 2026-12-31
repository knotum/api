"""add billing.subject_part

Revision ID: 0036_billing_subject_part
Revises: 0035_billing_topup
Create Date: 2026-12-30 00:00:00.000000

A CRM subject's sevDesk part, kept per sevDesk account (billing spec, PD4 and SF5-7; ADR 0014). It starts empty:
the links that ``SEVDESK__PART_IDS`` held are the maintainer's step (``just billing-link-subjects``), since a
migration has no confirmed account. The downgrade drops the table and the links with it.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0036_billing_subject_part"
down_revision: str | None = "0035_billing_topup"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "subject_part",
        sa.Column("sevdesk_account_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("subject_id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("part_id", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("sevdesk_account_id >= 0", name="ck_subject_part_account"),
        sa.CheckConstraint("part_id > 0", name="ck_subject_part_part"),
        sa.ForeignKeyConstraint(["subject_id"], ["core.subject.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("sevdesk_account_id", "subject_id"),
        schema="billing",
    )


def downgrade() -> None:
    op.drop_table("subject_part", schema="billing")
