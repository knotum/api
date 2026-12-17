"""The invoice a selection of one payer's lessons makes, planned from plain data (billing spec, "Pricing, charges and
invoices", "Family-visible texts"; decisions E, H and L).

Pure: plain data in, a frozen ``PlannedInvoice`` out - no session, no integration, no clock (money rule 7,
architecture test): ``as_of``, the moment of the preview or the create, is the caller's. Times are stored in UTC and
billed in ``Europe/Berlin``, daylight saving included (money rule 9): a lesson's day is the Berlin day of its start,
and its end is its start plus its minutes as an instant, read in Berlin. Three choices are the proposals of the golden
scenarios' open questions (Decide 1 to 3 of #450), each in one place: the positions' order (``_billing_order``), a
one-day delivery (``_delivery_range``) and the quantity's form (``money.QUARTER_HOUR_DIGITS``).

A top-up (SFP-2a, decision T) is planned the same way from its requested positions - a child, a subject, the minutes -
at each child's rate valid on the draft's Berlin day (``build_topup``); its positions' order is the proposal of
Decide 1 of the golden top-ups' PR (#472, ``topup_order``).
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import StrEnum
from uuid import UUID

from . import texts
from .berlin import BILLING_TIME_ZONE, berlin_day
from .money import amount_cents, quantity

TIME_TO_PAY_DAYS = 14
"""The payment term, the same for everyone (decision L)."""


class RateSource(StrEnum):
    """Where a position's rate comes from, so a preview can show it."""

    LESSON = "lesson"
    STUDENT = "student"
    DEFAULT = "default"


@dataclass(frozen=True, slots=True)
class ResolvedRate:
    cents_per_hour: int
    source: RateSource


@dataclass(frozen=True, slots=True)
class Price:
    """A lesson's rate with its source, and its amount: what a position freezes and what a read shows (decision AL)."""

    rate: ResolvedRate
    amount_cents: int


@dataclass(frozen=True, slots=True)
class StudentRate:
    """A student's ``billing.rate``: from ``valid_from`` on until the next one."""

    student_id: UUID
    valid_from: date
    cents_per_hour: int


@dataclass(frozen=True, slots=True)
class BillableLesson:
    """A billable lesson without an active charge, as stored."""

    lesson_id: UUID
    student_id: UUID
    subject: str
    starts_at: datetime
    minutes: int
    rate_cents_per_hour: int | None = None
    """The lesson's own rate (PD3); 0 is a rate, ``None`` none."""

    def __post_init__(self) -> None:
        # Aware arithmetic adds on the wall clock of its zone: only in UTC is the start plus the minutes the end.
        if self.starts_at.utcoffset() != timedelta(0):
            raise ValueError("a lesson starts at a time in UTC, as billing stores it")

    @property
    def ends_at(self) -> datetime:
        return self.starts_at + timedelta(minutes=self.minutes)


@dataclass(frozen=True, slots=True)
class Part:
    """A subject's sevDesk part and the name the preview read for it (PD4)."""

    id: int
    name: str


@dataclass(frozen=True, slots=True)
class PlannedPosition:
    """One lesson's position (decision H); the rate is frozen on it (decision F)."""

    lesson_id: UUID
    student_id: UUID
    part_id: int
    part_name: str
    description: str
    minutes: int
    quantity: str
    rate_cents_per_hour: int
    rate_source: RateSource
    amount_cents: int


@dataclass(frozen=True, slots=True)
class PlannedInvoice:
    """The invoice a preview shows and a create sends, texts as sevDesk receives them."""

    invoice_date: date
    delivery_from: date
    delivery_until: date | None
    """The last lesson's day; ``None`` when every lesson falls on ``delivery_from``."""
    header: str
    head_text: str
    foot_text: str
    tax_text: str
    time_to_pay_days: int
    positions: tuple[PlannedPosition, ...]

    @property
    def total_cents(self) -> int:
        return sum(position.amount_cents for position in self.positions)


def resolve_rate(lesson: BillableLesson, rates: Iterable[StudentRate], default_cents_per_hour: int) -> ResolvedRate:
    """The lesson's own rate, else its student's rate on the lesson's Berlin day (``rate_on``) (decision E)."""
    if lesson.rate_cents_per_hour is not None:
        return ResolvedRate(lesson.rate_cents_per_hour, RateSource.LESSON)
    return rate_on(lesson.student_id, berlin_day(lesson.starts_at), rates, default_cents_per_hour)


def rate_on(student_id: UUID, day: date, rates: Iterable[StudentRate], default_cents_per_hour: int) -> ResolvedRate:
    """The student's rate with the latest ``valid_from`` on or before ``day``, else the default (decision E)."""
    valid = [rate for rate in rates if rate.student_id == student_id and rate.valid_from <= day]
    if valid:
        return ResolvedRate(max(valid, key=lambda rate: rate.valid_from).cents_per_hour, RateSource.STUDENT)
    return ResolvedRate(default_cents_per_hour, RateSource.DEFAULT)


def price(lesson: BillableLesson, rates: Iterable[StudentRate], default_cents_per_hour: int) -> Price:
    """The lesson's price: ``amount_cents`` over ``resolve_rate``, the one way to a price - for a position, a lesson
    read and a quote alike."""
    return price_at(resolve_rate(lesson, rates, default_cents_per_hour), lesson.minutes)


def price_at(rate: ResolvedRate, minutes: int) -> Price:
    """The price of ``minutes`` at a rate ``resolve_rate`` gave: now (``price``), or before - the rate frozen on a
    charge that a correction books anew (money rule 2)."""
    return Price(rate, amount_cents(minutes, rate.cents_per_hour))


def position_description(lesson: BillableLesson, first_name: str | None = None) -> str:
    """``POSITION_DESCRIPTION`` for the lesson's Berlin start and end, ``POSITION_DESCRIPTION_WITH_NAME`` with a first
    name."""
    starts, ends = lesson.starts_at.astimezone(BILLING_TIME_ZONE), lesson.ends_at.astimezone(BILLING_TIME_ZONE)
    fields = [
        ("<Wt>", texts.WEEKDAYS[starts.weekday()]),
        ("<TT>", f"{starts.day:02d}"),
        ("<MM>", f"{starts.month:02d}"),
        ("<JJJJ>", f"{starts.year:04d}"),
        ("<HH:MM>", f"{starts.hour:02d}:{starts.minute:02d}"),
        ("<HH:MM>", f"{ends.hour:02d}:{ends.minute:02d}"),
    ]
    if first_name is None:
        return _fill(texts.POSITION_DESCRIPTION, fields)
    # The name goes in last, so nothing it holds is read as a placeholder.
    return _fill(texts.POSITION_DESCRIPTION_WITH_NAME, [*fields, ("<Vorname>", first_name)])


def build_invoice(
    lessons: Sequence[BillableLesson],
    *,
    rates: Iterable[StudentRate],
    default_cents_per_hour: int,
    first_names: Mapping[UUID, str],
    parts: Mapping[str, Part],
    as_of: datetime,
) -> PlannedInvoice:
    """The invoice for ``lessons``, one payer's selection: one position per lesson, each priced on its own.

    ``first_names`` holds each student's CRM first name, whole; a description names the child only when the invoice
    holds lessons of several children. ``parts`` maps a subject to its part. A lesson that has not ended ``as_of``, or
    whose subject has no part, is refused here as by the preview's blockers.
    """
    if not lessons:
        raise ValueError("an invoice needs a lesson")
    if any(lesson.ends_at > as_of for lesson in lessons):
        raise ValueError("a lesson that has not ended is never billed (decision L)")
    if any(lesson.subject not in parts for lesson in lessons):
        raise ValueError("a lesson's subject has no sevDesk part (PD4)")

    rates = tuple(rates)
    several_children = len({lesson.student_id for lesson in lessons}) > 1
    names = {lesson.lesson_id: first_names[lesson.student_id] if several_children else None for lesson in lessons}

    positions = []
    for lesson in sorted(lessons, key=lambda lesson: _billing_order(lesson, names[lesson.lesson_id])):
        priced = price(lesson, rates, default_cents_per_hour)
        part = parts[lesson.subject]
        positions.append(
            PlannedPosition(
                lesson_id=lesson.lesson_id,
                student_id=lesson.student_id,
                part_id=part.id,
                part_name=part.name,
                description=position_description(lesson, names[lesson.lesson_id]),
                minutes=lesson.minutes,
                quantity=quantity(lesson.minutes),
                rate_cents_per_hour=priced.rate.cents_per_hour,
                rate_source=priced.rate.source,
                amount_cents=priced.amount_cents,
            )
        )

    delivery_from, delivery_until = _delivery_range({berlin_day(lesson.starts_at) for lesson in lessons})
    return PlannedInvoice(
        invoice_date=berlin_day(as_of),
        delivery_from=delivery_from,
        delivery_until=delivery_until,
        header=texts.DOCUMENT_TITLE,
        head_text=texts.for_sevdesk(texts.HEAD_TEXT),
        foot_text=texts.for_sevdesk(texts.FOOT_TEXT),
        tax_text=texts.TAX_TEXT,
        time_to_pay_days=TIME_TO_PAY_DAYS,
        positions=tuple(positions),
    )


@dataclass(frozen=True, slots=True)
class TopupRequest:
    """A top-up's position as requested, or as ``billing.topup_position`` stores it: a child, a subject's label of
    ``SEVDESK__PART_IDS`` and the minutes bought."""

    student_id: UUID
    subject: str
    minutes: int


@dataclass(frozen=True, slots=True)
class PlannedTopupPosition:
    """One child's and subject's position of a top-up (decision T): no lesson and no date; the rate frozen on it."""

    student_id: UUID
    subject: str
    part_id: int
    part_name: str
    description: str
    minutes: int
    quantity: str
    rate_cents_per_hour: int
    rate_source: RateSource
    amount_cents: int


@dataclass(frozen=True, slots=True)
class PlannedTopup:
    """The top-up invoice a preview shows and a create sends, texts as sevDesk receives them; its delivery date is the
    day of the draft (Q15), with no range."""

    invoice_date: date
    delivery_from: date
    delivery_until: None
    header: str
    head_text: str
    foot_text: str
    tax_text: str
    time_to_pay_days: int
    positions: tuple[PlannedTopupPosition, ...]

    @property
    def total_cents(self) -> int:
        return sum(position.amount_cents for position in self.positions)


def topup_price(position: TopupRequest, rates: Iterable[StudentRate], default_cents_per_hour: int, day: date) -> Price:
    """A top-up position's price: ``amount_cents`` over the child's rate on the draft's Berlin day ``day``. A top-up
    bills no lesson, so no lesson's own rate applies."""
    return price_at(rate_on(position.student_id, day, rates, default_cents_per_hour), position.minutes)


def topup_order(position: TopupRequest, first_names: Mapping[UUID, str]) -> tuple[str, str, str]:
    """By the child's first name, then the subject's label (Decide 1 of #472, its proposal): the request's order and
    the stored rows' alike, so a proposal comes back in the order its top-up was sent. The student id only orders two
    children with one first name."""
    return first_names[position.student_id], position.subject, str(position.student_id)


def build_topup(
    positions: Sequence[TopupRequest],
    *,
    rates: Iterable[StudentRate],
    default_cents_per_hour: int,
    first_names: Mapping[UUID, str],
    parts: Mapping[str, Part],
    as_of: datetime,
) -> PlannedTopup:
    """The top-up for ``positions``, one per child and subject, each priced at its child's rate on the Berlin day of
    ``as_of`` (``topup_price``).

    ``first_names`` holds each child's CRM first name, whole; a description names the child only when the top-up holds
    several children. A subject without a part is refused here as by the preview's blocker; whether the minutes and
    the total are allowed is the service's check (``topups.py``)."""
    if not positions:
        raise ValueError("a top-up needs a position")
    if any(position.subject not in parts for position in positions):
        raise ValueError("a position's subject has no sevDesk part (PD4)")

    rates = tuple(rates)
    day = berlin_day(as_of)
    several_children = len({position.student_id for position in positions}) > 1
    planned = []
    for position in sorted(positions, key=lambda position: topup_order(position, first_names)):
        priced = topup_price(position, rates, default_cents_per_hour, day)
        part = parts[position.subject]
        planned.append(
            PlannedTopupPosition(
                student_id=position.student_id,
                subject=position.subject,
                part_id=part.id,
                part_name=part.name,
                description=topup_description(first_names[position.student_id] if several_children else None),
                minutes=position.minutes,
                quantity=quantity(position.minutes),
                rate_cents_per_hour=priced.rate.cents_per_hour,
                rate_source=priced.rate.source,
                amount_cents=priced.amount_cents,
            )
        )
    return PlannedTopup(
        invoice_date=day,
        delivery_from=day,
        delivery_until=None,
        header=texts.DOCUMENT_TITLE,
        head_text=texts.for_sevdesk(texts.HEAD_TEXT),
        foot_text=texts.for_sevdesk(texts.FOOT_TEXT),
        tax_text=texts.TAX_TEXT,
        time_to_pay_days=TIME_TO_PAY_DAYS,
        positions=tuple(planned),
    )


def topup_description(first_name: str | None = None) -> str:
    """``TOPUP_POSITION_DESCRIPTION``, ``TOPUP_POSITION_DESCRIPTION_WITH_NAME`` with a first name (M4)."""
    if first_name is None:
        return texts.TOPUP_POSITION_DESCRIPTION
    return _fill(texts.TOPUP_POSITION_DESCRIPTION_WITH_NAME, [("<Vorname>", first_name)])


def _billing_order(lesson: BillableLesson, first_name: str | None) -> tuple[datetime, str, str]:
    """By start, children interleaved; equal starts by the child's first name (Decide 1 of #450, its proposal). The
    student id only fixes the order of two children with one first name; one student has one lesson per start."""
    return lesson.starts_at, first_name or "", str(lesson.student_id)


def _delivery_range(days: set[date]) -> tuple[date, date | None]:
    """The first and the last lesson's day (decision L); lessons on one day give that day alone (Decide 2 of #450,
    its proposal)."""
    first, last = min(days), max(days)
    return first, (last if last != first else None)


def _fill(template: str, fields: Iterable[tuple[str, str]]) -> str:
    """Each placeholder of ``fields`` replaced in turn, at its first place in ``template``."""
    for placeholder, value in fields:
        if placeholder not in template:
            raise ValueError(f"the template holds no {placeholder}")
        template = template.replace(placeholder, value, 1)
    return template
