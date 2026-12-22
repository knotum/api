"""The golden top-up invoices of billing (SFP-2a): a synthetic credit account, its children and their rates, and the
top-up invoice its preview must plan, worked out by hand.

Every ``topups/*.json`` is one scenario: what ``POST /prepaid-accounts/{account_id}/topups/preview`` reads - the
account's balance and default top-up, its last top-up's ``billing.topup_position`` rows, the children's rates, the
payer's sevDesk contact and the parts - and the request's ``positions``, or none for the preview's proposal; and what
it must answer: the positions with their descriptions, quantities, rates and amounts, the total beside the default
top-up, the dates, the texts and the ``saveInvoice`` request the create sends. Every expected value was worked out by
hand from the spec's [Credit accounts](../../../docs/specs/billing.md#credit-accounts) and
[Family-visible texts](../../../docs/specs/billing.md#family-visible-texts), never by code: a position's ``notes``
give its rate and its arithmetic in integer cents, ``total_notes`` the sum and the draft's Berlin day.

A top-up as the spec describes it, and as these files spell it out:

- One position per child and subject: the subject's part as its name, ``minutes / 60`` as its quantity, the child's
  rate as its price, and ``TOPUP_POSITION_DESCRIPTION`` as its text - ``TOPUP_POSITION_DESCRIPTION_WITH_NAME`` with
  the child's first name when the top-up holds several children. No lesson, no date.
- The child's rate is its ``billing.rate`` valid on the draft's Berlin day, else the default rate: a top-up has no
  lesson, so no lesson's own rate applies.
- ``minutes`` are whole hours; quarter hours only in a remainder top-up, whose total equals the account's minus
  exactly (M6). A total is at least 1 cent and has no upper bound (M28).
- Without ``positions`` the preview proposes the last top-up's positions - child, subject, minutes - priced at today's
  rates; before the first top-up it proposes none, with a total of 0 and no invoice.
- The invoice date and the delivery date are the draft's Berlin day; there is no delivery range (Q15).
- The head text is ``TOPUP_HEAD_TEXT``, the foot text ``FOOT_TEXT`` with ``TOPUP_CREDIT_SENTENCE`` before
  "Bei Fragen ..."; the other texts are a lessons invoice's.

The maintainer settled the texts and the rate - the one valid on the invoice date, a repeated top-up's too - on
2026-12-21. The files themselves and their remaining layout details still await the maintainer's sign-off.

These models check the shape and that the parts agree - every key resolves, the positions are the request's or the
proposal's, the hour rule holds, the total is the sum, the request carries the invoice -; they compute no expected
value. A scenario changes only in a PR of its own, never together with money logic (money rule 11). A field named in
``pending`` holds the proposal of an open question of the PR that brought it, and is not signed off.
"""

from collections import Counter
from datetime import date
from typing import Annotated, Literal, Self, get_args

from pydantic import Field, model_validator

from tests.billing.scenarios.schema import (
    Cents,
    CentsPerHour,
    Hours,
    Key,
    Minutes,
    Payer,
    Pending,
    Rate,
    SaveInvoiceRequest,
    Sevdesk,
    Student,
    Text,
    Utc,
    _cents,
    _resolve,
    _Strict,
    _unique,
)

TopupCase = Literal[
    "one child: the description names no child",
    "several children: each description names its child",
    "one child with two subjects",
    "one child alone with two subjects: no description names the child",
    "each child at its own rate",
    "a rate valid from the draft's Berlin day",
    "the default rate for a child without one",
    "the draft's Berlin day after midnight",
    "a remainder top-up in quarter hours",
    "the proposal: the last top-up at today's rates",
    "the proposal before the first top-up",
    "a total above 5,000 EUR",
]
"""The set SFP-2a's acceptance criteria name, spelled out; together the scenarios cover every case."""
TOPUP_CASES = frozenset(get_args(TopupCase))

MINUTES_PER_HOUR = 60


# --- Input: what the preview reads -------------------------------------------------------------------------------


class Account(_Strict):
    """The payer's open credit account; the payer pays for every student of the scenario."""

    default_topup_cents: Annotated[int, Field(ge=1, le=500_000)]
    """Shown beside the sum, never applied."""
    balance_cents: int
    """Its active entries minus its active charges now; a remainder top-up pays its minus."""


class Requested(_Strict):
    """A position of the request, or of the last top-up as ``billing.topup_position`` stores it."""

    student: Key
    subject: Text
    """A label of ``SEVDESK__PART_IDS`` (``GET /subjects``)."""
    minutes: Minutes


class LastTopupPosition(Requested):
    rate_cents_per_hour: CentsPerHour
    """The rate frozen on it then; the proposal prices at today's."""


class Input(_Strict):
    now: Utc
    """When the preview or the create runs; the invoice date is its Berlin day."""
    default_rate_cents_per_hour: CentsPerHour
    """``BILLING__DEFAULT_RATE_CENTS_PER_HOUR``."""
    sevdesk: Sevdesk
    payer: Payer
    students: Annotated[tuple[Student, ...], Field(min_length=1)]
    """The account read's ``students``: the children a top-up of the account accepts."""
    rates: tuple[Rate, ...]
    account: Account
    last_topup: tuple[LastTopupPosition, ...] | None
    """The positions of the account's last top-up; ``None`` before its first."""
    positions: tuple[Requested, ...] | None
    """The request's positions; ``None`` asks for the proposal."""


# --- Expected: the planned top-up and its saveInvoice request -----------------------------------------------------


class Position(_Strict):
    student: Key
    subject: Text
    part_name: Text
    description: Text
    minutes: Minutes
    quantity: Hours
    rate_cents_per_hour: CentsPerHour
    rate_source: Literal["student", "default"]
    """A top-up bills no lesson, so no lesson's own rate."""
    amount_cents: Cents
    notes: Text


class Invoice(_Strict):
    """What the draft carries besides its positions; ``None`` while the preview plans no positions."""

    invoice_date: date
    delivery_from: date
    """The day of the draft (Q15)."""
    delivery_until: None
    header: Text
    head_text: Text
    foot_text: Text
    tax_text: Text
    time_to_pay_days: Literal[14]
    save_invoice: SaveInvoiceRequest


class Expected(_Strict):
    positions: tuple[Position, ...]
    total_cents: Cents
    total_notes: Text
    default_topup_cents: Annotated[int, Field(ge=1)]
    """The account's, shown beside the sum."""
    invoice: Invoice | None


class TopupScenario(_Strict):
    id: Text
    title: Text
    notes: Text
    """What the scenario checks, and what a preview that gets it wrong would show."""
    covers: tuple[TopupCase, ...]
    input: Input
    expected: Expected
    pending: tuple[Pending, ...] = ()

    @model_validator(mode="after")
    def _parts_agree(self) -> Self:
        given, expected = self.input, self.expected
        students = _unique("student", [student.key for student in given.students])
        for rate in given.rates:
            if rate.student not in students:
                raise ValueError(f"rate of {rate.student}: not among the scenario's students")
        wanted = given.positions if given.positions is not None else (given.last_topup or ())
        for owner in [*(given.last_topup or ()), *(given.positions or ())]:
            if owner.student not in students:
                raise ValueError(f"a position of {owner.student}: not among the account's students")
            if owner.subject not in given.sevdesk.parts:
                raise ValueError(f"a position of {owner.student}: subject {owner.subject} has no part")
        for name, listed in [("request", given.positions or ()), ("last top-up", given.last_topup or ())]:
            _unique(f"{name} pair", [f"{item.student}/{item.subject}" for item in listed])
        if Counter((p.student, p.subject, p.minutes) for p in expected.positions) != Counter(
            (p.student, p.subject, p.minutes) for p in wanted
        ):
            raise ValueError("the positions are the request's, or without one the last top-up's")
        for position in expected.positions:
            if position.part_name != given.sevdesk.parts[position.subject].name:
                raise ValueError(f"position {position.student}/{position.subject}: not its subject's part name")
        if expected.total_cents != sum(position.amount_cents for position in expected.positions):
            raise ValueError("the total is not the sum of the positions' amounts")
        if expected.default_topup_cents != given.account.default_topup_cents:
            raise ValueError("the default top-up shown is the account's")
        remainder = given.account.balance_cents < 0 and expected.total_cents == -given.account.balance_cents
        if not remainder and any(position.minutes % MINUTES_PER_HOUR for position in expected.positions):
            raise ValueError("quarter hours only in a remainder top-up, whose total is the account's minus (M6)")
        if (expected.invoice is None) != (not expected.positions):
            raise ValueError("an invoice is planned exactly when the top-up holds positions")
        if expected.invoice is not None:
            if expected.total_cents < 1:
                raise ValueError("a top-up's total is at least 1 cent")
            self._request_agrees(expected.invoice)
        dumped = self.model_dump(mode="json")
        for pending in self.pending:
            _resolve(dumped, pending.field)
        return self

    def _request_agrees(self, planned: Invoice) -> None:
        given, positions = self.input, self.expected.positions
        if planned.delivery_from != planned.invoice_date:
            raise ValueError("a top-up's delivery date is the day of the draft (Q15)")
        body = planned.save_invoice.body
        if len(body.invoicePosSave) != len(positions):
            raise ValueError("the request carries the top-up's positions")
        for position, sent in zip(positions, body.invoicePosSave, strict=True):
            part = given.sevdesk.parts[position.subject]
            if (sent.name, sent.text, sent.quantity, sent.part.id, sent.unity.id) != (
                position.part_name,
                position.description,
                position.quantity,
                part.id,
                given.sevdesk.hour_unit_id,
            ):
                raise ValueError(f"the request's position {position.student}/{position.subject} differs")
            if _cents(sent.price) != position.rate_cents_per_hour:
                raise ValueError(f"the request's price of {position.student}/{position.subject} differs")
        invoice = body.invoice
        if (invoice.invoiceDate, invoice.deliveryDate, invoice.deliveryDateUntil) != (
            planned.invoice_date.isoformat(),
            planned.delivery_from.isoformat(),
            None,
        ):
            raise ValueError("the request's dates differ from the top-up's")
        if (invoice.header, invoice.headText, invoice.footText, invoice.taxText) != (
            planned.header,
            planned.head_text,
            planned.foot_text,
            planned.tax_text,
        ):
            raise ValueError("the request's texts differ from the top-up's")
        if (invoice.contact.id, invoice.contactPerson.id) != (
            given.payer.sevdesk_contact_id,
            given.sevdesk.contact_person_id,
        ):
            raise ValueError("the request names another contact or contact person")
