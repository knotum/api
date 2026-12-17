"""What a person does to their own account: change the password, list and end their sessions (user-authentication
spec, "Self-service", decisions R to U).

Every function takes the ``PasswordCaller`` the route's guard admitted - a person's token from a password login -
and acts on that person's account only. A wrong current password is *returned* as a ``PasswordChangeDenial``
instead of raised (decision O): it counts toward the login lockout and is audited, and raising would roll both back.
"""

import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app.core.auth.config import AuthSettings
from app.core.auth.passwords import meets_password_policy, verify_dummy_password
from app.core.auth.principal import PasswordCaller
from app.core.auth.secrets import hash_secret_async, verify_secret_async
from app.core.db.models import UserAccount, UserAccountStatus, UserSession

from .accounts import count_failed_login, get_user_account, is_login_locked, lock_user_account
from .action_tokens import PASSWORD_PURPOSES, invalidate_action_tokens
from .audit import AuditEventType, write_user_account_audit_log
from .errors import UserAccountStateError, UserSessionNotFoundError, WeakPasswordError
from .results import PasswordChangeDenial
from .sessions import SessionRevokedReason, live_sessions_of, revoke_session, revoke_sessions


async def change_password(
    session: AsyncSession,
    settings: AuthSettings,
    *,
    caller: PasswordCaller,
    current_password: str,
    new_password: str,
    now: datetime | None = None,
) -> PasswordChangeDenial | None:
    """Replace the caller's password; ``None`` once it is changed, a ``PasswordChangeDenial`` when the current
    password is refused.

    A wrong current password counts toward the login lockout exactly as a wrong login does; while the login is
    locked nothing is checked or counted. A change ends every other session of the account and its unused
    invitations and resets; the caller's own session stays.
    """
    now = now or datetime.now(UTC)
    if not meets_password_policy(new_password):
        raise WeakPasswordError("The new password violates the policy")

    # Read and verified without a lock, as the login does: a lock held through a refused attempt's Argon2 would hold
    # the account against every login meanwhile. The re-read under the lock decides.
    found = await get_user_account(session, caller.user_id)
    if found.status is UserAccountStatus.DISABLED:
        raise UserAccountStateError(f"User account {found.id} is disabled")
    if is_login_locked(found, now=now) or found.password_hash is None:
        await verify_dummy_password(current_password)
        return await _deny(session, caller, "the password login is locked or not set up")

    checked_hash = found.password_hash
    verified = await verify_secret_async(current_password, checked_hash)

    account = await lock_user_account(session, caller.user_id)
    if _changed_since(account, checked_hash, now=now):
        return await _deny(session, caller, "the account changed during the request")
    if not verified:
        count_failed_login(account, settings, now=now)
        return await _deny(session, caller, "wrong current password")

    # Hashed only now that the change is certain, under the lock: every refusal above costs exactly one verification,
    # whether the password was right or wrong, so its timing tells nothing (no extra guesses while concurrent
    # attempts race the lock). The lock is held for one Argon2 on a real change only.
    account.password_hash = await hash_secret_async(new_password)
    account.failed_login_count = 0
    account.locked_until = None
    await write_user_account_audit_log(
        session, account.id, AuditEventType.PASSWORD_SET, "Changed the password", actor=caller.principal
    )
    await revoke_sessions(
        session,
        account.id,
        reason=SessionRevokedReason.PASSWORD_CHANGE,
        actor=caller.principal,
        except_session_id=caller.session_id,
    )
    await invalidate_action_tokens(session, account.id, purposes=PASSWORD_PURPOSES)
    return None


async def list_own_sessions(
    session: AsyncSession, *, caller: PasswordCaller, limit: int, offset: int
) -> tuple[list[UserSession], int]:
    """Return one page of the live sessions of the caller's account, of every client, oldest first, and their total;
    each with the client that opened it."""
    condition = live_sessions_of(caller.user_id, now=datetime.now(UTC))
    total = await session.scalar(select(func.count()).select_from(UserSession).where(condition))
    statement = (
        select(UserSession)
        .where(condition)
        .options(joinedload(UserSession.application_client))
        .order_by(UserSession.created_at, UserSession.id)
        .limit(limit)
        .offset(offset)
    )
    return list(await session.scalars(statement)), total or 0


async def revoke_own_session(session: AsyncSession, *, caller: PasswordCaller, session_id: uuid.UUID) -> None:
    """End one live session of the caller's account - the current one included - as a logout by the person.

    Another person's session, an unknown ID and an ended session are one ``UserSessionNotFoundError``.
    """
    now = datetime.now(UTC)
    user_session = await session.scalar(
        select(UserSession)
        .where(live_sessions_of(caller.user_id, now=now), UserSession.id == session_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if user_session is None:
        raise UserSessionNotFoundError(f"No live session {session_id} of user account {caller.user_id}")

    await revoke_session(session, user_session, reason=SessionRevokedReason.LOGOUT, actor=caller.principal, now=now)


def _changed_since(account: UserAccount, checked_hash: str, *, now: datetime) -> bool:
    """Whether the locked account is no longer what the unlocked read verified against: disabled, locked by another
    attempt, or given another password meanwhile."""
    return (
        account.status is UserAccountStatus.DISABLED
        or is_login_locked(account, now=now)
        or account.password_hash != checked_hash
    )


async def _deny(session: AsyncSession, caller: PasswordCaller, why: str) -> PasswordChangeDenial:
    """Record a refused password change against the account and return the denial."""
    await write_user_account_audit_log(
        session,
        caller.user_id,
        AuditEventType.PASSWORD_CHANGE_DENIED,
        f"Refused a password change: {why}",
        actor=caller.principal,
        success=False,
    )
    return PasswordChangeDenial.INVALID_CURRENT_PASSWORD
