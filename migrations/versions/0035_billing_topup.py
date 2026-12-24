"""add top-up invoices: billing.invoice.kind and prepaid_account_id, billing.topup_position

Revision ID: 0035_billing_topup
Revises: 0034_billing_invoice_refresh
Create Date: 2026-12-17 00:00:00.000000

A top-up is an invoice that adds credit to a credit account (billing spec, "Credit accounts", decisions O and T;
SFP-2a). ``invoice.kind`` (``billing.invoice_kind``: ``lessons``, ``topup``) says what an invoice bills, and
``invoice.prepaid_account_id`` names a top-up's account - set exactly for a top-up (``ck_invoice_topup_account``).
Every existing invoice bills lessons and names no account, so the default ``lessons`` holds on them as they are:
nothing to backfill. A top-up bills no lesson, so its positions are frozen in ``billing.topup_position``, with the
quarter-hour rule (rule G) and ``RESTRICT`` on its invoice and its child (PD9).

The downgrade refuses while any top-up exists - an invoice of kind ``topup`` or a top-up position: the previous
revision has no place for them, and an invoice and its positions are never deleted. Without one it drops the table,
both columns and the enum type.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0035_billing_topup"
down_revision: str | None = "0034_billing_invoice_refresh"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_KIND = postgresql.ENUM("lessons", "topup", name="invoice_kind", schema="billing", create_type=False)


def upgrade() -> None:
    op.execute(sa.text("CREATE TYPE billing.invoice_kind AS ENUM ('lessons', 'topup')"))
    op.add_column(
        "invoice", sa.Column("kind", _KIND, server_default=sa.text("'lessons'"), nullable=False), schema="billing"
    )
    op.add_column("invoice", sa.Column("prepaid_account_id", sa.UUID(), nullable=True), schema="billing")
    op.create_foreign_key(
        "invoice_prepaid_account_id_fkey",
        "invoice",
        "prepaid_account",
        ["prepaid_account_id"],
        ["id"],
        source_schema="billing",
        referent_schema="billing",
    )
    op.create_check_constraint(
        "ck_invoice_topup_account", "invoice", "(kind = 'topup') = (prepaid_account_id IS NOT NULL)", schema="billing"
    )
    op.create_index("ix_invoice_prepaid_account_id", "invoice", ["prepaid_account_id"], unique=False, schema="billing")
    op.create_table(
        "topup_position",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("invoice_id", sa.UUID(), nullable=False),
        sa.Column("student_party_id", sa.UUID(), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("part_name", sa.Text(), nullable=False),
        sa.Column("minutes", sa.Integer(), nullable=False),
        sa.Column("rate_cents_per_hour", sa.Integer(), nullable=False),
        sa.Column("amount_cents", sa.Integer(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("minutes > 0 AND minutes % 15 = 0", name="ck_topup_position_quarter_hour_minutes"),
        sa.CheckConstraint(
            "rate_cents_per_hour >= 0 AND rate_cents_per_hour % 4 = 0", name="ck_topup_position_quarter_hour_cents"
        ),
        sa.CheckConstraint("amount_cents >= 0", name="ck_topup_position_amount_cents"),
        sa.ForeignKeyConstraint(["invoice_id"], ["billing.invoice.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["student_party_id"], ["core.party.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        schema="billing",
    )
    op.create_index("ix_topup_position_invoice_id", "topup_position", ["invoice_id"], unique=False, schema="billing")
    op.create_index(
        "ix_topup_position_student_party_id", "topup_position", ["student_party_id"], unique=False, schema="billing"
    )


def downgrade() -> None:
    bind = op.get_bind()
    topups = bind.scalar(sa.text("SELECT count(*) FROM billing.invoice WHERE kind <> 'lessons'"))
    positions = bind.scalar(sa.text("SELECT count(*) FROM billing.topup_position"))
    if topups or positions:
        raise RuntimeError(
            f"Downgrade refused: {topups} top-up invoices and {positions} top-up positions, which the previous "
            "revision has no place for, and an invoice is never deleted. Restore a backup taken before "
            "0035_billing_topup instead."
        )
    op.drop_index("ix_topup_position_student_party_id", table_name="topup_position", schema="billing")
    op.drop_index("ix_topup_position_invoice_id", table_name="topup_position", schema="billing")
    op.drop_table("topup_position", schema="billing")
    op.drop_index("ix_invoice_prepaid_account_id", table_name="invoice", schema="billing")
    op.drop_constraint("ck_invoice_topup_account", "invoice", schema="billing", type_="check")
    op.drop_constraint("invoice_prepaid_account_id_fkey", "invoice", schema="billing", type_="foreignkey")
    op.drop_column("invoice", "prepaid_account_id", schema="billing")
    op.drop_column("invoice", "kind", schema="billing")
    op.execute(sa.text("DROP TYPE billing.invoice_kind"))
