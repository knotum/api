"""The golden invoices of billing (SF5-1, BIL-46): synthetic input and the invoice worked out by hand.

Every ``*.json`` beside this module is one scenario: the lessons, rates and payer a preview reads, and the invoice
it must plan - positions with their descriptions, quantities, prices and amounts, the texts, the dates, the total
and the ``saveInvoice`` request (``docs/specs/billing.md``, SF5-1). Every expected value was worked out by hand from
the spec, never by code: a lesson's ``notes`` give its Berlin time and weekday, a position's ``notes`` its rate and
arithmetic in integer cents. These models check the shape, rule G and that the parts of a scenario agree with each
other - copies equal, dates in order, the total the sum of its amounts; they compute no expected value.

A scenario changes only in a PR of its own, never together with money logic (money rule 11). A field named in
``pending`` holds the proposal of an open question of the PR that brought it, and is not signed off.
"""

from datetime import date, timedelta
from typing import Annotated, Literal, Self, get_args

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field, model_validator

Case = Literal[
    "one lesson",
    "45 minutes",
    "90 minutes",
    "several lessons of one child with a delivery range",
    "two children with different rates on one invoice",
    "a rate change between two lessons",
    "a lesson's own rate",
    "a lesson's own rate of 0",
    "a billable cancellation",
    "lessons around midnight",
    "the spring clock change",
    "the autumn clock change",
    "a total of 1,000 EUR or more",
]
"""The set SF5-1 names; together the scenarios cover every case."""
CASES = frozenset(get_args(Case))


def _utc(value: AwareDatetime) -> AwareDatetime:
    if value.utcoffset() != timedelta(0):
        raise ValueError("a time is given in UTC, as billing stores it")
    return value


def _iso_day(value: str) -> str:
    if date.fromisoformat(value).isoformat() != value:
        raise ValueError("a day on the wire is YYYY-MM-DD")
    return value


Key = Annotated[str, Field(pattern=r"^[A-Z][0-9]*$")]
Text = Annotated[str, Field(min_length=1)]
Utc = Annotated[AwareDatetime, AfterValidator(_utc)]
Cents = Annotated[int, Field(ge=0)]
CentsPerHour = Annotated[int, Field(ge=0, multiple_of=4)]
"""Rule G: a rate in cents per hour is divisible by 4, so a quarter hour costs whole cents."""
Minutes = Annotated[int, Field(gt=0, multiple_of=15)]
"""Rule G: a lesson's minutes come in quarter hours."""
Hours = Annotated[str, Field(pattern=r"^(0|[1-9][0-9]*)(\.[0-9]*[1-9])?$")]
"""Minutes / 60 as an exact decimal without trailing zeros, as the sevDesk client sends it (``1``, ``1.5``). The
spec's examples show two decimals (``1.50``); a scenario names its quantities in ``pending`` while that is open."""
Euros = Annotated[str, Field(pattern=r"^(0|[1-9][0-9]*)\.[0-9]{2}$")]
"""Cents per hour as the sevDesk client sends a price (``30.00``)."""
IsoDay = Annotated[str, AfterValidator(_iso_day)]
SevdeskId = Annotated[int, Field(gt=0)]
"""A synthetic sevDesk id; none belongs to a real account."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


# --- Input: what the preview reads -------------------------------------------------------------------------------


class Part(_Strict):
    id: SevdeskId
    name: Text
    """The part's name the preview reads from sevDesk and sends as the position's name (PD4)."""


class Sevdesk(_Strict):
    contact_person_id: SevdeskId
    """``SEVDESK__CONTACT_PERSON_ID``."""
    hour_unit_id: SevdeskId
    """``SEVDESK__HOUR_UNIT_ID``."""
    parts: dict[str, Part]
    """``SEVDESK__PART_IDS``: a subject label to its part."""


class Payer(_Strict):
    key: Key
    sevdesk_contact_id: SevdeskId
    """The payer's ``ext.sevdesk_contact`` (decision J)."""


class Student(_Strict):
    key: Key
    firstname: Text
    lastname: Text


class Rate(_Strict):
    """A student's ``billing.rate``."""

    student: Key
    valid_from: date
    cents_per_hour: CentsPerHour


class Lesson(_Strict):
    """A billable, ended lesson without a charge, as stored; its payer is the scenario's."""

    key: Key
    student: Key
    subject: Text
    starts_at: Utc
    minutes: Minutes
    status: Literal["held", "cancelled"]
    billable: Literal[True]
    cancellation_kind: Literal["family", "no_show"] | None = None
    rate_cents_per_hour: CentsPerHour | None = None
    """The lesson's own rate (PD3), 0 included."""
    notes: Text

    @model_validator(mode="after")
    def _cancelled_with_its_kind(self) -> Self:
        if (self.status == "cancelled") != (self.cancellation_kind is not None):
            raise ValueError(f"lesson {self.key}: a cancelled lesson, and only that, names its cancellation's kind")
        return self


class Input(_Strict):
    now: Utc
    """When the preview or the create runs; the invoice date is its Berlin day."""
    default_rate_cents_per_hour: CentsPerHour
    """``BILLING__DEFAULT_RATE_CENTS_PER_HOUR``."""
    sevdesk: Sevdesk
    payer: Payer
    students: tuple[Student, ...]
    rates: tuple[Rate, ...]
    lessons: Annotated[tuple[Lesson, ...], Field(min_length=1)]
    """The selection, one payer's lessons (PD2)."""


# --- Expected: the planned invoice and its saveInvoice request --------------------------------------------------


class Position(_Strict):
    lesson: Key
    student: Key
    part_name: Text
    description: Text
    minutes: Minutes
    quantity: Hours
    rate_cents_per_hour: CentsPerHour
    rate_source: Literal["lesson", "student", "default"]
    amount_cents: Cents
    notes: Text


class _Ref(_Strict):
    id: SevdeskId


class ContactRef(_Ref):
    objectName: Literal["Contact"]


class SevUserRef(_Ref):
    objectName: Literal["SevUser"]


class TaxRuleRef(_Strict):
    id: Literal[11]
    objectName: Literal["TaxRule"]


class UnityRef(_Ref):
    objectName: Literal["Unity"]


class PartRef(_Ref):
    objectName: Literal["Part"]


class InvoiceBody(_Strict):
    """The body's ``invoice``: a field without a value is left out, never sent as null; no ``customerInternalNote``
    (decision R)."""

    objectName: Literal["Invoice"]
    mapAll: Literal[True]
    invoiceDate: IsoDay
    deliveryDate: IsoDay
    deliveryDateUntil: IsoDay | None = None
    contact: ContactRef
    contactPerson: SevUserRef
    status: Literal[100]
    invoiceType: Literal["RE"]
    currency: Literal["EUR"]
    taxRule: TaxRuleRef
    taxRate: Literal[0]
    discount: Literal[0]
    taxText: Text
    header: Text
    headText: Text
    footText: Text
    timeToPay: Literal[14]

    @model_validator(mode="before")
    @classmethod
    def _left_out_not_null(cls, data: object) -> object:
        if isinstance(data, dict) and None in data.values():
            raise ValueError("a field without a value is left out of the invoice, never sent as null")
        return data


class PositionBody(_Strict):
    objectName: Literal["InvoicePos"]
    mapAll: Literal[True]
    name: Text
    text: Text
    quantity: Hours
    price: Euros
    taxRate: Literal["0"]
    unity: UnityRef
    part: PartRef


class SaveInvoiceBody(_Strict):
    invoice: InvoiceBody
    invoicePosSave: Annotated[tuple[PositionBody, ...], Field(min_length=1)]
    invoicePosDelete: None
    discountSave: None
    discountDelete: None
    takeDefaultAddress: Literal[True]


class SaveInvoiceRequest(_Strict):
    """The write the create sends, or a ``dry_run`` create answers as planned (PD10)."""

    method: Literal["POST"]
    path: Literal["/Invoice/Factory/saveInvoice"]
    """Relative to the client's ``BASE_URL``, as ``SevdeskClient`` writes it; a ``PlannedRequest``'s ``url`` is
    absolute."""
    body: SaveInvoiceBody


class Expected(_Strict):
    invoice_date: date
    delivery_from: date
    delivery_until: date | None
    header: Text
    head_text: Text
    foot_text: Text
    tax_text: Text
    time_to_pay_days: Literal[14]
    positions: Annotated[tuple[Position, ...], Field(min_length=1)]
    total_cents: Cents
    total_notes: Text
    save_invoice: SaveInvoiceRequest


class Pending(_Strict):
    field: Text
    """A dotted path into the scenario, such as ``expected.delivery_until``; ``*`` stands for every item of a list
    (``expected.positions.*.quantity``)."""
    question: Text


class Scenario(_Strict):
    id: Text
    title: Text
    notes: Text
    """What the scenario checks, and what a builder that gets it wrong would show."""
    covers: tuple[Case, ...]
    """The cases of SF5-1's set it covers; none for a scenario beyond the set."""
    input: Input
    expected: Expected
    pending: tuple[Pending, ...] = ()

    @model_validator(mode="after")
    def _parts_agree(self) -> Self:
        given, expected = self.input, self.expected
        students = _unique("student", [student.key for student in given.students])
        lessons = dict(zip(_unique("lesson", [lesson.key for lesson in given.lessons]), given.lessons, strict=True))
        for owner in [*given.lessons, *given.rates]:
            if owner.student not in students:
                raise ValueError(f"student {owner.student} is not among the scenario's students")
        for lesson in given.lessons:
            if lesson.subject not in given.sevdesk.parts:
                raise ValueError(f"lesson {lesson.key}: subject {lesson.subject} has no part")
            if lesson.starts_at + timedelta(minutes=lesson.minutes) > given.now:
                raise ValueError(f"lesson {lesson.key} has not ended at now; it is never billed (decision L)")
        if sorted(_unique("position", [position.lesson for position in expected.positions])) != sorted(lessons):
            raise ValueError("the invoice holds one position per lesson of the selection (decision H)")
        body = expected.save_invoice.body
        if len(body.invoicePosSave) != len(expected.positions):
            raise ValueError("the request carries the invoice's positions")
        for position, sent in zip(expected.positions, body.invoicePosSave, strict=True):
            lesson = lessons[position.lesson]
            part = given.sevdesk.parts[lesson.subject]
            if (position.student, position.minutes, position.part_name) != (lesson.student, lesson.minutes, part.name):
                raise ValueError(f"position {position.lesson} differs from its lesson's student, minutes or part")
            if (sent.name, sent.text, sent.quantity, sent.part.id, sent.unity.id) != (
                position.part_name,
                position.description,
                position.quantity,
                part.id,
                given.sevdesk.hour_unit_id,
            ):
                raise ValueError(f"the request's position of lesson {position.lesson} differs from the invoice's")
            if _cents(sent.price) != position.rate_cents_per_hour:
                raise ValueError(f"the request's price of lesson {position.lesson} differs from the position's rate")
        if expected.total_cents != sum(position.amount_cents for position in expected.positions):
            raise ValueError("the total is not the sum of the positions' amounts")
        last_day = expected.delivery_until or expected.delivery_from
        if not expected.delivery_from <= last_day <= expected.invoice_date:
            raise ValueError("the delivery dates run from first to last and end on or before the invoice date")
        invoice = body.invoice
        until = expected.delivery_until and expected.delivery_until.isoformat()
        if (invoice.invoiceDate, invoice.deliveryDate, invoice.deliveryDateUntil) != (
            expected.invoice_date.isoformat(),
            expected.delivery_from.isoformat(),
            until,
        ):
            raise ValueError("the request's dates differ from the invoice's")
        if (invoice.header, invoice.headText, invoice.footText, invoice.taxText) != (
            expected.header,
            expected.head_text,
            expected.foot_text,
            expected.tax_text,
        ):
            raise ValueError("the request's texts differ from the invoice's")
        if (invoice.contact.id, invoice.contactPerson.id) != (
            given.payer.sevdesk_contact_id,
            given.sevdesk.contact_person_id,
        ):
            raise ValueError("the request names another contact or contact person")
        dumped = self.model_dump(mode="json")
        for pending in self.pending:
            _resolve(dumped, pending.field)
        return self


def _unique(kind: str, keys: list[str]) -> list[str]:
    if len(set(keys)) != len(keys):
        raise ValueError(f"a {kind} key appears twice")
    return keys


def _cents(price: Euros) -> int:
    """A price's cents: ``Euros`` has exactly two decimals, so ``"30.00"`` reads as ``3000``."""
    return int(price.replace(".", ""))


def _resolve(dumped: object, path: str) -> None:
    nodes: list[object] = [dumped]
    for part in path.split("."):
        found: list[object] = []
        for node in nodes:
            if part == "*" and isinstance(node, list) and node:
                found.extend(node)
            elif part != "*" and isinstance(node, dict) and part in node:
                found.append(node[part])
            else:
                raise ValueError(f"pending field {path} is not in the scenario (* stands for the items of a list)")
        nodes = found
