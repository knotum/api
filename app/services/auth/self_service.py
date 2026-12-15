"""A person's own account: changing their password, seeing and ending their own sessions (user-authentication
spec, "Self-service").

Every function acts on the account of the ``UserPrincipal`` it is given and on nothing else: a session of another
account is as unknown as one that does not exist (decision T).
"""

import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app.core.auth.config import AuthSettings
from app.core.auth.passwords import meets_password_policy
from app.core.auth.principal import PrincipalType, UserPrincipal
from app.core.auth.secrets import hash_secret_async, verify_secret_async
from app.core.db.models import UserAccount, UserAccountStatus, UserSession

from .accounts import count_failed_login, get_user_account, is_locked, lock_user_account
from .action_tokens import PASSWORD_PURPOSES, invalidate_action_tokens
from .audit import AuditEventType, write_auth_audit_log, write_user_account_audit_log
from .errors import InvalidCurrentPasswordError, UserAccountStateError, UserSessionNotFoundError, WeakPasswordError
from .sessions import SessionRevokedReason, live_session_conditions, revoke_session, revoke_sessions


async def change_own_password(
    session: AsyncSession,
    settings: AuthSettings,
    caller: UserPrincipal,
    *,
    current_password: str,
    new_password: str,
    now: datetime | None = None,
) -> InvalidCurrentPasswordError | None:
    """Replace the caller's password, proven by the current one; return the denial instead of raising it.

    A wrong current password counts towards the login's lock, and a locked account is refused without a
    verification - both one ``InvalidCurrentPasswordError`` (decision R), *returned* so that the counter and the
    audit entry commit (decision O). A change revokes every other live session of the account and invalidates its
    unused invitations and resets; the caller's own session stays.
    """
    now = now or datetime.now(UTC)
    if not meets_password_policy(new_password):
        raise WeakPasswordError("The password violates the policy")

    found = await get_user_account(session, caller.principal_id)
    checked_hash = _password_hash(found)
    if is_locked(found, now=now):
        return await _deny(session, caller, "account locked")

    # Verified before the row lock, as the login does: Argon2 is slow by design, and a lock held through it would
    # queue every other attempt on the account. The state under the lock decides. A refusal costs exactly one
    # verification on every path; the new password is hashed only once the change is certain, so the response time
    # of a refused guess never tells a right current password from a wrong one.
    verified = await verify_secret_async(current_password, checked_hash)
    account = await lock_user_account(session, caller.principal_id)
    if _password_hash(account) != checked_hash or is_locked(account, now=now):
        return await _deny(session, caller, "account changed during the password change")
    if not verified:
        count_failed_login(account, settings, now=now)
        return await _deny(session, caller, "wrong current password")

    account.password_hash = await hash_secret_async(new_password)
    account.failed_login_count = 0
    account.locked_until = None
    await write_user_account_audit_log(
        session, account.id, AuditEventType.PASSWORD_SET, "Changed the password", actor=caller
    )
    await invalidate_action_tokens(session, account.id, purposes=PASSWORD_PURPOSES)
    await revoke_sessions(
        session, account.id, reason=SessionRevokedReason.PASSWORD_CHANGE, actor=caller, keep=caller.session_id
    )
    return None


async def list_own_sessions(
    session: AsyncSession, caller: UserPrincipal, *, limit: int, offset: int, now: datetime | None = None
) -> tuple[list[UserSession], int]:
    """Return one page of the caller's live sessions, newest first, each with its client loaded, plus the total."""
    conditions = [
        UserSession.user_account_id == caller.principal_id,
        *live_session_conditions(now or datetime.now(UTC)),
    ]
    total = (await session.execute(select(func.count()).select_from(UserSession).where(*conditions))).scalar_one()
    sessions = await session.scalars(
        select(UserSession)
        .where(*conditions)
        .order_by(UserSession.created_at.desc(), UserSession.id.desc())
        .limit(limit)
        .offset(offset)
        .options(joinedload(UserSession.application_client))
    )
    return list(sessions), total


async def end_own_session(
    session: AsyncSession, caller: UserPrincipal, session_id: uuid.UUID, *, now: datetime | None = None
) -> None:
    """End one of the caller's live sessions as a logout; any other ``session_id`` is ``UserSessionNotFoundError``."""
    now = now or datetime.now(UTC)
    found = await session.scalar(
        select(UserSession)
        .where(
            UserSession.id == session_id,
            UserSession.user_account_id == caller.principal_id,
            *live_session_conditions(now),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if found is None:
        raise UserSessionNotFoundError(f"No live session {session_id} of user account {caller.principal_id}")

    await revoke_session(session, found, reason=SessionRevokedReason.LOGOUT, actor=caller, now=now)


def _password_hash(account: UserAccount) -> str:
    """The hash a password change checks against; a disabled account, or one without a password, changes none."""
    if account.status is UserAccountStatus.DISABLED:
        raise UserAccountStateError(f"User account {account.id} is disabled")
    if account.password_hash is None:
        raise UserAccountStateError(f"User account {account.id} has no password")

    return account.password_hash


async def _deny(session: AsyncSession, caller: UserPrincipal, why: str) -> InvalidCurrentPasswordError:
    """Record a refused password change against the caller's account and return its error."""
    await write_auth_audit_log(
        session,
        principal_type=PrincipalType.USER,
        principal_id=caller.principal_id,
        event_type=AuditEventType.PASSWORD_CHANGE_DENIED,
        success=False,
        detail=why,
    )
    return InvalidCurrentPasswordError(why)
