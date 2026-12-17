"""add the payment state to billing.invoice

Revision ID: 0032_billing_invoice_payment
Revises: 0031_billing_prepaid_charge
Create Date: 2026-12-17 00:00:00.000000

A refresh stores what sevDesk reports of an invoice's payment (billing spec, "Payment state", decision AG; SF6-3):
``sevdesk_paid_cents`` (``paidAmount``), ``sevdesk_gross_cents`` (``sumGross``), ``sevdesk_pay_date``, ``due_on`` and
``sevdesk_sent_at``, all nullable - nothing is read before the first refresh, so nothing is backfilled.
``ck_invoice_payment_read`` holds paid amount, gross sum and due day together, as a refresh stores them whole or not
at all (PD7); ``ck_invoice_sevdesk_paid_cents`` refuses a paid amount below 0.

The downgrade refuses while any invoice holds a payment state read from sevDesk: the previous revision has no place
for it, and a downgrade never drops money read from sevDesk silently. The payment state is sevDesk's and a refresh
reads it again, so whoever wants it dropped clears the columns knowingly first.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0032_billing_invoice_payment"
down_revision: str | None = "0031_billing_prepaid_charge"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_COLUMNS = ("sevdesk_paid_cents", "sevdesk_gross_cents", "sevdesk_pay_date", "due_on", "sevdesk_sent_at")


def upgrade() -> None:
    op.add_column("invoice", sa.Column("sevdesk_paid_cents", sa.Integer(), nullable=True), schema="billing")
    op.add_column("invoice", sa.Column("sevdesk_gross_cents", sa.Integer(), nullable=True), schema="billing")
    op.add_column("invoice", sa.Column("sevdesk_pay_date", sa.Date(), nullable=True), schema="billing")
    op.add_column("invoice", sa.Column("due_on", sa.Date(), nullable=True), schema="billing")
    op.add_column("invoice", sa.Column("sevdesk_sent_at", sa.DateTime(timezone=True), nullable=True), schema="billing")
    op.create_check_constraint(
        "ck_invoice_payment_read",
        "invoice",
        "num_nonnulls(sevdesk_paid_cents, sevdesk_gross_cents, due_on) IN (0, 3)",
        schema="billing",
    )
    op.create_check_constraint("ck_invoice_sevdesk_paid_cents", "invoice", "sevdesk_paid_cents >= 0", schema="billing")


def downgrade() -> None:
    read = op.get_bind().scalar(
        sa.text(f"SELECT count(*) FROM billing.invoice WHERE num_nonnulls({', '.join(_COLUMNS)}) > 0")
    )
    if read:
        raise RuntimeError(
            f"Downgrade refused: {read} invoices hold a payment state read from sevDesk, which the previous revision "
            "has no place for. Restore a backup taken before 0032_billing_invoice_payment, or set "
            f"{', '.join(_COLUMNS)} to NULL first to drop it knowingly: a refresh reads it again."
        )
    op.drop_constraint("ck_invoice_sevdesk_paid_cents", "invoice", schema="billing", type_="check")
    op.drop_constraint("ck_invoice_payment_read", "invoice", schema="billing", type_="check")
    for column in reversed(_COLUMNS):
        op.drop_column("invoice", column, schema="billing")
