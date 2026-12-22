"""Credit accounts and the lessons charged to them (billing spec, "Credit accounts", decisions O, S and U, PD12;
SFP-1a, SFP-1b).

A payer has at most one open account (``uq_prepaid_account_payer_open``), for every child it pays for; its window is
``[opened_on, closed_on)``, and a new account starts on or after the last ``closed_on``. A payer billed by hand has
none: this module refuses to open one, ``put_manual_payer`` to mark a payer with an open one. An account starts at
balance 0 (decision U): nothing is carried over from elsewhere. No column stores a balance (money rule 6): it is
summed in SQL from the account's active entries minus its active charges (``balance_cents``).

**Charging at the tick.** A lesson that ``route_lesson`` (``payers.py``) routes to ``prepaid`` is charged to the
account whose window routed it: every lesson write ends with ``settle_prepaid``, as every CRM write ends with
``saved``, and opening an account and ``settle_account`` charge the lessons in its window that have none. A charge on
an account is a ``LessonCharge`` with ``prepaid_account_id`` (``ck_lesson_charge_target``); it is never refused for
lack of credit (decision S). A correction voids and books anew (money rule 5): the minutes alone keep the frozen rate
(money rule 2), a new student, Berlin day or own rate - or a new tick after the old one was removed - resolves the
rate afresh, and a lesson no longer due a charge has its charge voided. A charge on an invoice is never touched here.

**A closed account's charges are frozen.** A charge on a closed account is treated like a charge on an issued
invoice: it is left as it is, and a write that would void, rebook or re-rate it is refused
(``PrepaidAccountClosedError``) - an account closes only at balance 0 (decision S), and a void would leave credit on it.

**The race with a close.** Every account a write would charge, or whose charge it would void or rebook, is read
``FOR KEY SHARE`` and checked again before anything is written: ``close_prepaid_account`` takes ``FOR UPDATE``, so the
write either commits before the close reads the balance, or waits for the close and finds the account closed - a tick
then charges nothing and the lesson routes to the invoice, a correction of a charge on it is refused. An adjustment and
its void hold the account the same way.

**A top-up's credit** (SFP-2b) is one ``topup`` entry per invoice (``uq_prepaid_entry_invoice_active``), posted once
sevDesk issued the top-up, with sevDesk's gross sum and invoice date (``post_topup_credit``, from a refresh);
``rebook_topup_credit`` voids it and posts the sum a person accepted (``accept-sevdesk-amount``), and
``void_topup_credit`` voids it when the top-up was cancelled. Each holds the account ``FOR KEY SHARE`` as a tick does.
A closed account takes no credit and gives none back: a refresh posts nothing and the top-up shows
``sevdesk_amount_differs``; a rebook or a void that would change its balance is ``PrepaidAccountClosedError``.
An entry is never deleted.

**The hint.** ``topup_pending`` - a top-up of the account still without its credit: ``pending``, ``created`` or
``unknown`` - and ``low_credit`` - an open account without a pending top-up whose balance is one hour or less at the
highest rate valid today among the children of its read (decision E, M11) - are SQL expressions the account read and its
filter both select, so they cannot disagree.

**Credit in hours** (SFP-2c, M20). ``hours_left`` is the balance at that same rate (``account_rate_cents``), in whole
quarter hours rounded down, so a balance never shows more hours than it pays - computed at the read, never stored; the
balance stays money (decision S). It is a count, not an amount: no amount is ever derived from it (money rule 3
concerns prices). A minus is a debt in euros and no hours follow from a rate of 0: both are ``None``. A closed account
is read like any other: it closed at balance 0.
"""

import uuid
from collections.abc import AsyncGenerator, Collection, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import ColumnElement, Select, and_, exists, func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db.integrity import violated_constraint
from app.core.db.models import (
    Invoice,
    InvoiceKind,
    InvoiceState,
    Lesson,
    LessonCharge,
    ManualPayer,
    PrepaidAccount,
    PrepaidEntry,
    PrepaidEntryKind,
    Rate,
    RateSource,
)
from app.core.db.models.billing.prepaid_account import UQ_PREPAID_ACCOUNT_PAYER_OPEN
from app.core.logging import get_logger
from app.core.unset import UNSET, Unset
from app.services.crm.errors import PartyNotFoundError
from app.services.crm.names import display_names
from app.services.crm.payers import paid_students, students_paid_by

from . import builder
from .berlin import berlin_day, berlin_midnight
from .charges import active_charge
from .errors import (
    InvoiceStateError,
    PayerBilledByHandError,
    PrepaidAccountAlreadyOpenError,
    PrepaidAccountChargedAheadError,
    PrepaidAccountClosedError,
    PrepaidAccountNotFoundError,
    PrepaidAccountNotSettledError,
    PrepaidAccountStartsBeforeLastCloseError,
    PrepaidAccountTopupOutstandingError,
    PrepaidEntryAlreadyVoidedError,
    PrepaidEntryNotFoundError,
    PrepaidEntryNotVoidableError,
)
from .locks import lock_payer_mode
from .money import QUARTER_HOURS_PER_HOUR, hours_text
from .payers import LessonRoute, route_lesson, route_marks
from .payment_state import credit_waits_expression
from .rates import as_billable, student_rates

CORRECTED_VOID_REASON = "corrected"
"""Why a charge on an account was voided and booked anew: its lesson changed (billing spec, "Corrections")."""
REMOVED_VOID_REASON = "removed"
"""Why a charge on an account was voided without a successor: its lesson is no longer due one - the tick removed,
``not_held``, ``billable`` switched off, or its route left the account."""
REBOOKED_VOID_REASON = "sevdesk_amount_accepted"
"""Why a top-up's credit was voided and booked anew: a person accepted the sum sevDesk shows now."""
TOPUP_CANCELLED_VOID_REASON = "cancelled"
"""Why a top-up's credit was voided: sevDesk holds the cancellation that negates the top-up."""
UNCREDITED_STATES = (InvoiceState.PENDING, InvoiceState.CREATED, InvoiceState.UNKNOWN)
"""The states of a top-up that carries no credit yet but may still: ``topup_pending``, and - beside
``credit_waits_expression`` - what refuses a close."""

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class Charging:
    """What a write that may charge a lesson to a credit account needs from its caller: the default rate
    ``resolve_rate`` falls back to (``BILLING__DEFAULT_RATE_CENTS_PER_HOUR``), and who acts, stored on the charge as
    in ``auth.auth_audit_log``."""

    default_cents_per_hour: int
    principal_type: str
    principal_id: str


def balance_cents() -> ColumnElement[int]:
    """The balance of the ``PrepaidAccount`` of the query, in cents: the sum of its active entries minus the sum of
    its active charges (money rule 6), each 0 without a row. The difference of the two subqueries itself, never wrapped
    in a ``select`` of its own: they would then sum the rows of every account."""
    credits = (
        select(func.coalesce(func.sum(PrepaidEntry.amount_cents), 0))
        .where(PrepaidEntry.prepaid_account_id == PrepaidAccount.id, PrepaidEntry.voided_at.is_(None))
        .scalar_subquery()
    )
    debits = (
        select(func.coalesce(func.sum(LessonCharge.amount_cents), 0))
        .where(LessonCharge.prepaid_account_id == PrepaidAccount.id, LessonCharge.voided_at.is_(None))
        .scalar_subquery()
    )
    return credits - debits


def topup_pending() -> ColumnElement[bool]:
    """Whether the ``PrepaidAccount`` of the query has a top-up that carries no credit yet: one in state ``pending``,
    ``created`` or ``unknown``."""
    return exists().where(
        Invoice.prepaid_account_id == PrepaidAccount.id,
        Invoice.kind == InvoiceKind.TOPUP,
        Invoice.state.in_(UNCREDITED_STATES),
    )


def account_rate_cents(today: date, default_cents_per_hour: int) -> ColumnElement[int]:
    """The rate of the ``PrepaidAccount`` of the query on the Berlin day ``today``, in cents per hour: the highest
    rate valid today among the students its read lists - each student's rate with the latest ``valid_from`` on or
    before ``today``, else the default (decision E, ``rate_on``); the default, too, for an account without students.
    The one basis of ``low_credit`` (M11) and ``hours_left`` (M20)."""
    paid = paid_students()
    rate_today = (
        select(Rate.cents_per_hour)
        .where(Rate.student_party_id == paid.c.student_id, Rate.valid_from <= today)
        .order_by(Rate.valid_from.desc())
        .limit(1)
        .scalar_subquery()
    )
    highest = (
        select(func.max(func.coalesce(rate_today, default_cents_per_hour)))
        .where(paid.c.payer_id == PrepaidAccount.payer_party_id)
        .scalar_subquery()
    )
    return func.coalesce(highest, default_cents_per_hour)


def low_credit(today: date, default_cents_per_hour: int) -> ColumnElement[bool]:
    """Whether the ``PrepaidAccount`` of the query is flagged ``low_credit`` on the Berlin day ``today`` (M11): open,
    without a pending top-up, and with a balance of one hour or less at its rate (``account_rate_cents``). No
    threshold is stored."""
    return and_(
        PrepaidAccount.closed_on.is_(None),
        ~topup_pending(),
        balance_cents() <= account_rate_cents(today, default_cents_per_hour),
    )


def hours_left(balance: int, cents_per_hour: int) -> str | None:
    """The balance at the rate in whole quarter hours, rounded down, as hours in an exact decimal string (M20): 4000
    cents at 4000 an hour are ``"1"``, 3999 are ``"0.75"``, 0 is ``"0"``; ``None`` for a negative balance and at a rate
    of 0."""
    if balance < 0 or cents_per_hour == 0:
        return None
    return hours_text(balance * QUARTER_HOURS_PER_HOUR // cents_per_hour)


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
    topup_pending: bool
    """A top-up of the account carries no credit yet (``topup_pending``)."""
    low_credit: bool
    """The hint of M11 (``low_credit``)."""
    hours_left: str | None
    """The balance in hours at the account's rate (``hours_left``, M20)."""


@dataclass(frozen=True, slots=True)
class Settlement:
    """A credit account and the lessons a write just charged to it."""

    account: PrepaidAccount
    charged_lesson_ids: tuple[uuid.UUID, ...]
    """By start, then id."""


async def open_prepaid_account(
    session: AsyncSession,
    payer_party_id: uuid.UUID,
    *,
    opened_on: date,
    charging: Charging,
    default_topup_cents: int | None = None,
    note: str | None = None,
) -> Settlement:
    """Open a credit account for the payer from the Berlin day ``opened_on``, at balance 0 (decision U), and charge
    the lessons in its window that have no charge (``settle_account``): they are reported.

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
    return await settle_account(session, account.id, charging=charging)


async def settle_account(session: AsyncSession, account_id: uuid.UUID, *, charging: Charging) -> Settlement:
    """Charge every lesson in the account's window that is due a charge and has none: billable, its stored payer the
    account's, its Berlin day on or after ``opened_on`` - what a tick would have charged (``settle_prepaid``). Such a
    lesson exists when the account was opened after the tick, or the payer was stored later. Idempotent: a second
    call charges nothing. A closed account routes nothing, so it charges nothing. An unknown id is
    ``PrepaidAccountNotFoundError``.

    The account is held ``FOR KEY SHARE`` first, the lessons ``FOR UPDATE`` in the order of their ids, as an invoice
    create locks them: a lesson write or a create in between waits, and none sees half of this."""
    account = await session.scalar(
        select(PrepaidAccount)
        .where(PrepaidAccount.id == account_id)
        .with_for_update(read=True, key_share=True)
        .execution_options(populate_existing=True)
    )
    if account is None:
        raise PrepaidAccountNotFoundError(f"No credit account with id {account_id}")
    if account.closed_on is not None:
        return Settlement(account, ())
    lessons = list(
        await session.scalars(
            select(Lesson)
            .where(_unsettled(account.payer_party_id, account.opened_on))
            .order_by(Lesson.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    charged = set(await _settle(session, lessons, charging=charging, reprice=False))
    in_order = sorted(
        (lesson for lesson in lessons if lesson.id in charged), key=lambda lesson: (lesson.starts_at, lesson.id)
    )
    return Settlement(account, tuple(lesson.id for lesson in in_order))


async def count_unsettled(session: AsyncSession, payer_party_id: uuid.UUID, *, opened_on: date) -> int:
    """How many lessons an account opened for the payer on ``opened_on`` would charge (``settle_account``), for a
    payer without an open account and with no close after that day."""
    count = await session.scalar(select(func.count()).select_from(Lesson).where(_unsettled(payer_party_id, opened_on)))
    return count or 0


def _unsettled(payer_party_id: uuid.UUID, opened_on: date) -> ColumnElement[bool]:
    """The billable lessons of the payer from the Berlin day ``opened_on`` without an active charge."""
    return and_(
        Lesson.payer_party_id == payer_party_id,
        Lesson.billable,
        Lesson.starts_at >= berlin_midnight(opened_on),
        ~active_charge(),
    )


async def settle_prepaid(session: AsyncSession, lesson: Lesson, *, charging: Charging, reprice: bool = False) -> None:
    """Bring the lesson's charge on a credit account in line with the lesson, as the last step of every lesson write
    (billing spec, "Charging at the tick"). The caller holds the lesson ``FOR UPDATE`` or created it.

    A billable lesson that ``route_lesson`` routes to ``prepaid`` is due a charge on the account whose window routed
    it, if that account is still open once held ``FOR KEY SHARE``; any other lesson is due none. A due lesson without a
    charge is charged at the rate ``resolve_rate`` gives now. A charge that differs from what is due is voided and
    booked anew: at its frozen rate when only the minutes or the account changed, at the rate resolved afresh when
    ``reprice`` - the write changed the student, the Berlin day or the own rate - or the student differs. A charge no
    longer due is voided. A lesson's charge on an invoice is left as it is: the writes refuse such a lesson first.
    A charge on a closed account is left as it is while the write left the lesson as the charge priced it, else the
    write is ``PrepaidAccountClosedError``. Ticking is never refused for lack of credit. Idempotent: called again, it
    changes nothing."""
    await _settle(session, [lesson], charging=charging, reprice=reprice)


async def _settle(
    session: AsyncSession, lessons: Sequence[Lesson], *, charging: Charging, reprice: bool
) -> list[uuid.UUID]:
    """``settle_prepaid`` for every lesson of ``lessons``, at a fixed number of statements; return the lessons it
    booked a charge for."""
    if not lessons:
        return []
    active = {
        charge.lesson_id: charge
        for charge in await session.scalars(
            select(LessonCharge)
            .where(LessonCharge.lesson_id.in_([lesson.id for lesson in lessons]), LessonCharge.voided_at.is_(None))
            .execution_options(populate_existing=True)
        )
    }
    marks = await route_marks(session, [lesson.payer_party_id for lesson in lessons if lesson.billable])
    due: dict[uuid.UUID, uuid.UUID] = {}
    for lesson in lessons:
        payer_id = lesson.payer_party_id
        if lesson.billable and payer_id is not None:
            if route_lesson(payer_id, berlin_day(lesson.starts_at), marks) is LessonRoute.PREPAID:
                due[lesson.id] = marks.prepaid[payer_id].account_id
    charged_to = {charge.prepaid_account_id for charge in active.values() if charge.prepaid_account_id is not None}
    held = await hold_accounts(session, set(due.values()) | charged_to)
    due = {lesson_id: account_id for lesson_id, account_id in due.items() if held[account_id].closed_on is None}
    rates = await student_rates(session, {lesson.student_party_id for lesson in lessons if lesson.id in due})

    voided: dict[str, list[uuid.UUID]] = {CORRECTED_VOID_REASON: [], REMOVED_VOID_REASON: []}
    booked: list[dict[str, object]] = []
    for lesson in lessons:
        charge = active.get(lesson.id)
        if charge is not None and charge.invoice_id is not None:
            continue
        if charge is not None and charge.prepaid_account_id is not None:
            charged_on = held[charge.prepaid_account_id]
            if charged_on.closed_on is not None:
                if _priced_as_charged(lesson, charge, charged_on, reprice=reprice):
                    continue
                raise PrepaidAccountClosedError(f"Lesson {lesson.id} is charged on a closed credit account")
        account_id = due.get(lesson.id)
        if account_id is None:
            if charge is not None:
                voided[REMOVED_VOID_REASON].append(charge.id)
            continue
        price = _charge_price(lesson, charge, rates, charging.default_cents_per_hour, reprice=reprice)
        values = {
            "lesson_id": lesson.id,
            "prepaid_account_id": account_id,
            "student_party_id": lesson.student_party_id,
            "minutes": lesson.minutes,
            "rate_cents_per_hour": price.rate.cents_per_hour,
            "rate_source": RateSource(price.rate.source.value),
            "amount_cents": price.amount_cents,
        }
        if charge is not None:
            if all(getattr(charge, name) == value for name, value in values.items()):
                continue
            voided[CORRECTED_VOID_REASON].append(charge.id)
        booked.append({
            "id": uuid.uuid4(),
            **values,
            # Nothing was sent: a debit has no position text (billing spec, "Tables").
            "description": "",
            "part_name": "",
            "principal_type": charging.principal_type,
            "principal_id": charging.principal_id,
        })

    for reason, charge_ids in voided.items():
        if charge_ids:
            await session.execute(
                update(LessonCharge)
                .where(LessonCharge.id.in_(charge_ids))
                .values(voided_at=func.now(), void_reason=reason)
                .execution_options(synchronize_session=False)
            )
    if not booked:
        return []
    # A charge another write committed meanwhile wins (`uq_lesson_charge_active`): this one does nothing.
    inserted = await session.scalars(
        insert(LessonCharge)
        .values(booked)
        .on_conflict_do_nothing(index_elements=[LessonCharge.lesson_id], index_where=LessonCharge.voided_at.is_(None))
        .returning(LessonCharge.lesson_id)
    )
    return list(inserted)


def _charge_price(
    lesson: Lesson,
    charge: LessonCharge | None,
    rates: Collection[builder.StudentRate],
    default_cents_per_hour: int,
    *,
    reprice: bool,
) -> builder.Price:
    """The price of the lesson after a write, given the active charge it had: the charge's frozen rate for the
    lesson's minutes (money rule 2), resolved afresh without a charge, on ``reprice`` and for another student."""
    if charge is None or reprice or charge.student_party_id != lesson.student_party_id:
        return builder.price(as_billable(lesson), rates, default_cents_per_hour)
    frozen = builder.ResolvedRate(charge.rate_cents_per_hour, builder.RateSource(charge.rate_source.value))
    return builder.price_at(frozen, lesson.minutes)


async def price_after_edit(
    session: AsyncSession, edited: Lesson, *, default_cents_per_hour: int, reprice: bool
) -> builder.Price:
    """The price ``settle_prepaid`` would leave the lesson at, for a quote: ``edited`` is the lesson as a write would
    make it, in no session. An edit of a charge on a closed account is ``PrepaidAccountClosedError``, as the write is.
    Reads only and locks nothing."""
    charge = await session.scalar(
        select(LessonCharge).where(LessonCharge.lesson_id == edited.id, LessonCharge.voided_at.is_(None))
    )
    if charge is not None and charge.prepaid_account_id is not None:
        account = await session.get_one(PrepaidAccount, charge.prepaid_account_id)
        held = _HeldAccount(account.payer_party_id, account.opened_on, account.closed_on)
        if held.closed_on is not None and not _priced_as_charged(edited, charge, held, reprice=reprice):
            raise PrepaidAccountClosedError(f"Lesson {edited.id} is charged on a closed credit account")
    rates = await student_rates(session, [edited.student_party_id])
    return _charge_price(edited, charge, rates, default_cents_per_hour, reprice=reprice)


@dataclass(frozen=True, slots=True)
class _HeldAccount:
    payer_party_id: uuid.UUID
    opened_on: date
    closed_on: date | None


async def hold_accounts(session: AsyncSession, account_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, _HeldAccount]:
    """Hold the accounts ``FOR KEY SHARE`` until the transaction ends, and return them as they are once held. A close
    holding one ``FOR UPDATE`` makes this wait; once it committed, the row is read again and shows its ``closed_on``.
    """
    if not account_ids:
        return {}
    rows = await session.execute(
        select(PrepaidAccount.id, PrepaidAccount.payer_party_id, PrepaidAccount.opened_on, PrepaidAccount.closed_on)
        .where(PrepaidAccount.id.in_(set(account_ids)))
        .with_for_update(read=True, key_share=True)
    )
    return {account_id: _HeldAccount(payer, opened_on, closed_on) for account_id, payer, opened_on, closed_on in rows}


def _priced_as_charged(lesson: Lesson, charge: LessonCharge, account: _HeldAccount, *, reprice: bool) -> bool:
    """Whether the write left the lesson as its charge on the (closed) account priced it: still billable, the
    account's payer, the same student and minutes, its Berlin day in the window, and nothing that re-prices it."""
    day = berlin_day(lesson.starts_at)
    return (
        lesson.billable
        and not reprice
        and lesson.payer_party_id == account.payer_party_id
        and lesson.student_party_id == charge.student_party_id
        and lesson.minutes == charge.minutes
        and account.opened_on <= day
        and (account.closed_on is None or day < account.closed_on)
    )


async def add_adjustment(
    session: AsyncSession,
    account_id: uuid.UUID,
    *,
    amount_cents: int,
    note: str,
    effective_on: date,
    principal_type: str,
    principal_id: str,
) -> PrepaidEntry:
    """Post an adjustment - a manual correction with a sign and its note (PD12) - to an open account.

    The account is held ``FOR KEY SHARE`` and checked, as a tick holds it: a close under way makes this wait, and a
    closed account is ``PrepaidAccountClosedError`` - it stays at balance 0 (decision S). An unknown id is
    ``PrepaidAccountNotFoundError``."""
    account = (await hold_accounts(session, [account_id])).get(account_id)
    if account is None:
        raise PrepaidAccountNotFoundError(f"No credit account with id {account_id}")
    if account.closed_on is not None:
        raise PrepaidAccountClosedError(f"Credit account {account_id} is closed")
    entry = PrepaidEntry(
        prepaid_account_id=account_id,
        kind=PrepaidEntryKind.ADJUSTMENT,
        amount_cents=amount_cents,
        effective_on=effective_on,
        note=note,
        principal_type=principal_type,
        principal_id=principal_id,
    )
    session.add(entry)
    await session.flush()
    await session.refresh(entry)
    return entry


async def void_adjustment(
    session: AsyncSession, account_id: uuid.UUID, entry_id: uuid.UUID, *, reason: str
) -> PrepaidEntry:
    """Void an adjustment of an open account; the row stays (PD12). Only an adjustment is voided here: a top-up's
    credit follows its invoice and a lesson's charge its lesson - the id of either, as the statement shows it, is
    ``PrepaidEntryNotVoidableError``; any other id is ``PrepaidEntryNotFoundError``.

    The account is held ``FOR KEY SHARE`` and the entry ``FOR UPDATE``: a close under way makes this wait, and two voids
    of one entry run one after the other - the second is ``PrepaidEntryAlreadyVoidedError``. On a closed account it is
    ``PrepaidAccountClosedError``."""
    account = (await hold_accounts(session, [account_id])).get(account_id)
    if account is None:
        raise PrepaidAccountNotFoundError(f"No credit account with id {account_id}")
    entry = await session.scalar(
        select(PrepaidEntry)
        .where(PrepaidEntry.id == entry_id, PrepaidEntry.prepaid_account_id == account_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if entry is None:
        charged = LessonCharge.id == entry_id, LessonCharge.prepaid_account_id == account_id
        charge = select(LessonCharge.id).where(*charged)
        if await session.scalar(select(charge.exists())):
            raise PrepaidEntryNotVoidableError(f"{entry_id} is a lesson's charge on credit account {account_id}")
        raise PrepaidEntryNotFoundError(f"No credit entry with id {entry_id} on credit account {account_id}")
    if entry.kind is not PrepaidEntryKind.ADJUSTMENT:
        raise PrepaidEntryNotVoidableError(f"Credit entry {entry_id} is a {entry.kind}")
    if entry.voided_at is not None:
        raise PrepaidEntryAlreadyVoidedError(f"Credit entry {entry_id} is voided already")
    if account.closed_on is not None:
        raise PrepaidAccountClosedError(f"Credit account {account_id} is closed")
    entry.voided_at = func.now()
    entry.void_reason = reason
    await session.flush()
    await session.refresh(entry)
    return entry


async def close_prepaid_account(session: AsyncSession, account_id: uuid.UUID, *, today: date) -> PrepaidAccount:
    """Close the account at balance 0 (decision S). An active charge on a lesson after the Berlin day ``today`` is
    ``PrepaidAccountChargedAheadError`` - asked first, since unticking that lesson changes the balance -, a top-up in
    one of ``UNCREDITED_STATES``, or an issued one whose credit waits for ``accept-sevdesk-amount``
    (``credit_waits_expression``), ``PrepaidAccountTopupOutstandingError`` - asked before the balance, which its credit
    changes -, a balance other than 0 ``PrepaidAccountNotSettledError``, and an unknown id
    ``PrepaidAccountNotFoundError``. Any other issued, cancelled, failed or discarded top-up never blocks. A
    closed account is answered as it is.

    ``closed_on`` is the first day after the window: ``today``, or ``opened_on`` if the account opens later, or
    tomorrow if a lesson of today is charged to it, so the window holds every lesson that counts on it, as
    ``_priced_as_charged`` reads it. An entry places no bound: it routes nothing. From the close on, the payer's
    lessons go to the invoice, those found later inside the window included: a closed account routes nothing
    (``prepaid_windows``).

    The account is taken ``FOR UPDATE`` first, and the last charged lesson, the top-ups and the balance are read in
    statements of their own after it: a write that holds the account ``FOR KEY SHARE`` - a tick, a correction, an
    adjustment or its void, a top-up's credit at issue - or ``FOR NO KEY UPDATE`` - a top-up's create - commits before
    the close reads them, or waits for it and finds the account closed. The credit commits with its top-up's
    ``issued``, or waits for ``accept-sevdesk-amount``, so the close reads one of the two. A scalar subquery inside the
    ``SELECT ... FOR UPDATE`` would read the snapshot from before the wait. Nothing here locks a lesson, so no tick
    deadlocks with it: the close settles nothing (``settle_account``) - a lesson still due a charge goes to the
    invoice."""
    account = await session.scalar(
        select(PrepaidAccount)
        .where(PrepaidAccount.id == account_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if account is None:
        raise PrepaidAccountNotFoundError(f"No credit account with id {account_id}")
    if account.closed_on is not None:
        return account
    last_start = await session.scalar(
        select(func.max(Lesson.starts_at))
        .join(LessonCharge, LessonCharge.lesson_id == Lesson.id)
        .where(LessonCharge.prepaid_account_id == account_id, LessonCharge.voided_at.is_(None))
    )
    last_day = None if last_start is None else berlin_day(last_start)
    if last_day is not None and last_day > today:
        raise PrepaidAccountChargedAheadError(f"Credit account {account_id} holds a charge after {today}")
    credit_waits = exists().where(Invoice.prepaid_account_id == PrepaidAccount.id, credit_waits_expression())
    if await session.scalar(select(topup_pending() | credit_waits).where(PrepaidAccount.id == account_id)):
        raise PrepaidAccountTopupOutstandingError(f"Credit account {account_id} has a top-up without its credit")
    balance = await session.scalar(select(balance_cents()).where(PrepaidAccount.id == account_id))
    if balance != 0:
        raise PrepaidAccountNotSettledError(f"Credit account {account_id} is not at balance 0")
    account.closed_on = max(today + timedelta(days=1) if last_day == today else today, account.opened_on)
    await session.flush()
    return account


async def update_prepaid_account(
    session: AsyncSession,
    account_id: uuid.UUID,
    *,
    default_topup_cents: int | None = None,
    note: str | None | Unset = UNSET,
) -> PrepaidAccount:
    """Change the given fields: ``None`` leaves the default top-up as it is, ``UNSET`` the note, whose ``None`` clears
    it. The window is not changed here: ``close_prepaid_account`` ends it."""
    account = await session.get(PrepaidAccount, account_id, with_for_update=True, populate_existing=True)
    if account is None:
        raise PrepaidAccountNotFoundError(f"No credit account with id {account_id}")
    if default_topup_cents is not None:
        account.default_topup_cents = default_topup_cents
    if note is not UNSET:
        account.note = note
    await session.flush()
    return account


async def prepaid_account_read(
    session: AsyncSession, account_id: uuid.UUID, *, now: datetime, default_cents_per_hour: int
) -> PrepaidAccountRead:
    """Read one credit account at ``now``; an unknown id is ``PrepaidAccountNotFoundError``."""
    row = (
        await session.execute(
            _read_columns(berlin_day(now), default_cents_per_hour)
            .where(PrepaidAccount.id == account_id)
            .execution_options(populate_existing=True)
        )
    ).one_or_none()
    if row is None:
        raise PrepaidAccountNotFoundError(f"No credit account with id {account_id}")
    return (await _reads(session, [row.tuple()]))[0]


async def list_prepaid_accounts(
    session: AsyncSession,
    *,
    limit: int,
    offset: int,
    now: datetime,
    default_cents_per_hour: int,
    payer_id: uuid.UUID | None = None,
    low_credit_only: bool | None = None,
) -> tuple[list[PrepaidAccountRead], int]:
    """Return one page of credit accounts read at ``now``, newest ``opened_on`` first, then by id - only the payer's,
    if given, and only those whose ``low_credit`` is ``low_credit_only``, if given - plus the size of the filtered set,
    at a fixed number of statements for any page. The filter selects the item's own expression."""
    today = berlin_day(now)
    filters = [] if payer_id is None else [PrepaidAccount.payer_party_id == payer_id]
    if low_credit_only is not None:
        flagged = low_credit(today, default_cents_per_hour)
        filters.append(flagged if low_credit_only else ~flagged)
    total = await session.scalar(select(func.count()).select_from(PrepaidAccount).where(*filters))
    rows = await session.execute(
        _read_columns(today, default_cents_per_hour)
        .where(*filters)
        .order_by(PrepaidAccount.opened_on.desc(), PrepaidAccount.id)
        .limit(limit)
        .offset(offset)
        .execution_options(populate_existing=True)
    )
    return await _reads(session, [row.tuple() for row in rows]), total or 0


type _ReadRow = tuple[PrepaidAccount, int, bool, bool, int]


def _read_columns(today: date, default_cents_per_hour: int) -> Select[PrepaidAccount, int, bool, bool, int]:
    return select(
        PrepaidAccount,
        balance_cents(),
        topup_pending(),
        low_credit(today, default_cents_per_hour),
        account_rate_cents(today, default_cents_per_hour),
    )


async def _reads(session: AsyncSession, rows: Sequence[_ReadRow]) -> list[PrepaidAccountRead]:
    """The reads of the accounts with their balances and flags: the payers' students and every name, in two
    statements."""
    payer_ids = {account.payer_party_id for account, *_ in rows}
    students = await students_paid_by(session, payer_ids)
    names = await display_names(session, payer_ids | {student for paid in students.values() for student in paid})

    def read(account: PrepaidAccount, balance: int, pending: bool, low: bool, rate: int) -> PrepaidAccountRead:
        listed = sorted(
            (AccountStudent(student, names[student]) for student in students[account.payer_party_id]),
            key=lambda student: (student.name, student.id),
        )
        payer_name = names[account.payer_party_id]
        return PrepaidAccountRead(account, payer_name, balance, tuple(listed), pending, low, hours_left(balance, rate))

    return [read(*row) for row in rows]


async def post_topup_credit(
    session: AsyncSession,
    invoice: Invoice,
    *,
    amount_cents: int,
    effective_on: date,
    principal_type: str,
    principal_id: str,
) -> bool:
    """Post the credit of a top-up sevDesk issued - ``amount_cents`` its gross sum, ``effective_on`` its invoice date
    - unless it has an active one: posted exactly once (``uq_prepaid_entry_invoice_active``), so a second refresh posts
    nothing. The caller holds the invoice ``FOR UPDATE``. The account is held ``FOR KEY SHARE``: a close under way makes
    this wait. A closed account, or a sum that is no credit - 0 or below -, posts nothing and warns; the top-up then
    shows ``sevdesk_amount_differs``. Return whether it posted."""
    assert invoice.kind is InvoiceKind.TOPUP and invoice.prepaid_account_id is not None
    if await _active_credit(session, invoice.id) is not None:
        return False
    account = (await hold_accounts(session, [invoice.prepaid_account_id]))[invoice.prepaid_account_id]
    if account.closed_on is not None:
        logger.warning("topup_credit_account_closed", invoice_id=str(invoice.id))
        return False
    if amount_cents <= 0:
        logger.warning("topup_credit_not_positive", invoice_id=str(invoice.id))
        return False
    # A credit another transaction committed meanwhile wins: this one does nothing.
    posted = await session.scalar(
        insert(PrepaidEntry)
        .values(
            id=uuid.uuid4(),
            prepaid_account_id=invoice.prepaid_account_id,
            kind=PrepaidEntryKind.TOPUP,
            amount_cents=amount_cents,
            effective_on=effective_on,
            invoice_id=invoice.id,
            principal_type=principal_type,
            principal_id=principal_id,
        )
        .on_conflict_do_nothing(index_elements=[PrepaidEntry.invoice_id], index_where=PrepaidEntry.voided_at.is_(None))
        .returning(PrepaidEntry.id)
    )
    if posted is not None:
        logger.info("topup_credit_posted", invoice_id=str(invoice.id))
    return posted is not None


async def rebook_topup_credit(
    session: AsyncSession,
    invoice: Invoice,
    *,
    amount_cents: int,
    effective_on: date,
    principal_type: str,
    principal_id: str,
) -> bool:
    """Make ``amount_cents`` - the gross sum a person's own read of sevDesk shows - the issued top-up's one active
    credit: an active credit of that sum changes nothing; another is voided (``REBOOKED_VOID_REASON``) and the sum
    posted, in one transaction. The caller holds the invoice ``FOR UPDATE``, so two rebooks run one after the other and
    leave one active credit. A closed account is ``PrepaidAccountClosedError`` and a sum of 0 or below
    ``InvoiceStateError``, both changing nothing. Return whether it rebooked."""
    assert invoice.kind is InvoiceKind.TOPUP and invoice.prepaid_account_id is not None
    active = await _active_credit(session, invoice.id)
    if active is not None and active.amount_cents == amount_cents:
        return False
    account = (await hold_accounts(session, [invoice.prepaid_account_id]))[invoice.prepaid_account_id]
    if account.closed_on is not None:
        raise PrepaidAccountClosedError(f"Credit account {invoice.prepaid_account_id} is closed")
    if amount_cents <= 0:
        raise InvoiceStateError("sevDesk's sum of the top-up is no credit")
    if active is not None:
        active.voided_at = func.now()
        active.void_reason = REBOOKED_VOID_REASON
        await session.flush()
    session.add(
        PrepaidEntry(
            prepaid_account_id=invoice.prepaid_account_id,
            kind=PrepaidEntryKind.TOPUP,
            amount_cents=amount_cents,
            effective_on=effective_on,
            invoice_id=invoice.id,
            principal_type=principal_type,
            principal_id=principal_id,
        )
    )
    await session.flush()
    logger.info("topup_credit_rebooked", invoice_id=str(invoice.id))
    return True


async def void_topup_credit(session: AsyncSession, invoice: Invoice) -> None:
    """Void the active credit of a top-up sevDesk holds cancelled (``TOPUP_CANCELLED_VOID_REASON``); the row stays.
    The caller holds the invoice ``FOR UPDATE``. Without an active credit nothing changes; on a closed account a void
    is ``PrepaidAccountClosedError``: it would leave the account off 0 (decision S)."""
    assert invoice.kind is InvoiceKind.TOPUP and invoice.prepaid_account_id is not None
    active = await _active_credit(session, invoice.id)
    if active is None:
        return
    account = (await hold_accounts(session, [invoice.prepaid_account_id]))[invoice.prepaid_account_id]
    if account.closed_on is not None:
        raise PrepaidAccountClosedError(f"Credit account {invoice.prepaid_account_id} is closed")
    active.voided_at = func.now()
    active.void_reason = TOPUP_CANCELLED_VOID_REASON
    await session.flush()


async def _active_credit(session: AsyncSession, invoice_id: uuid.UUID) -> PrepaidEntry | None:
    return await session.scalar(
        select(PrepaidEntry)
        .where(PrepaidEntry.invoice_id == invoice_id, PrepaidEntry.voided_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )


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
