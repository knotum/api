"""The statement of a credit account (billing spec, "Credit accounts", decisions S and U, PD12; SFP-1c).

A row is a credit entry (``topup``, ``adjustment``) or a lesson's charge on the account (``lesson``). The rows are
ordered by day - an entry's ``effective_on``, a charge's lesson's Berlin day -, credits before lessons on the same day,
then ``created_at``, then id; a running balance follows them. Both are computed in one SQL statement over the stored
rows: no column stores a balance (money rule 6), and a voided row counts nothing, so its balance is the one before it.

Each active top-up starts a section: the carry-over (the balance before it), the top-up, the rows up to the next active
top-up, the lessons per child (the active charges' count, minutes and cents) and the remainder (the balance after the
section's last row). Rows before the first active top-up form a section without a top-up, carried over from 0, if at
least one of them is active. A negative remainder is the next section's carry-over. Voided rows show only on request:
they sort like active rows and start no section - a voided top-up neither. Voided rows before the first active top-up,
with no active row among them, lead the first section's rows, each showing the carry-over; an account without any
active row has one section without a top-up. The sections are cut from every row and the voided ones dropped after,
so sections, sums and the balance are the same with them and without.
The golden statements in ``tests/billing/scenarios/statements/`` spell this out.

A top-up row carries its invoice's payment badge - the display state on the Berlin day of the read
(``payment_state.py``), of which ``paid`` and ``partly_paid`` are sevDesk's status 1000 and 750 - and whether it is
still owed more than 14 days after its invoice date (SFP-2b).
"""

import enum
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime

from sqlalchemy import (
    UUID,
    Boolean,
    Date,
    DateTime,
    Integer,
    Text,
    case,
    cast,
    false,
    func,
    literal,
    null,
    select,
    union_all,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db.models import Invoice, Lesson, LessonCharge, PrepaidAccount, PrepaidEntry
from app.services.crm.names import display_names

from .berlin import BILLING_TIME_ZONE, berlin_day
from .errors import PrepaidAccountNotFoundError
from .payment_state import DisplayState, display_state_expression, unpaid_too_long_expression


class StatementRowKind(enum.StrEnum):
    TOPUP = "topup"
    """A top-up invoice's credit."""
    ADJUSTMENT = "adjustment"
    """A manual correction with its note (PD12)."""
    LESSON = "lesson"
    """A lesson's charge on the account."""


_CREDIT, _DEBIT = 0, 1
"""On one day the credits come before the lessons."""


@dataclass(frozen=True, slots=True)
class StatementRow:
    kind: StatementRowKind
    id: uuid.UUID
    """The entry's id, or the charge's."""
    day: date
    amount_cents: int
    """Signed: an entry's amount as stored, a lesson's charge negated."""
    balance_cents: int
    """The running balance after the row; a voided row's is the one before it."""
    created_at: datetime
    voided_at: datetime | None
    void_reason: str | None
    note: str | None
    """An adjustment's note."""
    invoice_id: uuid.UUID | None
    invoice_number: str | None
    """A top-up's sevDesk invoice number, once it has one."""
    invoice_display_state: DisplayState | None
    """A top-up's payment badge: its invoice's display state on the Berlin day of the read; ``None`` for any other
    row."""
    unpaid_over_14_days: bool
    """A top-up still owed more than 14 days after its invoice date."""
    lesson_id: uuid.UUID | None
    student_id: uuid.UUID | None
    """The student frozen on the charge."""
    student_name: str | None
    subject: str | None
    starts_at: datetime | None
    minutes: int | None
    """The minutes frozen on the charge."""
    rate_cents_per_hour: int | None
    """The rate frozen on the charge."""


@dataclass(frozen=True, slots=True)
class ChildLessons:
    """The active charges of one child in a section."""

    student_id: uuid.UUID
    student_name: str
    lesson_count: int
    minutes: int
    amount_cents: int
    """Positive: what the lessons cost."""


@dataclass(frozen=True, slots=True)
class StatementSection:
    carry_over_cents: int
    topup: StatementRow | None
    """The active top-up that starts the section; ``None`` for the rows before the first one."""
    rows: tuple[StatementRow, ...]
    """The section's other rows, in the statement's order; the first section's may begin with voided rows that come
    before its top-up."""
    children: tuple[ChildLessons, ...]
    """By name, then id."""
    remainder_cents: int


@dataclass(frozen=True, slots=True)
class Statement:
    account: PrepaidAccount
    balance_cents: int
    sections: tuple[StatementSection, ...]


async def prepaid_statement(
    session: AsyncSession, account_id: uuid.UUID, *, now: datetime, include_voided: bool = False
) -> Statement:
    """The account's statement read at ``now``, in sections, at three statements: the account, the rows with their
    running balance, and the students' names. Voided rows only ``include_voided``. An unknown id is
    ``PrepaidAccountNotFoundError``."""
    account = await session.scalar(
        select(PrepaidAccount).where(PrepaidAccount.id == account_id).execution_options(populate_existing=True)
    )
    if account is None:
        raise PrepaidAccountNotFoundError(f"No credit account with id {account_id}")
    rows = await _rows(session, account_id, today=berlin_day(now))
    names = await display_names(session, {row.student_id for row in rows if row.student_id is not None})
    named = [row if row.student_id is None else replace(row, student_name=names[row.student_id]) for row in rows]
    sections = _sections(named)
    if not include_voided:
        sections = [replace(section, rows=_active(section.rows)) for section in sections]
    return Statement(account, sections[-1].remainder_cents if sections else 0, tuple(sections))


async def _rows(session: AsyncSession, account_id: uuid.UUID, *, today: date) -> list[StatementRow]:
    """Every row of the account, the voided ones too, in the statement's order with the running balance, in one
    statement; a top-up's payment badge as of the Berlin day ``today``."""
    topup = PrepaidEntry.invoice_id.is_not(None)
    entries = (
        select(
            PrepaidEntry.id.label("id"),
            cast(PrepaidEntry.kind, Text).label("kind"),
            PrepaidEntry.effective_on.label("day"),
            literal(_CREDIT).label("rank"),
            PrepaidEntry.created_at.label("created_at"),
            PrepaidEntry.amount_cents.label("amount_cents"),
            PrepaidEntry.voided_at.label("voided_at"),
            PrepaidEntry.void_reason.label("void_reason"),
            PrepaidEntry.note.label("note"),
            PrepaidEntry.invoice_id.label("invoice_id"),
            Invoice.sevdesk_number.label("invoice_number"),
            case((topup, display_state_expression(today)), else_=cast(null(), Text)).label("invoice_display_state"),
            case((topup, unpaid_too_long_expression(today)), else_=false()).label("unpaid_over_14_days"),
            literal(None, UUID(as_uuid=True)).label("lesson_id"),
            literal(None, UUID(as_uuid=True)).label("student_id"),
            literal(None, Text).label("subject"),
            literal(None, DateTime(timezone=True)).label("starts_at"),
            literal(None, Integer).label("minutes"),
            literal(None, Integer).label("rate_cents_per_hour"),
        )
        .outerjoin(Invoice, Invoice.id == PrepaidEntry.invoice_id)
        .where(PrepaidEntry.prepaid_account_id == account_id)
    )
    charges = (
        select(
            LessonCharge.id,
            literal(StatementRowKind.LESSON.value, Text),
            cast(func.timezone(BILLING_TIME_ZONE.key, Lesson.starts_at), Date),
            literal(_DEBIT),
            LessonCharge.created_at,
            -LessonCharge.amount_cents,
            LessonCharge.voided_at,
            LessonCharge.void_reason,
            literal(None, Text),
            literal(None, UUID(as_uuid=True)),
            literal(None, Text),
            literal(None, Text),
            literal(False, Boolean),
            LessonCharge.lesson_id,
            LessonCharge.student_party_id,
            Lesson.subject,
            Lesson.starts_at,
            LessonCharge.minutes,
            LessonCharge.rate_cents_per_hour,
        )
        .join(Lesson, Lesson.id == LessonCharge.lesson_id)
        .where(LessonCharge.prepaid_account_id == account_id)
    )
    every = union_all(entries, charges).subquery("every_row")
    order = (every.c.day, every.c.rank, every.c.created_at, every.c.id)
    counted = case((every.c.voided_at.is_(None), every.c.amount_cents), else_=0)
    running = select(every, func.sum(counted).over(order_by=order).label("balance_cents"))
    result = await session.execute(running.order_by(*order))
    return [
        StatementRow(
            kind=StatementRowKind(row.kind),
            id=row.id,
            day=row.day,
            amount_cents=row.amount_cents,
            balance_cents=row.balance_cents,
            created_at=row.created_at,
            voided_at=row.voided_at,
            void_reason=row.void_reason,
            note=row.note,
            invoice_id=row.invoice_id,
            invoice_number=row.invoice_number,
            invoice_display_state=row.invoice_display_state and DisplayState(row.invoice_display_state),
            unpaid_over_14_days=row.unpaid_over_14_days,
            lesson_id=row.lesson_id,
            student_id=row.student_id,
            student_name=None,
            subject=row.subject,
            starts_at=row.starts_at,
            minutes=row.minutes,
            rate_cents_per_hour=row.rate_cents_per_hour,
        )
        for row in result
    ]


@dataclass
class _Open:
    carry_over_cents: int
    topup: StatementRow | None
    rows: list[StatementRow] = field(default_factory=list)
    remainder_cents: int = 0


def _sections(rows: Sequence[StatementRow]) -> list[StatementSection]:
    """Cut every ordered row, the voided ones too, into sections at each active top-up. Voided rows before the first
    section wait for it; without any active row they make the one section."""
    opened: list[_Open] = []
    leading: list[StatementRow] = []
    balance = 0
    for row in rows:
        if row.kind is StatementRowKind.TOPUP and row.voided_at is None:
            opened.append(_Open(balance, row, leading))
            leading = []
        elif opened:
            opened[-1].rows.append(row)
        elif row.voided_at is None:
            opened.append(_Open(0, None, [*leading, row]))
            leading = []
        else:
            leading.append(row)
        balance = row.balance_cents
        if opened:
            opened[-1].remainder_cents = balance
    if leading:
        opened.append(_Open(0, None, leading))
    return [
        StatementSection(
            section.carry_over_cents,
            section.topup,
            tuple(section.rows),
            _children(section.rows),
            section.remainder_cents,
        )
        for section in opened
    ]


def _active(rows: Sequence[StatementRow]) -> tuple[StatementRow, ...]:
    return tuple(row for row in rows if row.voided_at is None)


def _children(rows: Sequence[StatementRow]) -> tuple[ChildLessons, ...]:
    """The active charges among ``rows`` per child, by name, then id."""
    totals: dict[uuid.UUID, list[int]] = {}
    names: dict[uuid.UUID, str] = {}
    for row in rows:
        if row.kind is StatementRowKind.LESSON and row.voided_at is None:
            assert row.student_id is not None and row.student_name is not None and row.minutes is not None
            count, minutes, cents = totals.get(row.student_id, (0, 0, 0))
            totals[row.student_id] = [count + 1, minutes + row.minutes, cents - row.amount_cents]
            names[row.student_id] = row.student_name
    children = (ChildLessons(student, names[student], *totals[student]) for student in totals)
    return tuple(sorted(children, key=lambda child: (child.student_name, child.student_id)))
