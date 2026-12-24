"""add the prepaid charge to billing.lesson_charge

Revision ID: 0031_billing_prepaid_charge
Revises: 0030_billing_prepaid
Create Date: 2026-12-17 00:00:00.000000

A lesson's charge is an invoice position or a debit on a credit account (billing spec, decisions O and S, PD12;
SFP-1b): ``lesson_charge`` gains ``prepaid_account_id``, ``invoice_id`` becomes nullable, and
``ck_lesson_charge_target`` holds exactly one of the two. ``uq_lesson_charge_active`` keeps one active charge per
lesson on both paths (money rule 5). Every existing charge names its invoice, so the CHECK holds on them as they are:
nothing to backfill. The downgrade refuses while any charge names a credit account, voided ones included: the
previous schema has no place for them, and a charge is never deleted (money rule 5). Without such a charge it restores
``invoice_id NOT NULL``.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0031_billing_prepaid_charge"
down_revision: str | None = "0030_billing_prepaid"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("lesson_charge", sa.Column("prepaid_account_id", sa.UUID(), nullable=True), schema="billing")
    op.create_foreign_key(
        "lesson_charge_prepaid_account_id_fkey",
        "lesson_charge",
        "prepaid_account",
        ["prepaid_account_id"],
        ["id"],
        source_schema="billing",
        referent_schema="billing",
    )
    op.alter_column("lesson_charge", "invoice_id", existing_type=sa.UUID(), nullable=True, schema="billing")
    op.create_check_constraint(
        "ck_lesson_charge_target",
        "lesson_charge",
        "num_nonnulls(invoice_id, prepaid_account_id) = 1",
        schema="billing",
    )
    op.create_index(
        "ix_lesson_charge_prepaid_account_id", "lesson_charge", ["prepaid_account_id"], unique=False, schema="billing"
    )


def downgrade() -> None:
    prepaid_charges = op.get_bind().scalar(
        sa.text("SELECT count(*) FROM billing.lesson_charge WHERE prepaid_account_id IS NOT NULL")
    )
    if prepaid_charges:
        raise RuntimeError(
            f"Downgrade refused: {prepaid_charges} lesson charges on credit accounts, which the previous revision has "
            "no place for, and a charge is never deleted (money rule 5). Restore a backup taken before "
            "0031_billing_prepaid_charge instead."
        )
    op.drop_index("ix_lesson_charge_prepaid_account_id", table_name="lesson_charge", schema="billing")
    op.drop_constraint("ck_lesson_charge_target", "lesson_charge", schema="billing", type_="check")
    op.alter_column("lesson_charge", "invoice_id", existing_type=sa.UUID(), nullable=False, schema="billing")
    op.drop_constraint("lesson_charge_prepaid_account_id_fkey", "lesson_charge", schema="billing", type_="foreignkey")
    op.drop_column("lesson_charge", "prepaid_account_id", schema="billing")
