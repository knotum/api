"""Credit accounts (billing spec, "Credit accounts", decisions S and U, PD12; SFP-1a).

A payer has at most one open account (``uq_prepaid_account_payer_open``), for every child it pays for; its window is
``[opened_on, closed_on)``, and a new account starts on or after the last ``closed_on``. A payer billed by hand has
none: this module refuses to open one, ``put_manual_payer`` to mark a payer with an open one. An account starts at
balance 0 (decision U): nothing is carried over from elsewhere. No column stores a balance (money rule 6): it is
summed in SQL from the account's active entries (``balance_cents``) - its active charges join with SFP-1b, which
brings the prepaid charge.

``prepaid_windows`` is what ``route_lesson`` (``payers.py``) reads: the window of each payer's *open* account. A
closed account routes nothing - after a close, lessons inside its window go to the invoice ("Closing") - so a
window here has no end.
"""

import uuid
from collections.abc import AsyncGenerator, Collection, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date

from sqlalchemy import ScalarSelect, exists, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db.integrity import violated_constraint
from app.core.db.models import ManualPayer, PrepaidAccount, PrepaidEntry
from app.core.db.models.billing.prepaid_account import UQ_PREPAID_ACCOUNT_PAYER_OPEN
from app.core.unset import UNSET, Unset
from app.services.crm.errors import PartyNotFoundError
from app.services.crm.names import display_names
from app.services.crm.payers import students_paid_by

from .errors import (
    PayerBilledByHandError,
    PrepaidAccountAlreadyOpenError,
    PrepaidAccountNotFoundError,
    PrepaidAccountStartsBeforeLastCloseError,
)
from .locks import lock_payer_mode


@dataclass(frozen=True, slots=True)
class PrepaidWindow:
    """The window of a payer's open credit account: from ``opened_on`` on, with no end while the account is open."""

    account_id: uuid.UUID
    opened_on: date

    def holds(self, day: date) -> bool:
        """Whether a lesson on the Berlin day ``day`` belongs to the account."""
        return self.opened_on <= day


async def prepaid_windows(
    session: AsyncSession, payer_party_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, PrepaidWindow]:
    """The window of each payer among ``payer_party_ids`` that has an open account, in one statement."""
    if not payer_party_ids:
        return {}
    found = await session.execute(
        select(PrepaidAccount.payer_party_id, PrepaidAccount.id, PrepaidAccount.opened_on).where(
            PrepaidAccount.payer_party_id.in_(set(payer_party_ids)), PrepaidAccount.closed_on.is_(None)
        )
    )
    return {payer_id: PrepaidWindow(account_id, opened_on) for payer_id, account_id, opened_on in found}


def balance_cents() -> ScalarSelect[int]:
    """The balance of the ``PrepaidAccount`` of the query, in cents: the sum of its active entries, 0 without one."""
    return (
        select(func.coalesce(func.sum(PrepaidEntry.amount_cents), 0))
        .where(PrepaidEntry.prepaid_account_id == PrepaidAccount.id, PrepaidEntry.voided_at.is_(None))
        .scalar_subquery()
    )


@dataclass(frozen=True, slots=True)
class AccountStudent:
    id: uuid.UUID
    name: str
    """The student's display name (decision AI)."""


@dataclass(frozen=True, slots=True)
class PrepaidAccountRead:
    """A credit account with what its read shows beside it."""

    account: PrepaidAccount
    payer_name: str
    balance_cents: int
    students: tuple[AccountStudent, ...]
    """Every student whose payer the CRM resolves to the account's payer now (``students_paid_by``), by name, then
    id: the children a top-up of the account accepts."""


async def open_prepaid_account(
    session: AsyncSession,
    payer_party_id: uuid.UUID,
    *,
    opened_on: date,
    default_topup_cents: int | None = None,
    note: str | None = None,
) -> PrepaidAccount:
    """Open a credit account for the payer from the Berlin day ``opened_on``, at balance 0 (decision U).

    Without ``default_topup_cents`` the column's default applies. A party that does not exist is
    ``PartyNotFoundError``; a payer billed by hand is ``PayerBilledByHandError``; ``opened_on`` before the day the
    payer's last account closed is ``PrepaidAccountStartsBeforeLastCloseError``; a payer with an open account
    ``PrepaidAccountAlreadyOpenError``.

    The first statement takes the table lock the insert would take anyway: ``billing-backfill --apply`` holds the
    accounts against writes and then locks its payers, so an open that locked the payer first could deadlock with it.
    Every caller that locks a party before it opens an account takes that lock first as well. The payer is locked
    against a racing mark (``lock_payer_mode``) before its mark is read. The payer's
    accounts are locked ``FOR UPDATE`` before the last close is read, so a close (SFP-1c) that commits in between
    cannot move it; the unique index decides whether another open account exists, so two opens racing for a payer
    without any cannot both pass.
    """
    await session.execute(text("LOCK TABLE billing.prepaid_account IN ROW EXCLUSIVE MODE"))
    if not await lock_payer_mode(session, payer_party_id):
        raise PartyNotFoundError(f"No party with id {payer_party_id}")
    if await session.scalar(select(exists().where(ManualPayer.party_id == payer_party_id))):
        raise PayerBilledByHandError(f"Party {payer_party_id} is marked as billed by hand")
    closes = await session.scalars(
        select(PrepaidAccount.closed_on).where(PrepaidAccount.payer_party_id == payer_party_id).with_for_update()
    )
    last_close = max((closed_on for closed_on in closes if closed_on is not None), default=None)
    if last_close is not None and opened_on < last_close:
        raise PrepaidAccountStartsBeforeLastCloseError(f"{opened_on} is before the last close {last_close}")

    fields = {} if default_topup_cents is None else {"default_topup_cents": default_topup_cents}
    account = PrepaidAccount(payer_party_id=payer_party_id, opened_on=opened_on, note=note, **fields)
    async with _one_open_account(session):
        session.add(account)
    return account


async def update_prepaid_account(
    session: AsyncSession,
    account_id: uuid.UUID,
    *,
    default_topup_cents: int | None = None,
    note: str | None | Unset = UNSET,
) -> PrepaidAccount:
    """Change the given fields: ``None`` leaves the default top-up as it is, ``UNSET`` the note, whose ``None`` clears
    it. The window is not changed here: a close is SFP-1c's."""
    account = await session.get(PrepaidAccount, account_id, with_for_update=True, populate_existing=True)
    if account is None:
        raise PrepaidAccountNotFoundError(f"No credit account with id {account_id}")
    if default_topup_cents is not None:
        account.default_topup_cents = default_topup_cents
    if note is not UNSET:
        account.note = note
    await session.flush()
    return account


async def prepaid_account_read(session: AsyncSession, account_id: uuid.UUID) -> PrepaidAccountRead:
    """Read one credit account; an unknown id is ``PrepaidAccountNotFoundError``."""
    row = (
        await session.execute(
            select(PrepaidAccount, balance_cents())
            .where(PrepaidAccount.id == account_id)
            .execution_options(populate_existing=True)
        )
    ).one_or_none()
    if row is None:
        raise PrepaidAccountNotFoundError(f"No credit account with id {account_id}")
    return (await _reads(session, [(row[0], row[1])]))[0]


async def list_prepaid_accounts(
    session: AsyncSession, *, limit: int, offset: int, payer_id: uuid.UUID | None = None
) -> tuple[list[PrepaidAccountRead], int]:
    """Return one page of credit accounts, newest ``opened_on`` first, then by id - only the payer's, if given - plus
    the size of the filtered set, at a fixed number of statements for any page."""
    filters = [] if payer_id is None else [PrepaidAccount.payer_party_id == payer_id]
    total = await session.scalar(select(func.count()).select_from(PrepaidAccount).where(*filters))
    rows = await session.execute(
        select(PrepaidAccount, balance_cents())
        .where(*filters)
        .order_by(PrepaidAccount.opened_on.desc(), PrepaidAccount.id)
        .limit(limit)
        .offset(offset)
        .execution_options(populate_existing=True)
    )
    return await _reads(session, [(account, balance) for account, balance in rows]), total or 0


async def _reads(session: AsyncSession, rows: Sequence[tuple[PrepaidAccount, int]]) -> list[PrepaidAccountRead]:
    """The reads of the accounts with their balances: the payers' students and every name, in two statements."""
    payer_ids = {account.payer_party_id for account, _ in rows}
    students = await students_paid_by(session, payer_ids)
    names = await display_names(session, payer_ids | {student for paid in students.values() for student in paid})

    def read(account: PrepaidAccount, balance: int) -> PrepaidAccountRead:
        listed = sorted(
            (AccountStudent(student, names[student]) for student in students[account.payer_party_id]),
            key=lambda student: (student.name, student.id),
        )
        return PrepaidAccountRead(account, names[account.payer_party_id], balance, tuple(listed))

    return [read(account, balance) for account, balance in rows]


@asynccontextmanager
async def _one_open_account(session: AsyncSession) -> AsyncGenerator[None]:
    """Write the account added inside the block in a SAVEPOINT and translate a ``uq_prepaid_account_payer_open``
    conflict into ``PrepaidAccountAlreadyOpenError``; any other violation is raised as it is."""
    try:
        async with session.begin_nested():
            yield
            await session.flush()
    except IntegrityError as exc:
        if violated_constraint(exc) != UQ_PREPAID_ACCOUNT_PAYER_OPEN:
            raise
        raise PrepaidAccountAlreadyOpenError(f"{UQ_PREPAID_ACCOUNT_PAYER_OPEN} violated") from exc
