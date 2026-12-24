"""Open lessons and the invoices (billing spec, "Pricing, charges and invoices", "Open lessons per payer", "The
invoice list", decision O).

A lesson is open while it is billable, has ended and has no active charge (``A lesson's life``). Which way it is
billed is ``route_lesson``'s answer (``payers.py``): from its stored payer's open credit account when the account's
window holds its Berlin day (decision S), else by hand when the payer is marked so (PD5), else by invoice.
"Billed" is never stored: it is an active charge in ``billing.lesson_charge``. An invoice is written by the create
(``invoice_create.py``); here it is read as stored, newest first, with the display state and open amount its one SQL
expression derives (``payment_state.py``).
"""

import uuid
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import ColumnElement, Select, and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db.models import Invoice, Lesson

from .berlin import berlin_day
from .charges import active_charge
from .errors import InvoiceNotFoundError
from .lessons import LessonRead, lesson_end, lesson_reads
from .payment_state import DisplayState, display_state_expression, open_cents_expression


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


@dataclass(frozen=True, slots=True)
class InvoiceRead:
    """An invoice as stored, with its display state and open amount on the Berlin day it was read
    (``payment_state.py``)."""

    invoice: Invoice
    display_state: DisplayState
    open_cents: int | None


def _read(now: datetime) -> Select[Invoice, str, int | None]:
    today = berlin_day(now)
    return select(Invoice, display_state_expression(today), open_cents_expression(today))


async def list_invoices(
    session: AsyncSession, *, limit: int, offset: int, now: datetime
) -> tuple[list[InvoiceRead], int]:
    """Return one page of the invoices read at ``now``, newest first - by invoice date, then by creation, then by id,
    so a page is stable - plus their number."""
    total = await session.scalar(select(func.count()).select_from(Invoice))
    rows = await session.execute(
        _read(now)
        .order_by(Invoice.invoice_date.desc(), Invoice.created_at.desc(), Invoice.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return [InvoiceRead(invoice, DisplayState(state), open_cents) for invoice, state, open_cents in rows], total or 0


async def get_invoice(session: AsyncSession, invoice_id: uuid.UUID, *, now: datetime) -> InvoiceRead:
    """The invoice read at ``now``; ``InvoiceNotFoundError`` for an id without one."""
    row = (await session.execute(_read(now).where(Invoice.id == invoice_id))).one_or_none()
    if row is None:
        raise InvoiceNotFoundError(f"Invoice {invoice_id} not found")
    invoice, state, open_cents = row
    return InvoiceRead(invoice, DisplayState(state), open_cents)
