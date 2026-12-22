"""An invoice's payment state (billing spec, "Payment state", decisions AG and L, PD7; SF6-3).

A refresh stores what sevDesk reports - ``paidAmount``, ``sumGross``, ``payDate``, the due date and ``sendDate`` - and
nothing is booked. ``payment_read`` is what a read must carry to be stored: an invoice date, a gross sum and a paid
amount of 0 or more; an issued invoice's read without them stores nothing (PD7), and a draft's stores no payment
state. ``due_on`` is sevDesk's ``invoiceDate`` plus ``timeToPay`` days in Berlin days, and plus 14 days (decision L)
while ``timeToPay`` reads ``null``, as every issued invoice of SP-SD's run does (``read-back-158``; Q31).

The display state is derived on every read and never stored: ``display_state_expression`` is the table of
"Payment state" as one SQL ``case`` with the Berlin day as a bound parameter, and ``open_cents_expression`` the open
amount over it, so every response that selects them shows one state. An invoice paid above its gross sum is
``needs_check`` without an open amount, so no open amount is ever negative; the payment page refuses the same reading
(``payment_requests.py``). Amounts are ``int`` cents through ``Money`` (money rule 1). A top-up (SFP-2b) adds two
derived flags, each one SQL expression as well: ``amount_differs_expression`` - an issued top-up whose active credit is
not the gross sum sevDesk last reported (``sevdesk_amount_differs``) - and ``unpaid_too_long_expression`` - a top-up
still owed more than ``TOPUP_UNPAID_DAYS`` after its invoice date.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import StrEnum
from typing import Any

from sqlalchemy import ColumnElement, Integer, String, case, cast, func, literal, null, select

from app.core.db.models import Invoice, InvoiceKind, InvoiceState, PrepaidEntry
from app.core.logging import get_logger
from app.integrations.sevdesk.models import Invoice as SevdeskInvoice

from .berlin import berlin_day
from .errors import SevdeskUnavailableError

logger = get_logger(__name__)

OPEN_STATUS = 200
"""sevDesk's status of an issued invoice nothing has been paid on."""
PARTLY_PAID_STATUS = 750
PAID_STATUS = 1000
"""Paid - or a cancelled original, which reads 1000 with nothing paid (Q12)."""
PAYMENT_TERM_DAYS = 14
"""The payment term while ``timeToPay`` reads ``null`` (decision L)."""
TOPUP_UNPAID_DAYS = 14
"""How long after its invoice date a top-up may stay owed before it is flagged (billing spec, "Credit accounts")."""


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
OWED = (DisplayState.OPEN, DisplayState.PARTLY_PAID, DisplayState.OVERDUE)
"""The display states with an amount still to pay: the list's ``open`` view."""


@dataclass(frozen=True, slots=True)
class PaymentRead:
    """What a refresh stores of sevDesk's payment state."""

    paid_cents: int
    gross_cents: int
    invoice_on: date
    """sevDesk's ``invoiceDate``, a Berlin day: a top-up's credit counts from it (SFP-2b)."""
    paid_on: date | None
    due_on: date
    sent_at: datetime | None


class _Unparsable(Exception):
    """A payment state that cannot be stored; ``case`` names the field, never its value."""

    def __init__(self, case: str) -> None:
        super().__init__(case)
        self.case = case


def payment_read(read: SevdeskInvoice) -> PaymentRead | None:
    """The payment state of a read. One without an invoice date, a gross sum or a paid amount, with a paid amount below
    0, a payment term that is no whole number of days or a time without its offset is ``SevdeskUnavailableError`` -
    nothing stored - for an issued invoice; for a draft it is ``None``, and the draft stores no payment state, since
    only an issued invoice owes anything. Either way the case is logged by its field, never its value."""
    try:
        return _parsed(read)
    except _Unparsable as unparsable:
        if read.status < OPEN_STATUS:
            logger.info("invoice_refresh_draft_without_payment", case=unparsable.case)
            return None
        logger.warning("invoice_refresh_unparsable", case=unparsable.case)
        raise SevdeskUnavailableError(f"sevDesk's invoice cannot be read: {unparsable.case}") from None


def _parsed(read: SevdeskInvoice) -> PaymentRead:
    if read.invoice_date is None:
        raise _Unparsable("invoiceDate missing")
    if read.sum_gross_cents is None:
        raise _Unparsable("sumGross missing")
    if read.paid_amount_cents is None:
        raise _Unparsable("paidAmount missing")
    if read.paid_amount_cents < 0:
        raise _Unparsable("paidAmount below 0")
    invoice_on = _day(read.invoice_date, "invoiceDate")
    return PaymentRead(
        paid_cents=read.paid_amount_cents,
        gross_cents=read.sum_gross_cents,
        invoice_on=invoice_on,
        paid_on=None if read.pay_date is None else _day(read.pay_date, "payDate"),
        due_on=due_on(invoice_on, _days(read.time_to_pay)),
        sent_at=None if read.send_date is None else _aware(read.send_date, "sendDate"),
    )


def _aware(instant: datetime, field: str) -> datetime:
    if instant.tzinfo is None:
        raise _Unparsable(f"{field} without offset")
    return instant


def _day(instant: datetime, field: str) -> date:
    return berlin_day(_aware(instant, field))


def _days(time_to_pay: str | None) -> int | None:
    if time_to_pay is None:
        return None
    if not (time_to_pay.isascii() and time_to_pay.isdigit()):
        raise _Unparsable("timeToPay not a whole number of days")
    return int(time_to_pay)


def due_on(invoice_day: date, time_to_pay: int | None) -> date:
    """The invoice's Berlin day plus ``time_to_pay`` days, or plus ``PAYMENT_TERM_DAYS`` without one."""
    return invoice_day + timedelta(days=PAYMENT_TERM_DAYS if time_to_pay is None else time_to_pay)


def creditable(status: int | None, paid_cents: int | None) -> bool:
    """Whether a top-up that sevDesk reports with this status and paid amount may carry its credit: issued, and no
    cancelled original (1000 with nothing paid, Q12)."""
    return status is not None and status >= OPEN_STATUS and not (status == PAID_STATUS and paid_cents == 0)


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
            issued & Invoice.sevdesk_status.in_((OPEN_STATUS, PARTLY_PAID_STATUS)) & (owed < 0),
            literal(DisplayState.NEEDS_CHECK.value),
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
    """``sumGross`` minus ``paidAmount`` while the invoice is owed - never below 0, since an overpaid invoice is
    ``needs_check`` -, 0 once it is paid, ``NULL`` otherwise."""
    state = display_state_expression(today)
    return case(
        (state.in_([value.value for value in OWED]), Invoice.sevdesk_gross_cents - Invoice.sevdesk_paid_cents),
        (state == DisplayState.PAID.value, literal(0)),
        else_=cast(null(), Integer),
    )


def _active_credit(column: Any) -> Any:
    """``column`` of the active credit of the ``Invoice`` of the query, a scalar subquery: ``NULL`` without one."""
    return (
        select(column)
        .where(PrepaidEntry.invoice_id == Invoice.id, PrepaidEntry.voided_at.is_(None))
        .correlate(Invoice)
        .scalar_subquery()
    )


def amount_differs_expression() -> ColumnElement[bool]:
    """Whether the ``Invoice`` of the query is an issued top-up whose active credit differs from the gross sum sevDesk
    last reported - a top-up without an active credit included: the warning ``sevdesk_amount_differs``, which only
    ``accept-sevdesk-amount`` clears (billing spec, "Credit accounts"; SFP-2b). Derived, never stored."""
    return (
        (Invoice.kind == InvoiceKind.TOPUP)
        & (Invoice.state == InvoiceState.ISSUED)
        & Invoice.sevdesk_gross_cents.is_distinct_from(_active_credit(PrepaidEntry.amount_cents))
    )


def credit_waits_expression() -> ColumnElement[bool]:
    """Whether the ``Invoice`` of the query is an issued top-up without an active credit that ``accept-sevdesk-amount``
    would book as last read: sevDesk still holds it, issued and not cancelled (``creditable``), with a gross sum above
    0."""
    return (
        (Invoice.kind == InvoiceKind.TOPUP)
        & (Invoice.state == InvoiceState.ISSUED)
        & ~Invoice.sevdesk_missing
        & (Invoice.sevdesk_status >= OPEN_STATUS)
        & ~((Invoice.sevdesk_status == PAID_STATUS) & (Invoice.sevdesk_paid_cents == 0))
        & (Invoice.sevdesk_gross_cents > 0)
        & _active_credit(PrepaidEntry.id).is_(None)
    )


def unpaid_too_long_expression(today: date) -> ColumnElement[bool]:
    """Whether the ``Invoice`` of the query is a top-up still owed - display state ``open``, ``partly_paid`` or
    ``overdue`` - on the Berlin day ``today``, more than ``TOPUP_UNPAID_DAYS`` after its invoice date: sevDesk's, the
    day its active credit counts from, else the draft's."""
    owed = display_state_expression(today).in_([value.value for value in OWED])
    issued_on = func.coalesce(_active_credit(PrepaidEntry.effective_on), Invoice.invoice_date)
    return (Invoice.kind == InvoiceKind.TOPUP) & owed & (issued_on < today - timedelta(days=TOPUP_UNPAID_DAYS))
