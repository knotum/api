"""Open lessons and the invoices (billing spec, "Pricing, charges and invoices", "Open lessons per payer", "The
invoice list", decision O).

A lesson is open while it is billable, has ended and has no active charge (``A lesson's life``). Which way it is
billed is ``route_lesson``'s answer (``payers.py``): from its stored payer's open credit account when the account's
window holds its Berlin day (decision S), else by hand when the payer is marked so (PD5), else by invoice.
"Billed" is never stored: it is an active charge in ``billing.lesson_charge``. An invoice is written by the create
(``invoice_create.py``); here it is read as stored, newest first, with the display state and open amount its one SQL
expression derives (``payment_state.py``), its payer's name and its lesson count. The list's views, its counts in the
summary and the open sum all select that one expression, so a view, its count and its sum cannot drift apart; the
detail adds the charges as positions and a history derived from stored columns only - no event log is kept (P2).
"""

import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import ColumnElement, Select, and_, func, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db.models import (
    Invoice,
    InvoiceKind,
    InvoiceState,
    Lesson,
    LessonCharge,
    SyncSource,
    SyncState,
    TopupPosition,
)
from app.services.crm.names import display_names, party_ids_matching

from .berlin import berlin_day
from .charges import active_charge
from .errors import InvoiceNotFoundError
from .lessons import LessonRead, lesson_end, lesson_reads
from .money import quantity
from .payment_state import (
    OWED,
    DisplayState,
    amount_differs_expression,
    display_state_expression,
    open_cents_expression,
    unpaid_too_long_expression,
)
from .topups import topup_positions


def is_open(now: datetime) -> ColumnElement[bool]:
    """Whether the ``Lesson`` of the query is open at ``now``: billable, ended - its end is ``now`` or earlier - and
    without an active charge."""
    return and_(Lesson.billable, lesson_end() <= now, ~active_charge())


async def list_billable_lessons(
    session: AsyncSession,
    *,
    limit: int,
    offset: int,
    now: datetime,
    default_cents_per_hour: int,
    payer_id: uuid.UUID | None = None,
    lesson_ids: Collection[uuid.UUID] | None = None,
) -> tuple[list[LessonRead], int]:
    """Return one page of the lessons open at ``now`` by start, each read with its price and route, plus the size of
    the filtered set.

    ``payer_id`` keeps the lessons whose stored payer it is; ``lesson_ids`` the open lessons among them - a lesson
    without a stored payer included, so a block without a payer reads its rows. Each open lesson appears once: the
    page is one query over ``billing.lesson``, and an active charge - one per lesson (``uq_lesson_charge_active``) -
    only takes it out.
    """
    filters = [is_open(now)]
    if payer_id is not None:
        filters.append(Lesson.payer_party_id == payer_id)
    if lesson_ids is not None:
        filters.append(Lesson.id.in_(set(lesson_ids)))

    total = await session.scalar(select(func.count()).select_from(Lesson).where(*filters))
    lessons = list(
        await session.scalars(
            select(Lesson).where(*filters).order_by(Lesson.starts_at, Lesson.id).limit(limit).offset(offset)
        )
    )
    return await lesson_reads(session, lessons, default_cents_per_hour=default_cents_per_hour), total or 0


class InvoiceView(StrEnum):
    """A view of the invoice list (billing spec, "The invoice list"): which display states and flags it holds."""

    ALL = "all"
    DRAFT = "draft"
    OPEN = "open"
    """Owed: ``open``, ``partly_paid`` and ``overdue``."""
    OVERDUE = "overdue"
    PAID = "paid"
    CANCELLED = "cancelled"
    """``cancelled`` and ``discarded``."""
    ATTENTION = "attention"
    """What waits for a person: ``pending``, ``unknown`` and ``needs_check``, and a ``created`` or ``issued`` invoice
    with ``drift`` or ``sevdesk_missing`` - an issued top-up with ``sevdesk_amount_differs``, which takes the place of
    its ``drift`` (SFP-2b). A final invoice - ``failed``, ``cancelled``, ``discarded`` - never, whatever its flags."""


_VIEW_STATES: dict[InvoiceView, tuple[DisplayState, ...]] = {
    InvoiceView.DRAFT: (DisplayState.DRAFT,),
    InvoiceView.OPEN: OWED,
    InvoiceView.OVERDUE: (DisplayState.OVERDUE,),
    InvoiceView.PAID: (DisplayState.PAID,),
    InvoiceView.CANCELLED: (DisplayState.CANCELLED, DisplayState.DISCARDED),
}
_WAITING = (DisplayState.PENDING, DisplayState.UNKNOWN, DisplayState.NEEDS_CHECK)
"""The display states that wait for a person whatever their flags."""
_FLAGGABLE = (InvoiceState.CREATED, InvoiceState.ISSUED)
"""The states in which a flag waits for a person; on a final invoice it needs nothing more."""
SENDING_ENABLED = False
"""Whether the knotum API sends invoices: ``false`` until SF6-8 reads ``BILLING__SEND_INVOICES``."""


def in_view(view: InvoiceView, display_state: ColumnElement[str]) -> ColumnElement[bool]:
    """Whether the ``Invoice`` of the query, whose display state is ``display_state``, is in ``view``."""
    match view:
        case InvoiceView.ALL:
            return true()
        case InvoiceView.ATTENTION:
            # An issued top-up's refresh sets no drift; its credit differing takes the place (SFP-2b).
            flagged = or_(Invoice.drift, Invoice.sevdesk_missing, amount_differs_expression())
            return or_(display_state.in_(_WAITING), and_(Invoice.state.in_(_FLAGGABLE), flagged))
        case _:
            return display_state.in_(_VIEW_STATES[view])


@dataclass(frozen=True, slots=True)
class InvoiceRead:
    """An invoice as stored, with its display state and open amount on the Berlin day it was read
    (``payment_state.py``), its payer's name as the CRM shows it and its number of charges, voided ones included."""

    invoice: Invoice
    display_state: DisplayState
    open_cents: int | None
    payer_name: str
    lesson_count: int
    topup_minutes: int | None
    """A top-up's positions' minutes summed; ``None`` for a lessons invoice."""
    sevdesk_amount_differs: bool
    """An issued top-up whose active credit differs from sevDesk's gross sum (``amount_differs_expression``)."""
    unpaid_over_14_days: bool
    """A top-up still owed more than 14 days after its invoice date (``unpaid_too_long_expression``)."""

    @property
    def hours_total(self) -> str | None:
        """A top-up's hours from its positions - ``topup_minutes`` / 60 as an exact decimal string (``quantity``,
        SFP-2c); ``None`` for a lessons invoice."""
        return None if self.topup_minutes is None else quantity(self.topup_minutes)


_LESSON_COUNT = select(func.count()).where(LessonCharge.invoice_id == Invoice.id).correlate(Invoice).scalar_subquery()
"""The invoice's charges, voided ones included: a cancelled invoice still counts its lessons; a top-up has none."""
_TOPUP_MINUTES = (
    select(func.sum(TopupPosition.minutes)).where(TopupPosition.invoice_id == Invoice.id).correlate(Invoice)
).scalar_subquery()
"""A top-up's positions' minutes summed: ``NULL`` for an invoice without positions of its own, a lessons invoice."""

type _Row = tuple[Invoice, str, int | None, int, int | None, bool, bool]


def _read(
    display_state: ColumnElement[str], today: date
) -> Select[Invoice, str, int | None, int, int | None, bool, bool]:
    return select(
        Invoice,
        display_state,
        open_cents_expression(today),
        _LESSON_COUNT,
        _TOPUP_MINUTES,
        amount_differs_expression(),
        unpaid_too_long_expression(today),
    )


async def _named(session: AsyncSession, rows: Sequence[_Row]) -> list[InvoiceRead]:
    """The rows with their payers' names, read in one statement whatever their number."""
    names = await display_names(session, {invoice.payer_party_id for invoice, *_ in rows})
    return [
        InvoiceRead(
            invoice,
            DisplayState(state),
            open_cents,
            names[invoice.payer_party_id],
            lesson_count,
            minutes,
            differs,
            unpaid,
        )
        for invoice, state, open_cents, lesson_count, minutes, differs, unpaid in rows
    ]


async def list_invoices(
    session: AsyncSession,
    *,
    limit: int,
    offset: int,
    now: datetime,
    view: InvoiceView = InvoiceView.ALL,
    q: str | None = None,
    payer_id: uuid.UUID | None = None,
    kind: InvoiceKind | None = None,
) -> tuple[list[InvoiceRead], int]:
    """Return one page of the invoices of ``view`` read at ``now``, newest first - by invoice date, then by creation,
    then by id, so a page is stable - plus their number.

    ``q`` keeps the invoices whose sevDesk number holds every word of it, or whose payer every word matches by the CRM's
    search rule (``party_ids_matching``); ``payer_id`` those of one payer; ``kind`` those of one kind. A page costs a
    fixed number of statements, whatever it holds."""
    today = berlin_day(now)
    display_state = display_state_expression(today)
    filters = [in_view(view, display_state)]
    if payer_id is not None:
        filters.append(Invoice.payer_party_id == payer_id)
    if kind is not None:
        filters.append(Invoice.kind == kind)
    if q is not None and q.split():
        number = and_(*(Invoice.sevdesk_number.icontains(word, autoescape=True) for word in q.split()))
        filters.append(or_(number, Invoice.payer_party_id.in_(await party_ids_matching(session, q))))

    total = await session.scalar(select(func.count()).select_from(Invoice).where(*filters))
    rows = await session.execute(
        _read(display_state, today)
        .where(*filters)
        .order_by(Invoice.invoice_date.desc(), Invoice.created_at.desc(), Invoice.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return await _named(session, [row.tuple() for row in rows]), total or 0


async def get_invoice(session: AsyncSession, invoice_id: uuid.UUID, *, now: datetime) -> InvoiceRead:
    """The invoice read at ``now``; ``InvoiceNotFoundError`` for an id without one."""
    today = berlin_day(now)
    row = (
        await session.execute(_read(display_state_expression(today), today).where(Invoice.id == invoice_id))
    ).one_or_none()
    if row is None:
        raise InvoiceNotFoundError(f"Invoice {invoice_id} not found")
    [read] = await _named(session, [row.tuple()])
    return read


@dataclass(frozen=True, slots=True)
class InvoiceSummary:
    """The invoice list at a glance (``GET /invoices/summary``)."""

    counts: dict[InvoiceView, int]
    """The number of invoices in each view: each view's ``total``."""
    open_cents: int
    """The sum of ``open_cents`` over the ``open`` view, no amount of it below 0: a part payment counts by what is left
    to pay, and an overpaid invoice - ``needs_check`` - lowers nobody else's debt."""
    refresh_succeeded_at: datetime | None
    """When the scheduled invoice refresh last succeeded (``billing.sync_state``): how old the payment states are, at
    most."""
    sending_enabled: bool


async def invoice_summary(session: AsyncSession, *, now: datetime) -> InvoiceSummary:
    """Count each view and sum the open amounts read at ``now``, in one statement over the views' own conditions."""
    today = berlin_day(now)
    display_state = display_state_expression(today)
    open_sum = func.sum(open_cents_expression(today)).filter(in_view(InvoiceView.OPEN, display_state))
    row = (
        await session.execute(
            select(
                *(func.count().filter(in_view(view, display_state)) for view in InvoiceView),
                func.coalesce(open_sum, 0),
            ).select_from(Invoice)
        )
    ).one()
    *counts, open_cents = row
    refreshed = await session.scalar(
        select(SyncState.succeeded_at).where(SyncState.source == SyncSource.INVOICE_REFRESH)
    )
    return InvoiceSummary(dict(zip(InvoiceView, counts, strict=True)), open_cents, refreshed, SENDING_ENABLED)


class InvoiceEvent(StrEnum):
    """An entry of an invoice's history, each derived from stored columns."""

    CREATED = "created"
    SENT = "sent"
    PARTLY_PAID = "partly_paid"
    PAID = "paid"
    OVERDUE = "overdue"
    CANCELLED = "cancelled"
    DISCARDED = "discarded"


@dataclass(frozen=True, slots=True)
class HistoryEntry:
    """What happened to an invoice, as far as its stored columns say: an instant, a day, or neither."""

    event: InvoiceEvent
    at: datetime | None = None
    on: date | None = None
    paid_cents: int | None = None


@dataclass(frozen=True, slots=True)
class InvoicePosition:
    """A charge of the invoice as frozen at the create - an active or a voided one - with its lesson's start and
    subject and its student's name; or a top-up's position as sent, with no lesson, no start and never voided."""

    lesson_id: uuid.UUID | None
    student_id: uuid.UUID
    student_name: str
    starts_at: datetime | None
    minutes: int
    subject: str
    part_name: str
    description: str
    amount_cents: int
    voided_at: datetime | None


@dataclass(frozen=True, slots=True)
class InvoiceDetail:
    """An invoice with its positions and its history (``GET /invoices/{invoice_id}``)."""

    read: InvoiceRead
    positions: list[InvoicePosition]
    history: list[HistoryEntry]


async def get_invoice_detail(session: AsyncSession, invoice_id: uuid.UUID, *, now: datetime) -> InvoiceDetail:
    """The invoice read at ``now`` with its charges by start - a top-up's positions in the order they were sent - and
    its history; ``InvoiceNotFoundError`` for an id without one."""
    read = await get_invoice(session, invoice_id, now=now)
    if read.invoice.kind is InvoiceKind.TOPUP:
        sent = await topup_positions(session, [invoice_id])
        names = await display_names(session, {row.student_party_id for row in sent})
        positions = [
            InvoicePosition(
                lesson_id=None,
                student_id=row.student_party_id,
                student_name=names[row.student_party_id],
                starts_at=None,
                minutes=row.minutes,
                subject=row.subject,
                part_name=row.part_name,
                description=row.description,
                amount_cents=row.amount_cents,
                voided_at=None,
            )
            for row in sent
        ]
        return InvoiceDetail(read, positions, history(read, positions))
    charges = (
        await session.execute(
            select(LessonCharge, Lesson.starts_at, Lesson.subject)
            .join(Lesson, Lesson.id == LessonCharge.lesson_id)
            .where(LessonCharge.invoice_id == invoice_id)
            .order_by(Lesson.starts_at, LessonCharge.id)
        )
    ).all()
    names = await display_names(session, {charge.student_party_id for charge, *_ in charges})
    positions = [
        InvoicePosition(
            lesson_id=charge.lesson_id,
            student_id=charge.student_party_id,
            student_name=names[charge.student_party_id],
            starts_at=starts_at,
            minutes=charge.minutes,
            subject=subject,
            part_name=charge.part_name,
            description=charge.description,
            amount_cents=charge.amount_cents,
            voided_at=charge.voided_at,
        )
        for charge, starts_at, subject in charges
    ]
    return InvoiceDetail(read, positions, history(read, positions))


def history(read: InvoiceRead, positions: Sequence[InvoicePosition]) -> list[HistoryEntry]:
    """The invoice's history from its stored columns only: created, sent (``sevdesk_sent_at``), partly paid (the paid
    amount; sevDesk reports no day for it), paid (``sevdesk_pay_date``), overdue since ``due_on``, and cancelled or
    discarded when its charges were voided."""
    invoice = read.invoice
    paid = invoice.sevdesk_paid_cents
    entries = [HistoryEntry(InvoiceEvent.CREATED, at=invoice.created_at)]
    if invoice.sevdesk_sent_at is not None:
        entries.append(HistoryEntry(InvoiceEvent.SENT, at=invoice.sevdesk_sent_at))
    if read.display_state in OWED and paid is not None and paid > 0:
        entries.append(HistoryEntry(InvoiceEvent.PARTLY_PAID, paid_cents=paid))
    if read.display_state is DisplayState.PAID:
        entries.append(HistoryEntry(InvoiceEvent.PAID, on=invoice.sevdesk_pay_date, paid_cents=paid))
    if read.display_state is DisplayState.OVERDUE:
        entries.append(HistoryEntry(InvoiceEvent.OVERDUE, on=invoice.due_on))
    if invoice.state in {InvoiceState.CANCELLED, InvoiceState.DISCARDED}:
        voided = max((position.voided_at for position in positions if position.voided_at is not None), default=None)
        entries.append(HistoryEntry(InvoiceEvent(invoice.state.value), at=voided))
    return entries
