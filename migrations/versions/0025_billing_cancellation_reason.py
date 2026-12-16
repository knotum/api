"""add the reason of a cancellation to billing.lesson

Revision ID: 0025_billing_cancellation_reason
Revises: 0024_billing_lesson_cancellation
Create Date: 2026-12-16 00:00:00.000000

Why a cancelled lesson was let go (billing spec, decision AC and M21; SF2-5b): a closed, optional
``cancellation_reason`` - never free text, never a health value - that ``ck_lesson_cancellation_reason`` allows only on
a ``cancelled`` lesson with the kind ``family`` or ``no_show``. Nothing to backfill. The downgrade drops the column and
its enum type.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0025_billing_cancellation_reason"
down_revision: str | None = "0024_billing_lesson_cancellation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_REASON = postgresql.ENUM(
    "emergency", "school", "other", name="cancellation_reason", schema="billing", create_type=False
)

# `CK_LESSON_CANCELLATION_REASON` in `app/core/db/models/billing/lesson.py` as of this revision.
_CK_LESSON_CANCELLATION_REASON = (
    "cancellation_reason IS NULL"
    " OR (status = 'cancelled' AND cancellation_kind IS NOT NULL AND cancellation_kind IN ('family', 'no_show'))"
)


def upgrade() -> None:
    op.execute(sa.text("CREATE TYPE billing.cancellation_reason AS ENUM ('emergency', 'school', 'other')"))
    op.add_column("lesson", sa.Column("cancellation_reason", _REASON, nullable=True), schema="billing")
    op.create_check_constraint(
        "ck_lesson_cancellation_reason", "lesson", _CK_LESSON_CANCELLATION_REASON, schema="billing"
    )


def downgrade() -> None:
    op.drop_constraint("ck_lesson_cancellation_reason", "lesson", schema="billing", type_="check")
    op.drop_column("lesson", "cancellation_reason", schema="billing")
    op.execute(sa.text("DROP TYPE billing.cancellation_reason"))
