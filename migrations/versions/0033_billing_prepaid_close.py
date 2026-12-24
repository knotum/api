"""hold a credit account's window in order

Revision ID: 0033_billing_prepaid_close
Revises: 0032_billing_invoice_payment
Create Date: 2026-12-17 00:00:00.000000

The close sets ``closed_on`` (billing spec, "Closing"; SFP-1c): ``ck_prepaid_account_window`` holds it on or after
``opened_on`` - the same day is a window without a day. No account was closed before this revision, so every existing
row meets the CHECK as it is: nothing to backfill. The downgrade drops the CHECK and keeps every row.
"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0033_billing_prepaid_close"
down_revision: str | None = "0032_billing_invoice_payment"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_check_constraint(
        "ck_prepaid_account_window", "prepaid_account", "closed_on IS NULL OR closed_on >= opened_on", schema="billing"
    )


def downgrade() -> None:
    op.drop_constraint("ck_prepaid_account_window", "prepaid_account", schema="billing", type_="check")
