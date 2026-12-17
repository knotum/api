"""add the scheduled refresh's columns to billing.invoice

Revision ID: 0034_billing_invoice_refresh
Revises: 0033_billing_prepaid_close
Create Date: 2026-12-17 00:00:00.000000

The scheduled refresh (billing spec, "Payment state", decision AH; SF6-5) and the refresh route store on each invoice
``sevdesk_missing`` - sevDesk's last read answered ``404``, a flag that never voids (PD7) - and
``refresh_attempted_at``, when a refresh last tried to read it, whatever its outcome: the job takes the invoices never
tried first, then the oldest attempt. Every existing invoice starts unflagged and never tried, so nothing is
backfilled.

The downgrade drops both columns with what they hold. Neither is money: the flag and the time are what the last read
saw, and the next refresh reads them again.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0034_billing_invoice_refresh"
down_revision: str | None = "0033_billing_prepaid_close"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "invoice",
        sa.Column("sevdesk_missing", sa.Boolean(), server_default=sa.false(), nullable=False),
        schema="billing",
    )
    op.add_column(
        "invoice", sa.Column("refresh_attempted_at", sa.DateTime(timezone=True), nullable=True), schema="billing"
    )


def downgrade() -> None:
    op.drop_column("invoice", "refresh_attempted_at", schema="billing")
    op.drop_column("invoice", "sevdesk_missing", schema="billing")
