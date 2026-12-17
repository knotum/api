"""add billing.prepaid_account and billing.prepaid_entry

Revision ID: 0030_billing_prepaid
Revises: 0029_billing_payer_deferral
Create Date: 2026-12-17 00:00:00.000000

A payer's credit account and its credits (billing spec, decision S and PD12; SFP-1a). ``uq_prepaid_account_payer_open``
- a partial unique index over the accounts without ``closed_on`` - keeps one open account per payer;
``payer_party_id`` is ``RESTRICT`` (PD9). An entry is a ``topup`` - naming its invoice, one active credit per invoice -
or an ``adjustment`` with its mandatory note; no column stores a balance (money rule 6). Nothing to backfill: no
account exists before, and none starts with an opening balance (decision U). The downgrade drops both tables and the
enum type.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0030_billing_prepaid"
down_revision: str | None = "0029_billing_payer_deferral"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_PREPAID_ENTRY_KIND = postgresql.ENUM(
    "topup", "adjustment", name="prepaid_entry_kind", schema="billing", create_type=False
)


def upgrade() -> None:
    op.execute(sa.text("CREATE TYPE billing.prepaid_entry_kind AS ENUM ('topup', 'adjustment')"))
    op.create_table(
        "prepaid_account",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("payer_party_id", sa.UUID(), nullable=False),
        sa.Column("opened_on", sa.Date(), nullable=False),
        sa.Column("closed_on", sa.Date(), nullable=True),
        sa.Column("default_topup_cents", sa.Integer(), server_default=sa.text("10000"), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("default_topup_cents BETWEEN 1 AND 500000", name="ck_prepaid_account_default_topup_cents"),
        sa.ForeignKeyConstraint(["payer_party_id"], ["core.party.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        schema="billing",
    )
    op.create_index(
        "uq_prepaid_account_payer_open",
        "prepaid_account",
        ["payer_party_id"],
        unique=True,
        schema="billing",
        postgresql_where=sa.text("closed_on IS NULL"),
    )
    op.create_index(
        "ix_prepaid_account_payer_party_id", "prepaid_account", ["payer_party_id"], unique=False, schema="billing"
    )
    op.create_table(
        "prepaid_entry",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("prepaid_account_id", sa.UUID(), nullable=False),
        sa.Column("kind", _PREPAID_ENTRY_KIND, nullable=False),
        sa.Column("amount_cents", sa.Integer(), nullable=False),
        sa.Column("effective_on", sa.Date(), nullable=False),
        sa.Column("invoice_id", sa.UUID(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("principal_type", sa.Text(), nullable=False),
        sa.Column("principal_id", sa.Text(), nullable=False),
        sa.Column("voided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("void_reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "(kind = 'topup' AND amount_cents > 0) OR (kind = 'adjustment' AND amount_cents <> 0)",
            name="ck_prepaid_entry_amount",
        ),
        sa.CheckConstraint("(kind = 'topup') = (invoice_id IS NOT NULL)", name="ck_prepaid_entry_source"),
        sa.CheckConstraint(
            "kind <> 'adjustment' OR (note IS NOT NULL AND btrim(note) <> '')", name="ck_prepaid_entry_note"
        ),
        sa.ForeignKeyConstraint(["prepaid_account_id"], ["billing.prepaid_account.id"]),
        sa.ForeignKeyConstraint(["invoice_id"], ["billing.invoice.id"]),
        sa.PrimaryKeyConstraint("id"),
        schema="billing",
    )
    op.create_index(
        "uq_prepaid_entry_invoice_active",
        "prepaid_entry",
        ["invoice_id"],
        unique=True,
        schema="billing",
        postgresql_where=sa.text("voided_at IS NULL"),
    )
    op.create_index(
        "ix_prepaid_entry_prepaid_account_id", "prepaid_entry", ["prepaid_account_id"], unique=False, schema="billing"
    )


def downgrade() -> None:
    op.drop_table("prepaid_entry", schema="billing")
    op.drop_table("prepaid_account", schema="billing")
    op.execute(sa.text("DROP TYPE billing.prepaid_entry_kind"))
