"""An invoice's payment state (billing spec, "Payment state", decisions AG and L, PD7; SF6-3).

A refresh stores what sevDesk reports - ``paidAmount``, ``sumGross``, ``payDate``, the due date and ``sendDate`` - and
nothing is booked. ``payment_read`` is what a read must carry to be stored: an invoice date, a gross sum and a paid
amount of 0 or more; a read without them stores nothing (PD7). ``due_on`` is sevDesk's ``invoiceDate`` plus
``timeToPay`` days in Berlin days, and plus 14 days (decision L) while ``timeToPay`` reads ``null``, as every issued
invoice of SP-SD's run does (``read-back-158``; Q31).

The display state is derived on every read and never stored: ``display_state_expression`` is the table of
"Payment state" as one SQL ``case`` with the Berlin day as a bound parameter, and ``open_cents_expression`` the open
amount over it, so every response that selects them shows one state. Amounts are ``int`` cents through ``Money``
(money rule 1).
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import StrEnum

from sqlalchemy import ColumnElement, Integer, String, case, cast, literal, null

from app.core.db.models import Invoice, InvoiceState
from app.integrations.sevdesk.models import Invoice as SevdeskInvoice

from .berlin import berlin_day
from .errors import SevdeskUnavailableError

OPEN_STATUS = 200
"""sevDesk's status of an issued invoice nothing has been paid on."""
PARTLY_PAID_STATUS = 750
PAID_STATUS = 1000
"""Paid - or a cancelled original, which reads 1000 with nothing paid (Q12)."""
PAYMENT_TERM_DAYS = 14
"""The payment term while ``timeToPay`` reads ``null`` (decision L)."""


class DisplayState(StrEnum):
    """What an invoice shows: its state, or - once issued - its payment state as sevDesk last reported it."""

    PENDING = "pending"
    UNKNOWN = "unknown"
    FAILED = "failed"
    DRAFT = "draft"
    CANCELLED = "cancelled"
    DISCARDED = "discarded"
    PAID = "paid"
    OVERDUE = "overdue"
    PARTLY_PAID = "partly_paid"
    OPEN = "open"
    NEEDS_CHECK = "needs_check"


_OWN_STATES = (
    InvoiceState.PENDING,
    InvoiceState.UNKNOWN,
    InvoiceState.FAILED,
    InvoiceState.CANCELLED,
    InvoiceState.DISCARDED,
)
"""The states that show as themselves."""
_OWED = (DisplayState.OPEN, DisplayState.PARTLY_PAID, DisplayState.OVERDUE)
"""The display states with an amount still to pay."""


@dataclass(frozen=True, slots=True)
class PaymentRead:
    """What a refresh stores of sevDesk's payment state."""

    paid_cents: int
    gross_cents: int
    paid_on: date | None
    due_on: date
    sent_at: datetime | None


def payment_read(read: SevdeskInvoice) -> PaymentRead:
    """The payment state of a read; ``SevdeskUnavailableError`` - nothing stored - for one without an invoice date, a
    gross sum or a paid amount, and for a paid amount below 0."""
    if read.invoice_date is None or read.sum_gross_cents is None or read.paid_amount_cents is None:
        raise SevdeskUnavailableError("sevDesk's invoice lacks its date, its gross sum or its paid amount")
    if read.paid_amount_cents < 0:
        raise SevdeskUnavailableError("sevDesk's invoice has a paid amount below 0")
    return PaymentRead(
        paid_cents=read.paid_amount_cents,
        gross_cents=read.sum_gross_cents,
        paid_on=berlin_day(read.pay_date) if read.pay_date is not None else None,
        due_on=due_on(read.invoice_date, read.time_to_pay),
        sent_at=read.send_date,
    )


def due_on(invoice_date: datetime, time_to_pay: int | None) -> date:
    """The invoice's Berlin day plus ``time_to_pay`` days, or plus ``PAYMENT_TERM_DAYS`` without one."""
    return berlin_day(invoice_date) + timedelta(days=PAYMENT_TERM_DAYS if time_to_pay is None else time_to_pay)


def display_state_expression(today: date) -> ColumnElement[str]:
    """The display-state table over ``Invoice`` on the Berlin day ``today``, a bound parameter: overdue is a due day
    before it."""
    owed = Invoice.sevdesk_gross_cents - Invoice.sevdesk_paid_cents
    issued = Invoice.state == InvoiceState.ISSUED
    return case(
        (Invoice.state.in_(_OWN_STATES), cast(Invoice.state, String)),
        (Invoice.state == InvoiceState.CREATED, literal(DisplayState.DRAFT.value)),
        (
            issued & (Invoice.sevdesk_status == PAID_STATUS) & (Invoice.sevdesk_paid_cents > 0),
            literal(DisplayState.PAID.value),
        ),
        (
            issued
            & Invoice.sevdesk_status.in_((OPEN_STATUS, PARTLY_PAID_STATUS))
            & (Invoice.due_on < today)
            & (owed > 0),
            literal(DisplayState.OVERDUE.value),
        ),
        (issued & (Invoice.sevdesk_status == PARTLY_PAID_STATUS), literal(DisplayState.PARTLY_PAID.value)),
        (issued & (Invoice.sevdesk_status == OPEN_STATUS), literal(DisplayState.OPEN.value)),
        else_=literal(DisplayState.NEEDS_CHECK.value),
    )


def open_cents_expression(today: date) -> ColumnElement[int | None]:
    """``sumGross`` minus ``paidAmount`` while the invoice is owed, 0 once it is paid, ``NULL`` otherwise."""
    state = display_state_expression(today)
    return case(
        (state.in_([value.value for value in _OWED]), Invoice.sevdesk_gross_cents - Invoice.sevdesk_paid_cents),
        (state == DisplayState.PAID.value, literal(0)),
        else_=cast(null(), Integer),
    )
