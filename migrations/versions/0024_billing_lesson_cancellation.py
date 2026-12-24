"""add the cancellation details of billing.lesson

Revision ID: 0024_billing_lesson_cancellation
Revises: 0023_billing_lesson_confirmed
Create Date: 2026-12-15 00:00:00.000000

Who cancelled a lesson, when the cancellation reached the maintainer and through which channel (billing spec,
decision AC; SF2-5). ``ck_lesson_cancellation`` holds the table of "Cancellations": a kind only on a ``cancelled`` or
``not_held`` lesson, ``no_show`` only ``cancelled`` and without a time or a channel, ``maintainer`` only ``not_held``
and with a time; no time and no channel without a kind. No lesson carries details yet, so nothing is backfilled. The
downgrade drops the columns and both enum types.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0024_billing_lesson_cancellation"
down_revision: str | None = "0023_billing_lesson_confirmed"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_KIND = postgresql.ENUM(
    "family", "maintainer", "no_show", name="cancellation_kind", schema="billing", create_type=False
)
_CHANNEL = postgresql.ENUM(
    "whatsapp", "phone", "email", name="cancellation_channel", schema="billing", create_type=False
)

# `CK_LESSON_CANCELLATION` in `app/core/db/models/billing/lesson.py` as of this revision.
_CK_LESSON_CANCELLATION = (
    "(cancellation_kind IS NOT NULL OR (cancelled_at IS NULL AND cancellation_channel IS NULL))"
    " AND (cancellation_kind IS NULL"
    " OR (cancellation_kind = 'family' AND status IN ('cancelled', 'not_held'))"
    " OR (cancellation_kind = 'maintainer' AND status = 'not_held' AND cancelled_at IS NOT NULL)"
    " OR (cancellation_kind = 'no_show' AND status = 'cancelled' AND cancelled_at IS NULL"
    " AND cancellation_channel IS NULL))"
)


def upgrade() -> None:
    op.execute(sa.text("CREATE TYPE billing.cancellation_kind AS ENUM ('family', 'maintainer', 'no_show')"))
    op.execute(sa.text("CREATE TYPE billing.cancellation_channel AS ENUM ('whatsapp', 'phone', 'email')"))
    op.add_column("lesson", sa.Column("cancellation_kind", _KIND, nullable=True), schema="billing")
    op.add_column("lesson", sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True), schema="billing")
    op.add_column("lesson", sa.Column("cancellation_channel", _CHANNEL, nullable=True), schema="billing")
    op.create_check_constraint("ck_lesson_cancellation", "lesson", _CK_LESSON_CANCELLATION, schema="billing")


def downgrade() -> None:
    op.drop_constraint("ck_lesson_cancellation", "lesson", schema="billing", type_="check")
    op.drop_column("lesson", "cancellation_channel", schema="billing")
    op.drop_column("lesson", "cancelled_at", schema="billing")
    op.drop_column("lesson", "cancellation_kind", schema="billing")
    op.execute(sa.text("DROP TYPE billing.cancellation_channel"))
    op.execute(sa.text("DROP TYPE billing.cancellation_kind"))
