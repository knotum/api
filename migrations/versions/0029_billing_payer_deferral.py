"""add billing.payer_deferral

Revision ID: 0029_billing_payer_deferral
Revises: 0028_billing_invoice_charge
Create Date: 2026-12-16 00:00:00.000000

A payer's block held back until a Berlin day (billing spec, decision AB; SF5-6). The payer is the key, so the table
has no ``id``; ``payer_party_id`` is ``RESTRICT`` like every billing reference to a party (PD9). No enum type and no
check: ``until`` is a ``DATE NOT NULL``, and "after today" is the service's rule, since today moves. Nothing to
backfill. The downgrade drops the table.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0029_billing_payer_deferral"
down_revision: str | None = "0028_billing_invoice_charge"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "payer_deferral",
        sa.Column("payer_party_id", sa.UUID(), nullable=False),
        sa.Column("until", sa.Date(), nullable=False),
        sa.Column("principal_type", sa.Text(), nullable=False),
        sa.Column("principal_id", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["payer_party_id"], ["core.party.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("payer_party_id"),
        schema="billing",
    )


def downgrade() -> None:
    op.drop_table("payer_deferral", schema="billing")
