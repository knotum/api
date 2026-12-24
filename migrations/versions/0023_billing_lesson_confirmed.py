"""add billing.lesson.confirmed_at

Revision ID: 0023_billing_lesson_confirmed
Revises: 0022_calendar_mailbox
Create Date: 2026-12-15 00:00:00.000000

When a person decided a lesson's outcome (billing spec, decision AA; SF2-4). The backfill stamps what a person must
have decided - every ``held`` and ``not_held`` lesson and every billable ``cancelled`` one - with the lesson's
``updated_at``, and leaves a ``cancelled`` lesson that is not billable unconfirmed: the import makes those from
``Abgesagt``, so it shows once in "not confirmed yet". A ``planned`` lesson stays unconfirmed.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0023_billing_lesson_confirmed"
down_revision: str | None = "0022_calendar_mailbox"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("lesson", sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True), schema="billing")
    op.execute(
        "UPDATE billing.lesson SET confirmed_at = updated_at"
        " WHERE status IN ('held', 'not_held') OR (status = 'cancelled' AND billable)"
    )


def downgrade() -> None:
    op.drop_column("lesson", "confirmed_at", schema="billing")
