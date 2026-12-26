"""The actions on a stored invoice: reconcile, refresh, discard, mark-cancelled and a top-up's accept-sevdesk-amount
(billing spec, "Invoice states", "Credit accounts", PD7, decision Q; money rules 4, 8 and 13; SF6-2, SFP-2b).

Each action locks its invoice row ``FOR UPDATE``, so two actions on one invoice - and the create's outcome, which
locks it too - run one after the other; it holds the lock while it reads sevDesk and decides in the request's one
transaction. No action locks a lesson: voiding a charge only frees one, and a create that waits for its lesson sees
the charge as long as the void is not committed. A charge is voided only on proof read from sevDesk, never on a click
alone and never because a read failed: a failed or incomplete read raises (``sevdesk_unavailable``) and changes
nothing.

- **Reconcile** resolves ``pending`` or ``unknown``. It reads the invoices of the contact frozen on the invoice whole -
  never the payer's current link - and keeps as candidates those of type ``RE`` that no invoice row names and that
  sevDesk created no earlier than ``CANDIDATE_LEAD`` before the pending row; one whose type or creation sevDesk does not
  report stays a candidate. A candidate matches when its ``sumGross`` and its ``sumNet`` are the invoice's total and its
  positions equal the charges - a top-up's ``topup_position`` rows - in quantity, price and description. Exactly one
  match: ``created``. No candidate at all: ``failed``, its charges voided. Anything else leaves the invoice as it is and
  answers the candidates (SF6-4). A ``pending`` row younger than ``RECONCILE_GRACE`` is refused
  (``invoice_reconcile_too_early``): its create may still be waiting for sevDesk. So is an ``unknown`` row younger than
  ``UNKNOWN_RECONCILE_GRACE``: its create gave up, but sevDesk may still be saving the draft, and a draft saved after a
  reconcile found none would stand behind a ``failed`` row.
- **Refresh** reads a draft's or an issued invoice's status, number, positions and sums, sets ``drift`` when the
  positions or a sum, gross or net, differ from the charges - a top-up's ``topup_position`` rows - and names the
  difference, and turns a draft whose status is 200 or more ``issued``. It stores the payment state sevDesk reports
  (``payment_state.py``) - or, when an issued invoice's read lacks it, nothing at all; a draft without one stores
  none. A ``404`` stores only ``sevdesk_missing``, which the next successful read clears; either moves
  ``refresh_attempted_at``. It never changes a charge (PD7) - the route and the scheduled refresh (``jobs.py``) alike.
  A top-up's refresh that turns it ``issued`` posts its credit, once (``post_topup_credit``; the scheduled refresh too,
  M23) - not for a cancelled original (``creditable``), and a sum that only a later refresh reads waits for
  ``accept-sevdesk-amount``. An issued top-up's refresh sets no ``drift``: what counts is its credit, not its
  positions, so ``sevdesk_amount_differs`` takes the place of ``drift`` (``amount_differs_expression``). A top-up draft
  keeps ``drift`` as any draft.
- **Discard** voids a draft's charges only after sevDesk answered ``404`` for it (Q17).
- **Mark-cancelled** voids an issued invoice's charges only when the frozen contact's complete invoice list holds one
  cancellation (``SR``) whose ``origin`` is the invoice and whose ``sumGross`` is the original's, as listed, negated
  (Q12). It is the one action that changes an issued invoice's charges (money rule 4) - and a top-up's credit, which
  it voids.
- **Accept-sevdesk-amount** rebooks an issued top-up's credit with the gross sum sevDesk shows. It reads first, holding
  no row lock while sevDesk answers (money rule 13), then locks the invoice, stores what it read as a refresh does and
  rebooks only with the sum that read shows (``rebook_topup_credit``); the same sum changes nothing. A cancelled
  original is refused, and so is a read that another one, stored while it waited, contradicts.

No log line names a person, a contact, a sevDesk id or a sum.
"""

import uuid
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db.integrity import violated_constraint
from app.core.db.models import Invoice, InvoiceKind, InvoiceState, LessonCharge, TopupPosition
from app.core.logging import get_logger
from app.integrations.sevdesk.invoices import INVOICE_TYPE, hours
from app.integrations.sevdesk.models import Invoice as SevdeskInvoice
from app.integrations.sevdesk.models import InvoicePosition
from app.integrations.transport import DEFAULT_TIMEOUT_SECONDS

from .charges import void_invoice_charges
from .errors import InvoiceNotFoundError, InvoiceReconcileTooEarlyError, InvoiceStateError
from .invoice_create import FAILED_VOID_REASON
from .payment_state import PaymentRead, creditable, payment_read
from .prepaid import post_topup_credit, rebook_topup_credit, void_topup_credit
from .sevdesk import SevdeskApi, SevdeskConnect, translated

CREATE_CALLS = 4
"""The sevDesk calls a create makes around its pending row - the preview's parts read, ``saveInvoice``, and the
read-back of the invoice and of its positions. An estimate, not a bound: the transport's timeout bounds each phase of
a request (connect, read, write, pool), not a whole call, and the parts read may take several pages."""
RECONCILE_GRACE = timedelta(seconds=DEFAULT_TIMEOUT_SECONDS * CREATE_CALLS) + timedelta(minutes=1)
"""How long a ``pending`` row is left to its create: the transport's timeout for each of its calls, plus one minute. The
row's ``created_at`` is the database clock at its insert, compared with the database clock."""
UNKNOWN_RECONCILE_GRACE = timedelta(minutes=15)
"""How long after its insert an ``unknown`` row is left to sevDesk, which may still save its draft."""
CANDIDATE_LEAD = timedelta(minutes=5)
"""How much earlier than its pending row sevDesk may have created a draft that a reconcile still considers."""
CANCELLATION_TYPE = "SR"
"""The type of a cancellation invoice (Q12)."""
ISSUED_STATUS = 200
"""sevDesk's status from which on an invoice is issued: 200 open, 750 partly paid, 1000 paid."""
DISCARDED_VOID_REASON = "discarded"
"""Why a discarded draft's charges were voided: sevDesk answered that the draft is gone."""
CANCELLED_VOID_REASON = "cancelled"
"""Why a cancelled invoice's charges were voided: sevDesk holds the cancellation that negates it."""
_UNIQUE_SEVDESK_ID = "uq_invoice_sevdesk_invoice_id"

logger = get_logger(__name__)

type _Position = tuple[Decimal, int | None, str]
"""A position as reconcile and refresh compare it: quantity in hours, price in cents per hour, description."""


class InvoiceDifference(StrEnum):
    """What a refresh found to differ from the invoice as the knotum API sent it (``drift``)."""

    SUM = "sum"
    """sevDesk's ``sumGross`` or ``sumNet`` is not the invoice's total, or its positions' gross sums do not add up to
    it."""
    POSITIONS = "positions"
    """sevDesk's positions differ from the charges in number, quantity, price or description."""


@dataclass(frozen=True, slots=True)
class Candidate:
    """A draft a reconcile considered, as sevDesk lists it: its id, number, ``sumGross`` and creation."""

    sevdesk_invoice_id: str
    sevdesk_number: str | None
    sevdesk_total_cents: int | None
    sevdesk_created_at: datetime | None


@dataclass(frozen=True, slots=True)
class Reconciled:
    """A reconciled invoice and, while it stays undecided, the candidates it found; empty once it is decided."""

    invoice: Invoice
    candidates: tuple[Candidate, ...]


@dataclass(frozen=True, slots=True)
class Refreshed:
    """A refreshed invoice and what its read found to differ from what was sent - empty exactly when ``drift`` is off -
    or, when sevDesk answered ``404``, ``missing`` with nothing read: the invoice keeps what the last read stored.
    ``refresh_invoice`` raises no error for a ``404`` (SF6-5), so a caller that acts on the read - the send's refresh
    before it commits ``pending`` (SF6-8, M22) - checks ``missing`` and stops on it."""

    invoice: Invoice
    differences: tuple[InvoiceDifference, ...]
    missing: bool = False


async def reconcile_invoice(session: AsyncSession, connect: SevdeskConnect, invoice_id: uuid.UUID) -> Reconciled:
    """Resolve a ``pending`` or ``unknown`` invoice from the frozen contact's complete invoice list, as the module
    says; return it as stored, with the candidates when it stays undecided. ``invoice_state`` for any other state,
    ``invoice_reconcile_too_early`` inside the state's grace; a two-reconcile race for one draft is ``invoice_state``
    too."""
    invoice = await _locked(session, invoice_id)
    if invoice.state not in {InvoiceState.PENDING, InvoiceState.UNKNOWN}:
        raise InvoiceStateError(f"only a pending or unknown invoice is reconciled, not a {invoice.state} one")
    database_now = await session.scalar(select(func.now()))
    assert database_now is not None
    grace = RECONCILE_GRACE if invoice.state is InvoiceState.PENDING else UNKNOWN_RECONCILE_GRACE
    if database_now - invoice.created_at < grace:
        raise InvoiceReconcileTooEarlyError(f"a {invoice.state} invoice is reconciled {grace} after its insert")
    charged = await _sent_positions(session, invoice)

    async with translated("invoice_reconcile"), connect() as client:
        listed = await client.contact_invoices(int(invoice.sevdesk_contact_id))
        candidates = await _candidates(session, listed, since=invoice.created_at - CANDIDATE_LEAD)
        matches = [
            candidate for candidate in candidates if await _matches(client, candidate, invoice.total_cents, charged)
        ]

    undecided: tuple[Candidate, ...] = ()
    if len(matches) == 1:
        [match] = matches
        try:
            async with session.begin_nested():
                invoice.state = InvoiceState.CREATED
                invoice.sevdesk_invoice_id = str(match.id)
                invoice.sevdesk_number = match.invoice_number
                invoice.sevdesk_status = match.status
                invoice.sevdesk_total_cents = match.sum_gross_cents
                invoice.drift = False
                invoice.refreshed_at = datetime.now(UTC)
                await session.flush()
        except IntegrityError as exc:
            if violated_constraint(exc) != _UNIQUE_SEVDESK_ID:
                raise
            raise InvoiceStateError("another invoice holds the draft") from None
    elif not candidates:
        invoice.state = InvoiceState.FAILED
        await void_invoice_charges(session, invoice.id, FAILED_VOID_REASON)
    else:
        logger.warning(
            "invoice_reconcile_undecided", invoice_id=str(invoice.id), candidates=len(candidates), matches=len(matches)
        )
        undecided = tuple(
            Candidate(str(item.id), item.invoice_number, item.sum_gross_cents, item.created) for item in candidates
        )
    logger.info("invoice_reconciled", invoice_id=str(invoice.id), state=invoice.state.value)
    return Reconciled(await _stored(session, invoice), undecided)


async def refresh_invoice(
    session: AsyncSession,
    connect: SevdeskConnect,
    invoice_id: uuid.UUID,
    *,
    now: datetime,
    principal_type: str,
    principal_id: str,
) -> Refreshed:
    """Read a ``created`` or ``issued`` invoice from sevDesk at ``now`` and store what it reports, its payment state
    included, as the module says; return it with its differences - or, when sevDesk answers ``404``, flagged
    ``sevdesk_missing`` with nothing else changed. ``invoice_state`` for an invoice without a sevDesk draft,
    ``sevdesk_unavailable`` for a read that fails or lacks its payment state - each storing nothing; no charge changes,
    whatever sevDesk answers. A top-up's credit is posted once, by the refresh that first reads it issued, by the
    principal given."""
    invoice = await _locked(session, invoice_id)
    if invoice.state not in {InvoiceState.CREATED, InvoiceState.ISSUED} or invoice.sevdesk_invoice_id is None:
        raise InvoiceStateError(f"only a created or issued invoice is refreshed, not a {invoice.state} one")
    charged = await _sent_positions(session, invoice)
    was_draft = invoice.state is InvoiceState.CREATED

    async with translated("invoice_refresh"), connect() as client:
        read = await client.get_invoice(int(invoice.sevdesk_invoice_id))
        positions = [] if read is None else await client.invoice_positions(read.id)

    invoice.refresh_attempted_at = now
    if read is None:
        # A draft deleted in sevDesk, or an issued invoice gone there: a person decides (discard or mark-cancelled).
        invoice.sevdesk_missing = True
        logger.warning("invoice_refresh_missing", invoice_id=str(invoice.id))
        return Refreshed(await _stored(session, invoice), (), missing=True)

    payment = payment_read(read)
    differences = _store_read(invoice, read, positions, charged, payment, now=now)
    if was_draft and _issued_topup(invoice) and creditable(read.status, read.paid_amount_cents):
        # Only the read that first shows it issued: a later sum is a changed one, which a person accepts.
        assert payment is not None
        await post_topup_credit(
            session,
            invoice,
            amount_cents=payment.gross_cents,
            effective_on=payment.invoice_on,
            principal_type=principal_type,
            principal_id=principal_id,
        )
    if differences:
        logger.warning("invoice_refresh_drift", invoice_id=str(invoice.id), differences=[d.value for d in differences])
    return Refreshed(await _stored(session, invoice), differences)


async def accept_sevdesk_amount(
    session: AsyncSession,
    connect: SevdeskConnect,
    invoice_id: uuid.UUID,
    *,
    now: datetime,
    principal_type: str,
    principal_id: str,
) -> Invoice:
    """Rebook an issued top-up's credit with the gross sum sevDesk shows now (``accept-sevdesk-amount``).

    sevDesk is read first - the invoice and its positions, as a refresh reads them - while no row is locked; then the
    invoice is locked, what was read is stored as a refresh stores it, and ``rebook_topup_credit`` books the sum that
    read shows, if it differs from the active credit. An invoice that is no issued top-up - before the read or once
    locked - and one sevDesk does not know or reports as no longer issued or cancelled are ``invoice_state``, and so is
    a read that another one, stored before the lock, contradicts; one that agrees stays stored. A read that
    fails or does not parse is ``sevdesk_unavailable`` (``sevdesk_refused`` for a refusal); a closed account is
    ``prepaid_account_closed``. Each changes nothing."""
    invoice = await session.get(Invoice, invoice_id)
    if invoice is None:
        raise InvoiceNotFoundError(f"Invoice {invoice_id} not found")
    if not _issued_topup(invoice) or invoice.sevdesk_invoice_id is None:
        raise InvoiceStateError("only an issued top-up's sum is accepted")
    sevdesk_invoice_id = int(invoice.sevdesk_invoice_id)
    refreshed_before, attempted_before = invoice.refreshed_at, invoice.refresh_attempted_at

    async with translated("invoice_accept_amount"), connect() as client:
        read = await client.get_invoice(sevdesk_invoice_id)
        positions = [] if read is None else await client.invoice_positions(read.id)
    if read is None or not creditable(read.status, read.paid_amount_cents):
        raise InvoiceStateError("sevDesk holds no issued top-up for the invoice")
    payment = payment_read(read)
    assert payment is not None

    # Only now, after the read, the row lock: no lock waits on sevDesk.
    invoice = await _locked(session, invoice_id, again=True)
    if not _issued_topup(invoice):
        raise InvoiceStateError("only an issued top-up's sum is accepted")
    if invoice.sevdesk_missing and invoice.refresh_attempted_at != attempted_before:
        raise InvoiceStateError("another read stored meanwhile found no such invoice in sevDesk")
    if invoice.refreshed_at == refreshed_before:
        charged = await _sent_positions(session, invoice)
        invoice.refresh_attempted_at = now
        _store_read(invoice, read, positions, charged, payment, now=now)
    elif invoice.sevdesk_gross_cents != payment.gross_cents or not creditable(
        invoice.sevdesk_status, invoice.sevdesk_paid_cents
    ):
        # Which of the two is older is unknown, so neither replaces the other: the caller reads again.
        raise InvoiceStateError("another read stored meanwhile contradicts this one")
    await rebook_topup_credit(
        session,
        invoice,
        amount_cents=payment.gross_cents,
        effective_on=payment.invoice_on,
        principal_type=principal_type,
        principal_id=principal_id,
    )
    logger.info("invoice_sevdesk_amount_accepted", invoice_id=str(invoice.id))
    return await _stored(session, invoice)


def _store_read(
    invoice: Invoice,
    read: SevdeskInvoice,
    positions: list[InvoicePosition],
    charged: Counter[_Position],
    payment: PaymentRead | None,
    *,
    now: datetime,
) -> tuple[InvoiceDifference, ...]:
    """Store a successful read on the invoice - status, number, sums, payment state, ``drift`` - turn a draft sevDesk
    reports issued ``issued``, and return the differences ``drift`` stands for. An issued top-up has none: its credit
    counts, not its positions (``sevdesk_amount_differs``)."""
    invoice.sevdesk_status = read.status
    invoice.sevdesk_number = read.invoice_number
    invoice.sevdesk_total_cents = read.sum_gross_cents
    invoice.sevdesk_paid_cents = None if payment is None else payment.paid_cents
    invoice.sevdesk_gross_cents = None if payment is None else payment.gross_cents
    invoice.sevdesk_pay_date = None if payment is None else payment.paid_on
    invoice.due_on = None if payment is None else payment.due_on
    invoice.sevdesk_sent_at = None if payment is None else payment.sent_at
    invoice.sevdesk_missing = False
    invoice.refreshed_at = now
    if invoice.state is InvoiceState.CREATED and read.status >= ISSUED_STATUS:
        invoice.state = InvoiceState.ISSUED
    differences = () if _issued_topup(invoice) else _differences(read, positions, invoice.total_cents, charged)
    invoice.drift = bool(differences)
    return differences


def _issued_topup(invoice: Invoice) -> bool:
    return invoice.kind is InvoiceKind.TOPUP and invoice.state is InvoiceState.ISSUED


async def discard_invoice(session: AsyncSession, connect: SevdeskConnect, invoice_id: uuid.UUID) -> Invoice:
    """Discard a draft the maintainer deleted in sevDesk: ``discarded``, its charges voided - only after sevDesk
    answered ``404`` for it. Anything but a draft is ``invoice_state`` before sevDesk is read; so is a draft that still
    exists."""
    invoice = await _locked(session, invoice_id)
    if invoice.state is not InvoiceState.CREATED or invoice.sevdesk_invoice_id is None:
        raise InvoiceStateError(f"only a draft is discarded, not a {invoice.state} invoice")

    async with translated("invoice_discard"), connect() as client:
        if await client.get_invoice(int(invoice.sevdesk_invoice_id)) is not None:
            raise InvoiceStateError("the draft still exists in sevDesk")

    invoice.state = InvoiceState.DISCARDED
    await void_invoice_charges(session, invoice.id, DISCARDED_VOID_REASON)
    logger.info("invoice_discarded", invoice_id=str(invoice.id))
    return await _stored(session, invoice)


async def mark_invoice_cancelled(session: AsyncSession, connect: SevdeskConnect, invoice_id: uuid.UUID) -> Invoice:
    """Record the cancellation of an issued invoice: ``cancelled``, its charges - a top-up's credit - voided, only when
    the frozen contact's complete invoice list holds exactly one ``SR`` whose ``origin`` is the invoice, and its
    ``sumGross`` negates the original's exactly. Anything else, a partial cancellation included, is ``invoice_state``; a
    top-up's credit on a closed account is ``prepaid_account_closed``."""
    invoice = await _locked(session, invoice_id)
    if invoice.state is not InvoiceState.ISSUED or invoice.sevdesk_invoice_id is None:
        raise InvoiceStateError(f"only an issued invoice is marked cancelled, not a {invoice.state} one")

    async with translated("invoice_mark_cancelled"), connect() as client:
        listed = await client.contact_invoices(int(invoice.sevdesk_contact_id))

    if not _cancelled_exactly(invoice.sevdesk_invoice_id, listed):
        raise InvoiceStateError("sevDesk holds no one cancellation that negates the invoice exactly")
    if invoice.kind is InvoiceKind.TOPUP:
        await void_topup_credit(session, invoice)
    invoice.state = InvoiceState.CANCELLED
    await void_invoice_charges(session, invoice.id, CANCELLED_VOID_REASON)
    logger.info("invoice_marked_cancelled", invoice_id=str(invoice.id))
    return await _stored(session, invoice)


async def _locked(session: AsyncSession, invoice_id: uuid.UUID, *, again: bool = False) -> Invoice:
    """The invoice, locked ``FOR UPDATE``; ``again`` reads it anew over what the session already holds of it."""
    locked = select(Invoice).where(Invoice.id == invoice_id).with_for_update()
    invoice = await session.scalar(locked.execution_options(populate_existing=again))
    if invoice is None:
        raise InvoiceNotFoundError(f"Invoice {invoice_id} not found")
    return invoice


async def _stored(session: AsyncSession, invoice: Invoice) -> Invoice:
    await session.flush()
    await session.refresh(invoice)
    return invoice


async def _sent_positions(session: AsyncSession, invoice: Invoice) -> Counter[_Position]:
    """The positions the invoice was sent with, frozen (decisions F and O): a lessons invoice's active charges, a
    top-up's ``topup_position`` rows (SFP-2a)."""
    if invoice.kind is InvoiceKind.TOPUP:
        sent = select(TopupPosition.minutes, TopupPosition.rate_cents_per_hour, TopupPosition.description).where(
            TopupPosition.invoice_id == invoice.id
        )
    else:
        sent = select(LessonCharge.minutes, LessonCharge.rate_cents_per_hour, LessonCharge.description).where(
            LessonCharge.invoice_id == invoice.id, LessonCharge.voided_at.is_(None)
        )
    return Counter((hours(minutes), rate, description) for minutes, rate, description in await session.execute(sent))


def _positions(positions: Iterable[InvoicePosition]) -> Counter[_Position]:
    return Counter((position.quantity, position.price_cents, position.text or "") for position in positions)


async def _candidates(session: AsyncSession, listed: list[SevdeskInvoice], *, since: datetime) -> list[SevdeskInvoice]:
    """The listed invoices that may be the create's draft: of type ``RE``, created by sevDesk at ``since`` or later,
    and named by no invoice row. What sevDesk does not report - a type, a creation time - excludes nothing."""
    named = set(
        await session.scalars(
            select(Invoice.sevdesk_invoice_id).where(Invoice.sevdesk_invoice_id.in_([str(item.id) for item in listed]))
        )
    )
    return [
        item
        for item in listed
        if item.invoice_type in {None, INVOICE_TYPE}
        and (item.created is None or item.created >= since)
        and str(item.id) not in named
    ]


async def _matches(
    client: SevdeskApi, candidate: SevdeskInvoice, total_cents: int, charged: Counter[_Position]
) -> bool:
    """Whether the candidate's ``sumGross`` and ``sumNet`` are the total and its positions are the charges; its
    positions are read only when both sums fit."""
    if candidate.sum_gross_cents != total_cents or candidate.sum_net_cents != total_cents:
        return False
    return _positions(await client.invoice_positions(candidate.id)) == charged


def _differences(
    read: SevdeskInvoice, positions: list[InvoicePosition], total_cents: int, charged: Counter[_Position]
) -> tuple[InvoiceDifference, ...]:
    sums = [position.sum_gross_cents for position in positions]
    positions_cents = sum(cents for cents in sums if cents is not None)
    differences: list[InvoiceDifference] = []
    if (
        None in sums
        or positions_cents != total_cents
        or read.sum_gross_cents != total_cents
        or read.sum_net_cents != total_cents
    ):
        differences.append(InvoiceDifference.SUM)
    if _positions(positions) != charged:
        differences.append(InvoiceDifference.POSITIONS)
    return tuple(differences)


def _cancelled_exactly(sevdesk_invoice_id: str, listed: list[SevdeskInvoice]) -> bool:
    """Whether ``listed`` holds the original and exactly one cancellation naming it as its ``origin``, whose
    ``sumGross`` is the original's negated; the original's own status proves nothing (Q12)."""
    originals = [item for item in listed if str(item.id) == sevdesk_invoice_id]
    cancellations = [
        item
        for item in listed
        if item.invoice_type == CANCELLATION_TYPE
        and item.origin is not None
        and item.origin.object_name == "Invoice"
        and str(item.origin.id) == sevdesk_invoice_id
    ]
    if len(originals) != 1 or len(cancellations) != 1:
        return False
    [original], [cancellation] = originals, cancellations
    return original.sum_gross_cents is not None and cancellation.sum_gross_cents == -original.sum_gross_cents
