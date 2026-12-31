"""Top-up invoices: the preview and the create of an invoice that adds credit to a credit account (billing spec,
"Credit accounts", decisions O and T, M6, M28, PD2; SFP-2a).

A top-up is a normal invoice with one position per child and subject - the subject's part, the minutes as hours,
the child's rate on the draft's Berlin day, no date (``builder.build_topup``). Its positions bill no lesson: they are
frozen in ``billing.topup_position``, which reconcile and a draft's drift compare as they compare a lessons invoice's
charges (``invoice_actions.py``), and which the next top-up's proposal reads. A draft carries **no credit** and
changes no balance: credit counts once sevDesk issued the invoice, posted by its refresh (``post_topup_credit`` in
``prepaid.py``; SFP-2b).

- **The request.** ``positions``, one per child and subject: whole hours, quarter hours only in a remainder top-up
  whose total equals the account's minus exactly (M6); a total of at least 1 cent, with no upper bound (M28) beyond
  what the ``INTEGER`` columns hold. Anything else is ``TopupAmountOutOfRangeError``. A child outside the account
  read's ``students`` (``students_paid_by``) is ``MixedPayersError``.
- **The proposal.** Without ``positions`` the preview proposes the last top-up's - child, subject, minutes - priced
  at today's rates; before the first top-up none, with a total of 0 and no invoice. The last top-up is the account's
  newest that sevDesk may hold - neither ``failed`` nor ``discarded``; a ``cancelled`` one counts - and whose positions
  are all whole hours: a remainder top-up settled a minus once and is no composition to repeat (decided 2026-12-21).
  Without such a one there is none.
- **Blockers** are listed, never raised: a payer without a sevDesk contact, a subject without a part. Only a top-up
  without one reads sevDesk, for the parts' names (PD4), and is planned with its fingerprint (PD2).
- **The create** is SF6-1's (``invoice_create.py``): it holds the account ``FOR NO KEY UPDATE`` (``_hold_for_topup``),
  repeats the preview, compares the fingerprint, commits the ``pending`` invoice with its positions, sends
  ``saveInvoice`` once and stores the outcome in a second session. The fingerprint covers the number of the account's
  top-ups, in every state, and the newest of them, so one preview creates one top-up: a second create with it - after
  the first, or waiting for its lock - finds the first's row and is ``PreviewOutdatedError`` before any call. The lock
  serializes top-up creates of one account only: a tick, an adjustment and its void (``FOR KEY SHARE``) run beside
  it, and a close (``FOR UPDATE``) waits for it, or it finds the account closed.
- **A closed account** takes no top-up: ``PrepaidAccountClosedError``, as an adjustment.

No log line names a person, a contact, a sevDesk id or a sum.
"""

import uuid
from collections.abc import Collection, Mapping, Sequence
from contextlib import AsyncExitStack, nullcontext
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum

from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import Database
from app.core.db.models import Invoice, InvoiceKind, InvoiceState, PrepaidAccount, SevdeskContact, TopupPosition
from app.integrations.transport import PlannedRequest

from . import builder
from .berlin import berlin_day
from .errors import (
    InvoiceBlockedError,
    MixedPayersError,
    PrepaidAccountClosedError,
    PrepaidAccountNotFoundError,
    PreviewOutdatedError,
    TopupAmountOutOfRangeError,
)
from .invoice_create import invoice_draft, refuse_unsendable, save_draft, store_outcome
from .locks import hold_party
from .prepaid import prepaid_account_read
from .preview import fingerprint, first_names, read_parts
from .rates import student_rates
from .sevdesk import SevdeskConnect, translated
from .subject_parts import linked_parts

MINUTES_PER_HOUR = 60
MAX_CENTS = 2**31 - 1
"""The largest total the ``INTEGER`` columns hold (``invoice.total_cents``): a bound of the storage, not of the
business - M28 sets none."""
UNSENT_STATES = (InvoiceState.FAILED, InvoiceState.DISCARDED)
"""A top-up in these states is in no sevDesk: the proposal skips it."""


class TopupBlocker(StrEnum):
    """What stops a top-up from being created; reported all at once, in this order."""

    NO_SEVDESK_CONTACT = "no_sevdesk_contact"
    """The account's payer has no sevDesk contact (decision J)."""
    SUBJECT_WITHOUT_PART = "subject_without_part"
    """No sevDesk part is configured for a position's subject (PD4)."""


@dataclass(frozen=True, slots=True)
class TopupPreview:
    account_id: uuid.UUID
    payer_id: uuid.UUID
    payer_name: str
    sevdesk_contact_id: str | None
    """The payer's sevDesk contact, as the fingerprint covers it; ``None`` without one."""
    proposed: bool
    """The positions are the proposal: the request named none."""
    positions: tuple[builder.TopupRequest, ...]
    """What a create sends back, in the positions' order (``builder.topup_order``)."""
    student_names: Mapping[uuid.UUID, str]
    """The display name of each child of ``positions``."""
    total_cents: int
    """The positions priced at today's rates; 0 without positions."""
    default_topup_cents: int
    """The account's, shown beside the sum and never applied."""
    blockers: tuple[TopupBlocker, ...]
    invoice: builder.PlannedTopup | None
    """The planned top-up; ``None`` without positions or while a blocker is reported."""
    fingerprint: str | None


@dataclass(frozen=True, slots=True)
class PlannedTopupDraft:
    """What a top-up's create in ``dry_run`` answers (PD10): the planned top-up and the request it would have sent."""

    account_id: uuid.UUID
    payer_id: uuid.UUID
    invoice: builder.PlannedTopup
    fingerprint: str
    request: PlannedRequest


async def preview_topup(
    session: AsyncSession,
    connect: SevdeskConnect,
    account_id: uuid.UUID,
    positions: Sequence[builder.TopupRequest] | None,
    *,
    sevdesk_account_id: int | None,
    default_cents_per_hour: int,
    now: datetime,
) -> TopupPreview:
    """Preview the top-up of ``positions`` - or, with ``None``, of the proposal - on the account at ``now``; reads
    only. ``PrepaidAccountNotFoundError`` for an unknown account, ``PrepaidAccountClosedError`` for a closed one,
    then ``MixedPayersError`` and ``TopupAmountOutOfRangeError`` as the module says."""
    read = await prepaid_account_read(session, account_id, now=now, default_cents_per_hour=default_cents_per_hour)
    account = read.account
    if account.closed_on is not None:
        raise PrepaidAccountClosedError(f"Credit account {account_id} is closed")
    proposed = positions is None
    wanted = await last_topup(session, account_id) if positions is None else tuple(positions)
    students = {student.id: student.name for student in read.students}
    if outside := {position.student_id for position in wanted} - students.keys():
        raise MixedPayersError(f"{len(outside)} children are not paid for by the account's payer")

    children = {position.student_id for position in wanted}
    names = await first_names(session, children)
    ordered = tuple(sorted(wanted, key=lambda position: builder.topup_order(position, names)))
    rates = await student_rates(session, children)
    day = berlin_day(now)
    total = sum(builder.topup_price(position, rates, default_cents_per_hour, day).amount_cents for position in ordered)
    if ordered:
        _refuse_out_of_range(ordered, total, balance_cents=read.balance_cents)

    contact_id = await session.scalar(
        select(SevdeskContact.sevdesk_id).where(SevdeskContact.party_id == account.payer_party_id)
    )
    part_ids = await linked_parts(session, sevdesk_account_id)
    blockers = [TopupBlocker.NO_SEVDESK_CONTACT] if contact_id is None else []
    if any(position.subject not in part_ids for position in ordered):
        blockers.append(TopupBlocker.SUBJECT_WITHOUT_PART)
    preview = TopupPreview(
        account_id=account.id,
        payer_id=account.payer_party_id,
        payer_name=read.payer_name,
        sevdesk_contact_id=contact_id,
        proposed=proposed,
        positions=ordered,
        student_names={child: students[child] for child in children},
        total_cents=total,
        default_topup_cents=account.default_topup_cents,
        blockers=tuple(blockers),
        invoice=None,
        fingerprint=None,
    )
    if not ordered or blockers:
        return preview

    assert contact_id is not None
    parts = await read_parts(connect, {p.subject: part_ids[p.subject] for p in ordered}, event="topup_preview")
    planned = builder.build_topup(
        ordered,
        rates=rates,
        default_cents_per_hour=default_cents_per_hour,
        first_names=names,
        parts=parts,
        as_of=now,
    )
    topups = select(Invoice.id).where(Invoice.prepaid_account_id == account.id)
    count = await session.scalar(select(func.count()).select_from(topups.subquery()))
    newest = await session.scalar(topups.order_by(Invoice.created_at.desc(), Invoice.id.desc()).limit(1))
    digest = fingerprint(
        planned,
        payer_id=account.payer_party_id,
        sevdesk_contact_id=contact_id,
        prepaid_account_id=account.id,
        topup_count=count or 0,
        newest_topup_id=newest,
    )
    return replace(preview, invoice=planned, fingerprint=digest)


async def create_topup(
    database: Database,
    connect: SevdeskConnect,
    account_id: uuid.UUID,
    positions: Sequence[builder.TopupRequest],
    fingerprint: str,
    *,
    default_cents_per_hour: int,
    principal_type: str,
    principal_id: str,
    now: datetime,
) -> Invoice | PlannedTopupDraft:
    """Create the top-up draft of ``positions`` whose preview had ``fingerprint``; return the invoice as stored - in
    state ``created``, ``failed`` or ``unknown`` - or, in ``dry_run``, the ``PlannedTopupDraft``. No balance changes.

    Before anything is stored a refusal of the connection is ``sevdesk_refused`` and a failed read
    ``sevdesk_unavailable``; the preview's errors answer as there, a blocker is ``InvoiceBlockedError`` and another
    fingerprint ``PreviewOutdatedError``. Once the pending row is committed sevDesk's answer is stored as the invoice's
    state (``invoice_create.py``)."""
    async with AsyncExitStack() as stack:
        async with translated("topup_create"):
            client = await stack.enter_async_context(connect())
        refuse_unsendable(client, database)

        async with database.session() as session:
            if not await _hold_for_topup(session, account_id):
                raise PrepaidAccountNotFoundError(f"No credit account with id {account_id}")
            preview = await preview_topup(
                session,
                lambda: nullcontext(client),
                account_id,
                positions,
                sevdesk_account_id=client.account_id,
                default_cents_per_hour=default_cents_per_hour,
                now=now,
            )
            if preview.blockers:
                raise InvoiceBlockedError(f"the top-up's preview reports {len(preview.blockers)} blockers")
            if preview.fingerprint != fingerprint:
                raise PreviewOutdatedError("the fingerprint differs from the top-up's now")
            planned = preview.invoice
            assert planned is not None and preview.sevdesk_contact_id is not None and client.hour_unit_id is not None
            draft = invoice_draft(planned, contact_id=int(preview.sevdesk_contact_id), hour_unit_id=client.hour_unit_id)
            if client.plans_writes:
                async with translated("topup_create"):
                    request = await client.save_invoice(draft)
                assert isinstance(request, PlannedRequest)
                return PlannedTopupDraft(account_id, preview.payer_id, planned, fingerprint, request)
            invoice_id = await _store_pending(
                session, preview, planned, principal_type=principal_type, principal_id=principal_id
            )

        # Committed: the row and its positions exist before the request leaves (money rule 8).
        outcome = await save_draft(client, draft, invoice_id, total_cents=planned.total_cents)

    async with database.session() as session:
        return await store_outcome(session, invoice_id, outcome)


async def last_topup(session: AsyncSession, account_id: uuid.UUID) -> tuple[builder.TopupRequest, ...]:
    """The positions of the account's newest top-up that sevDesk may hold and that is no remainder top-up - every
    position in whole hours -, by creation, then id, as requested; none without such a one."""
    off_the_hour = exists().where(TopupPosition.invoice_id == Invoice.id, TopupPosition.minutes % MINUTES_PER_HOUR != 0)
    newest = (
        select(Invoice.id)
        .where(Invoice.prepaid_account_id == account_id, Invoice.state.not_in(UNSENT_STATES), ~off_the_hour)
        .order_by(Invoice.created_at.desc(), Invoice.id.desc())
        .limit(1)
        .scalar_subquery()
    )
    rows = await session.execute(
        select(TopupPosition.student_party_id, TopupPosition.subject, TopupPosition.minutes).where(
            TopupPosition.invoice_id == newest
        )
    )
    return tuple(builder.TopupRequest(student_id, subject, minutes) for student_id, subject, minutes in rows)


async def topup_positions(session: AsyncSession, invoice_ids: Collection[uuid.UUID]) -> list[TopupPosition]:
    """The positions of the top-ups ``invoice_ids``, each top-up's in the order they were sent
    (``builder.topup_order``)."""
    rows = list(await session.scalars(select(TopupPosition).where(TopupPosition.invoice_id.in_(set(invoice_ids)))))
    names = await first_names(session, {row.student_party_id for row in rows})

    def order(row: TopupPosition) -> tuple[str, tuple[str, str, str]]:
        position = builder.TopupRequest(row.student_party_id, row.subject, row.minutes)
        return str(row.invoice_id), builder.topup_order(position, names)

    return sorted(rows, key=order)


async def _hold_for_topup(session: AsyncSession, account_id: uuid.UUID) -> bool:
    """Lock the account ``FOR NO KEY UPDATE`` until the create's first session ends; return whether it exists.

    Two top-up creates of the account take it one after the other, so the second reads the first's committed pending
    row and its fingerprint differs. ``FOR KEY SHARE`` - a tick's, an adjustment's (``hold_accounts``), the insert's
    foreign key - does not conflict with it; the close's ``FOR UPDATE`` does and waits. The create locks the account,
    then each child ``FOR KEY SHARE`` (``hold_party``). The backfill takes parties first - ``put_relation`` holds payer
    and child ``FOR NO KEY UPDATE``, then ``open_prepaid_account`` waits for the accounts ``FOR UPDATE`` - but that
    party lock does not conflict with the create's ``FOR KEY SHARE``, so the two form no cycle."""
    # key_share=True renders FOR NO KEY UPDATE (see `hold_party`).
    held = await session.scalar(
        select(PrepaidAccount.id).where(PrepaidAccount.id == account_id).with_for_update(key_share=True)
    )
    return held is not None


def _refuse_out_of_range(positions: Sequence[builder.TopupRequest], total_cents: int, *, balance_cents: int) -> None:
    """A total of at least 1 cent that the columns hold; quarter hours only when the total is the account's minus
    exactly (M6)."""
    if not 1 <= total_cents <= MAX_CENTS:
        raise TopupAmountOutOfRangeError("a top-up's total is below 1 cent or beyond the columns")
    remainder = balance_cents < 0 and total_cents == -balance_cents
    if not remainder and any(position.minutes % MINUTES_PER_HOUR for position in positions):
        raise TopupAmountOutOfRangeError("a position leaves the whole hour outside a remainder top-up")


async def _store_pending(
    session: AsyncSession,
    preview: TopupPreview,
    planned: builder.PlannedTopup,
    *,
    principal_type: str,
    principal_id: str,
) -> uuid.UUID:
    """The top-up in state ``pending`` with its positions, frozen as planned; ``created_at`` is the database clock at
    the insert, as a lessons invoice's (``RECONCILE_GRACE``). No party lock: the payer is the held account's, under a
    ``RESTRICT`` key. Each child is held ``FOR KEY SHARE`` (``hold_party``), so a delete racing the create waits and
    then answers ``party_in_use``, or ran first and the create is ``MixedPayersError``."""
    assert preview.sevdesk_contact_id is not None
    for child in sorted({position.student_id for position in planned.positions}):
        if not await hold_party(session, child):
            raise MixedPayersError("a child of the top-up was deleted meanwhile")
    invoice = Invoice(
        id=uuid.uuid4(),
        payer_party_id=preview.payer_id,
        state=InvoiceState.PENDING,
        kind=InvoiceKind.TOPUP,
        prepaid_account_id=preview.account_id,
        sevdesk_contact_id=preview.sevdesk_contact_id,
        invoice_date=planned.invoice_date,
        delivery_from=planned.delivery_from,
        delivery_until=planned.delivery_until,
        head_text=planned.head_text,
        foot_text=planned.foot_text,
        total_cents=planned.total_cents,
        principal_type=principal_type,
        principal_id=principal_id,
        created_at=func.clock_timestamp(),
    )
    session.add(invoice)
    await session.flush()
    session.add_all(
        TopupPosition(
            invoice_id=invoice.id,
            student_party_id=position.student_id,
            subject=position.subject,
            part_name=position.part_name,
            minutes=position.minutes,
            rate_cents_per_hour=position.rate_cents_per_hour,
            amount_cents=position.amount_cents,
            description=position.description,
        )
        for position in planned.positions
    )
    await session.flush()
    return invoice.id
