"""Which sessions are live: neither revoked nor expired (user-authentication spec, decision L).

An access token is trusted without asking the database, so it outlives its session by up to its own lifetime. The
self-service is the one exception: ``require_password_login`` in ``dependencies.py`` asks ``is_live_session``, and its
writes ask again with the row locked (``app/services/auth/self_service.py``).
"""

import uuid
from datetime import datetime

from sqlalchemy import ColumnElement, and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db.models import UserSession


def live_sessions_of(user_id: uuid.UUID, *, now: datetime) -> ColumnElement[bool]:
    """The condition of the account's live sessions: neither revoked nor expired."""
    return and_(
        UserSession.user_account_id == user_id,
        UserSession.revoked_at.is_(None),
        UserSession.expires_at > now,
    )


async def is_live_session(session: AsyncSession, session_id: uuid.UUID, *, user_id: uuid.UUID, now: datetime) -> bool:
    """Whether ``session_id`` is a live session of the account, as the database says now."""
    found = await session.scalar(
        select(UserSession.id).where(live_sessions_of(user_id, now=now), UserSession.id == session_id)
    )
    return found is not None
