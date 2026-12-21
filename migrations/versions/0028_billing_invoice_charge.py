"""add billing.invoice and billing.lesson_charge

Revision ID: 0028_billing_invoice_charge
Revises: 0027_billing_tentative_reason
Create Date: 2026-12-16 00:00:00.000000

An invoice of one payer and the charges of its lessons (billing spec, decision O; SF5-3). A charge is the frozen
price of one lesson on an invoice position; ``uq_lesson_charge_active`` - a partial unique index over the charges not
voided - keeps one active charge per lesson, and a voided charge frees the lesson. Its minutes and rate hold rule G
by checks of their own. ``lesson_charge.lesson_id`` is
``RESTRICT``, so a lesson with charge history is never deleted (money rule 14); the party references are ``RESTRICT``
(PD9). Nothing to backfill: no lesson is charged yet. The downgrade drops both tables and both enum types.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0028_billing_invoice_charge"
down_revision: str | None = "0027_billing_tentative_reason"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INVOICE_STATE = postgresql.ENUM(
    "pending",
    "created",
    "failed",
    "unknown",
    "issued",
    "cancelled",
    "discarded",
    name="invoice_state",
    schema="billing",
    create_type=False,
)
_RATE_SOURCE = postgresql.ENUM("default", "student", "lesson", name="rate_source", schema="billing", create_type=False)


def upgrade() -> None:
    op.execute(
        sa.text(
            "CREATE TYPE billing.invoice_state AS ENUM "
            "('pending', 'created', 'failed', 'unknown', 'issued', 'cancelled', 'discarded')"
        )
    )
    op.execute(sa.text("CREATE TYPE billing.rate_source AS ENUM ('default', 'student', 'lesson')"))
    op.create_table(
        "invoice",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("payer_party_id", sa.UUID(), nullable=False),
        sa.Column("state", _INVOICE_STATE, nullable=False),
        sa.Column("sevdesk_contact_id", sa.Text(), nullable=False),
        sa.Column("invoice_date", sa.Date(), nullable=False),
        sa.Column("delivery_from", sa.Date(), nullable=False),
        sa.Column("delivery_until", sa.Date(), nullable=True),
        sa.Column("head_text", sa.Text(), nullable=False),
        sa.Column("foot_text", sa.Text(), nullable=False),
        sa.Column("total_cents", sa.Integer(), nullable=False),
        sa.Column("sevdesk_invoice_id", sa.Text(), nullable=True),
        sa.Column("sevdesk_number", sa.Text(), nullable=True),
        sa.Column("sevdesk_status", sa.Integer(), nullable=True),
        sa.Column("sevdesk_total_cents", sa.Integer(), nullable=True),
        sa.Column("drift", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("refreshed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("principal_type", sa.Text(), nullable=False),
        sa.Column("principal_id", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("total_cents >= 0", name="ck_invoice_total_cents"),
        sa.ForeignKeyConstraint(["payer_party_id"], ["core.party.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("sevdesk_invoice_id", name="uq_invoice_sevdesk_invoice_id"),
        schema="billing",
    )
    op.create_index("ix_invoice_payer_party_id", "invoice", ["payer_party_id"], unique=False, schema="billing")
    op.create_table(
        "lesson_charge",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("lesson_id", sa.UUID(), nullable=False),
        sa.Column("invoice_id", sa.UUID(), nullable=False),
        sa.Column("student_party_id", sa.UUID(), nullable=False),
        sa.Column("minutes", sa.Integer(), nullable=False),
        sa.Column("rate_cents_per_hour", sa.Integer(), nullable=False),
        sa.Column("rate_source", _RATE_SOURCE, nullable=False),
        sa.Column("amount_cents", sa.Integer(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("part_name", sa.Text(), nullable=False),
        sa.Column("principal_type", sa.Text(), nullable=False),
        sa.Column("principal_id", sa.Text(), nullable=False),
        sa.Column("voided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("void_reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("minutes % 15 = 0", name="ck_lesson_charge_quarter_hour_minutes"),
        sa.CheckConstraint("rate_cents_per_hour % 4 = 0", name="ck_lesson_charge_quarter_hour_cents"),
        sa.CheckConstraint("amount_cents >= 0", name="ck_lesson_charge_amount_cents"),
        sa.ForeignKeyConstraint(["lesson_id"], ["billing.lesson.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["invoice_id"], ["billing.invoice.id"]),
        sa.ForeignKeyConstraint(["student_party_id"], ["core.party.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        schema="billing",
    )
    op.create_index(
        "uq_lesson_charge_active",
        "lesson_charge",
        ["lesson_id"],
        unique=True,
        schema="billing",
        postgresql_where=sa.text("voided_at IS NULL"),
    )
    op.create_index("ix_lesson_charge_lesson_id", "lesson_charge", ["lesson_id"], unique=False, schema="billing")
    op.create_index("ix_lesson_charge_invoice_id", "lesson_charge", ["invoice_id"], unique=False, schema="billing")
    op.create_index(
        "ix_lesson_charge_student_party_id", "lesson_charge", ["student_party_id"], unique=False, schema="billing"
    )


def downgrade() -> None:
    op.drop_table("lesson_charge", schema="billing")
    op.drop_table("invoice", schema="billing")
    op.execute(sa.text("DROP TYPE billing.rate_source"))
    op.execute(sa.text("DROP TYPE billing.invoice_state"))
