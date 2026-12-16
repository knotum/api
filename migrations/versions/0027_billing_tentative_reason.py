"""allow the no-lesson reason tentative on billing.calendar_event

Revision ID: 0027_billing_tentative_reason
Revises: 0026_billing_sync_state
Create Date: 2026-12-16 00:00:00.000000

The import skips a tentative appointment (calendar-week spec, decision K; CW-1): ``ck_calendar_event_reason`` gains
``tentative``, nothing else changes. Nothing to backfill: the next import judges every occurrence again. A tentative
row keeps no ``title_name``, so ``ck_calendar_event_title_name`` is unaffected. The downgrade sets ``tentative`` to
``NULL`` - the reason of an occurrence the old rules give a lesson, which they judge again at the next import - and
restores the old check.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0027_billing_tentative_reason"
down_revision: str | None = "0026_billing_sync_state"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# `ck_calendar_event_reason` in `app/core/db/models/billing/calendar_event.py` before and as of this revision.
_REASONS_BEFORE = (
    "reason IN ('all_day', 'phone', 'first_meeting', 'no_title_pattern', 'duration', 'unmatched', 'ambiguous')"
)
_REASONS = (
    "reason IN ('all_day', 'tentative', 'phone', 'first_meeting', 'no_title_pattern', 'duration', 'unmatched',"
    " 'ambiguous')"
)


def upgrade() -> None:
    op.drop_constraint("ck_calendar_event_reason", "calendar_event", schema="billing", type_="check")
    op.create_check_constraint("ck_calendar_event_reason", "calendar_event", _REASONS, schema="billing")


def downgrade() -> None:
    op.execute(sa.text("UPDATE billing.calendar_event SET reason = NULL WHERE reason = 'tentative'"))
    op.drop_constraint("ck_calendar_event_reason", "calendar_event", schema="billing", type_="check")
    op.create_check_constraint("ck_calendar_event_reason", "calendar_event", _REASONS_BEFORE, schema="billing")
