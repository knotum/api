"""What a person does to their own account: change the password, list and end their sessions (user-authentication
spec, "Self-service", decisions R to U).

Every function takes the ``PasswordCaller`` the route's guard admitted - a person's token from a password login -
and acts on that person's account only. The guard admits a live session only; a write asks again with the account's and
the session's rows locked, so a session that ended while the request ran writes nothing. A refusal is *returned* as a
``SelfServiceDenial`` instead of raised (decision O): a wrong current password counts toward the login lockout and is
audited, and raising would roll both back.
"""

import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app.core.auth.config import AuthSettings
from app.core.auth.live_sessions import live_sessions_of
from app.core.auth.passwords import meets_password_policy, verify_dummy_password
from app.core.auth.principal import PasswordCaller
from app.core.auth.secrets import hash_secret_async, verify_secret_async
from app.core.db.models import UserAccount, UserSession

from .accounts import count_failed_login, is_login_locked, lock_user_account
from .action_tokens import PASSWORD_PURPOSES, invalidate_action_tokens
from .audit import AuditEventType, write_user_account_audit_log
from .errors import UserAccountNotFoundError, UserSessionNotFoundError, WeakPasswordError
from .results import SelfServiceDenial
from .sessions import SessionRevokedReason, revoke_session, revoke_sessions


async def change_password(
    session: AsyncSession,
    settings: AuthSettings,
    *,
    caller: PasswordCaller,
    current_password: str,
    new_password: str,
) -> SelfServiceDenial | None:
    """Replace the caller's password; ``None`` once it is changed, a ``SelfServiceDenial`` when the current password is
    refused or the caller's session ended meanwhile.

    A wrong current password counts toward the login lockout exactly as a wrong login does; while the login is
    locked nothing is checked or counted. A change ends every other session of the account and its unused
    invitations and resets; the caller's own session stays.
    """
    now = datetime.now(UTC)
    if not meets_password_policy(new_password):
        raise WeakPasswordError("The new password violates the policy")

    # Read and verified without a lock, as the login does: a lock held through a refused attempt's Argon2 would hold
    # the account against every login meanwhile. The re-read under the lock decides.
    found = await session.get(UserAccount, caller.user_id, populate_existing=True)
    if found is None:
        return SelfServiceDenial.SESSION_ENDED
    if is_login_locked(found, now=now) or found.password_hash is None:
        await verify_dummy_password(current_password)
        return await _deny(session, caller, "the password login is locked or not set up")

    checked_hash = found.password_hash
    verified = await verify_secret_async(current_password, checked_hash)

    account = await _lock_account_of_live_session(session, caller)
    if account is None:
        # Whether the password was right or wrong: nothing is counted, and the answer tells nothing about it.
        return SelfServiceDenial.SESSION_ENDED
    if _changed_since(account, checked_hash, now=now):
        return await _deny(session, caller, "the account changed during the request")
    if not verified:
        count_failed_login(account, settings, now=now)
        return await _deny(session, caller, "wrong current password")

    # Hashed only now that the change is certain, under the lock: every refusal of the current password costs exactly
    # one verification, whether it was right or wrong, so its timing tells nothing (no extra guesses while concurrent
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


async def revoke_own_session(
    session: AsyncSession, *, caller: PasswordCaller, session_id: uuid.UUID
) -> SelfServiceDenial | None:
    """End one live session of the caller's account - the current one included - as a logout by the person; ``None``
    once it has ended, a ``SelfServiceDenial`` when the caller's own session ended first.

    Another person's session, an unknown ID and an ended session are one ``UserSessionNotFoundError``.
    """
    if await _lock_account_of_live_session(session, caller) is None:
        return SelfServiceDenial.SESSION_ENDED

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
    return None


async def _lock_account_of_live_session(session: AsyncSession, caller: PasswordCaller) -> UserAccount | None:
    """Lock the caller's account and session and return the account, or ``None`` when the session is no longer live.

    Whatever ended the session committed under one of the two locks: a password change, a reset, a disabling or an
    admin under the account's, a logout or a reused refresh token under the session's alone. The session's lock also
    makes a later logout wait for this write. Always the account first: no path waits for an account while it holds a
    session. The clock is read after the wait for the account, so an expiry meanwhile counts, too. An account deleted
    meanwhile took its sessions with it.
    """
    try:
        account = await lock_user_account(session, caller.user_id)
    except UserAccountNotFoundError:
        return None

    live = await session.scalar(
        select(UserSession.id)
        .where(live_sessions_of(caller.user_id, now=datetime.now(UTC)), UserSession.id == caller.session_id)
        .with_for_update()
    )
    return account if live is not None else None


def _changed_since(account: UserAccount, checked_hash: str, *, now: datetime) -> bool:
    """Whether the locked account is no longer what the unlocked read verified against: locked by another attempt or
    given another password meanwhile. Not disabled: disabling ends every session under the same lock."""
    return is_login_locked(account, now=now) or account.password_hash != checked_hash


async def _deny(session: AsyncSession, caller: PasswordCaller, why: str) -> SelfServiceDenial:
    """Record a refused password change against the account and return the denial."""
    await write_user_account_audit_log(
        session,
        caller.user_id,
        AuditEventType.PASSWORD_CHANGE_DENIED,
        f"Refused a password change: {why}",
        actor=caller.principal,
        success=False,
    )
    return SelfServiceDenial.INVALID_CURRENT_PASSWORD
