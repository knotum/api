"""rename the bot's application client to knotum-bot

Revision ID: 0020_rename_bot_client
Revises: 0019_retire_geo
Create Date: 2026-12-02 00:00:00.000000

The bot's client keeps the ``client_id`` of its old name, ``skillbot``, and the display name ``SkillBot``. Both are
renamed in place to ``knotum-bot`` and ``knotum Bot``. A frozen snapshot: this revision imports no app code.

Only ``auth.application_client`` stores the ``client_id``: every foreign key into it (scope grants, secrets, sessions)
references the UUID ``id``, and audit rows and ``user_action_token.issued_by`` name the client by that ``id`` too, so
updating the one row in place carries every child with it. Audit ``detail`` texts already written are history and keep
the old name.

Upgrade: ``skillbot`` becomes ``knotum-bot``; its name becomes ``knotum Bot`` while it is still ``SkillBot``. One
``application_client.updated`` audit row records the rename. Without a ``skillbot`` row - a fresh or development
database - nothing happens. If a ``knotum-bot`` already exists next to ``skillbot``, the unique constraint on
``client_id`` fails the upgrade, and the whole migration rolls back.

Downgrade: the reverse, for exactly the client this revision renamed - found by its audit row, so a ``knotum-bot``
created on a fresh database stays as it is. The downgrade writes its own audit row.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0020_rename_bot_client"
down_revision: str | None = "0019_retire_geo"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_CLIENT_ID = "skillbot"
NEW_CLIENT_ID = "knotum-bot"
OLD_NAME = "SkillBot"
NEW_NAME = "knotum Bot"
RENAMED = f"Renamed application client {OLD_CLIENT_ID} to {NEW_CLIENT_ID}."
RENAMED_BACK = f"Renamed application client {NEW_CLIENT_ID} to {OLD_CLIENT_ID}."

RENAME = """
WITH renamed AS (
    UPDATE auth.application_client
    SET client_id = :new_client_id,
        name = CASE WHEN name = :old_name THEN :new_name ELSE name END,
        updated_at = now()
    WHERE client_id = :old_client_id
    RETURNING id
)
INSERT INTO auth.auth_audit_log (id, principal_type, principal_id, event_type, success, detail)
SELECT gen_random_uuid(), 'application', renamed.id::text, 'application_client.updated', true, CAST(:detail AS varchar)
FROM renamed
"""

# Only the client the upgrade renamed: its audit row names it.
RENAME_BACK = """
WITH renamed AS (
    UPDATE auth.application_client AS c
    SET client_id = :old_client_id,
        name = CASE WHEN c.name = :new_name THEN :old_name ELSE c.name END,
        updated_at = now()
    WHERE c.client_id = :new_client_id
      AND EXISTS (
          SELECT 1 FROM auth.auth_audit_log AS a
          WHERE a.principal_type = 'application' AND a.principal_id = c.id::text
            AND a.event_type = 'application_client.updated' AND a.detail = :renamed
      )
    RETURNING c.id
)
INSERT INTO auth.auth_audit_log (id, principal_type, principal_id, event_type, success, detail)
SELECT gen_random_uuid(), 'application', renamed.id::text, 'application_client.updated', true, CAST(:detail AS varchar)
FROM renamed
"""


def upgrade() -> None:
    op.execute(
        sa.text(RENAME).bindparams(
            old_client_id=OLD_CLIENT_ID,
            new_client_id=NEW_CLIENT_ID,
            old_name=OLD_NAME,
            new_name=NEW_NAME,
            detail=RENAMED,
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text(RENAME_BACK).bindparams(
            old_client_id=OLD_CLIENT_ID,
            new_client_id=NEW_CLIENT_ID,
            old_name=OLD_NAME,
            new_name=NEW_NAME,
            renamed=RENAMED,
            detail=RENAMED_BACK,
        )
    )
