"""The golden credit statements of billing (SFP-1c): synthetic entries and charges of one credit account, and its
statement worked out by hand.

Every ``statements/*.json`` is one scenario: the account's credit entries (``billing.prepaid_entry``), its lessons and
their charges (``billing.lesson_charge``) as stored, and the statement ``GET /prepaid-accounts/{account_id}/statement``
must answer - by default, and with the voided rows (``include_voided``). Every expected value was worked out by hand
from the spec's [Credit accounts](../../../docs/specs/billing.md#credit-accounts), never by code: a lesson's ``notes``
give its Berlin day, a charge's ``notes`` its arithmetic in integer cents, a section's ``notes`` its running balance.

The statement as the spec describes it, and as these files spell it out:

- A row is a credit entry (``topup``, ``adjustment``) or a lesson's charge (``lesson``). Rows are ordered by day - an
  entry's ``effective_on``, a charge's lesson's Berlin day -, credits before lessons on the same day, then
  ``created_at``, then id. An entry is a credit whatever its sign: a negative adjustment sorts with the credits.
- A row's ``amount_cents`` is signed: an entry's amount as stored, a lesson's charge negated. Its ``balance_cents`` is
  the running balance after it; a voided row counts nothing, so its balance is the one before it.
- Each active top-up starts a section: the carry-over (the balance before it), the top-up, the rows up to the next
  active top-up, the lessons per child (active charges only), and the remainder (the balance after the section's last
  row). A negative remainder is the next section's carry-over. Rows before the first active top-up form a section
  without a top-up, carried over from 0, if at least one of them is active; with none there is none.
- Voided rows show only on request. They sort like active rows and start no section - a voided top-up neither -, so
  sections, lessons per child, remainders and the balance are the same with and without them. Voided rows before the
  first active top-up with no active row among them lead the first section's rows, before its top-up in the order,
  each with the carry-over as its balance. An account without any active row has one section without a top-up, which
  holds its voided rows.

The maintainer settled the presentation on 2026-12-21: rows in day order with the running balance, and a section per
active top-up with its carry-over, the lessons per child and the remainder. The files themselves still await the
maintainer's sign-off.

These models check the shape and that the parts agree - every key resolves, each row's balance follows from the one
before, a remainder is the next carry-over, the lessons per child add up -; they compute no expected value. A scenario
changes only in a PR of its own, never together with money logic (money rule 11). A field named in ``pending`` holds
the proposal of an open question of the PR that brought it, and is not signed off.
"""

from datetime import date, timedelta
from typing import Annotated, Literal, Self, get_args

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from tests.billing.scenarios.schema import CentsPerHour, Key, Minutes, Pending, Text, _resolve, _unique

StatementCase = Literal[
    "sections, each started by a top-up",
    "credits before lessons on the same day",
    "the same day by creation time",
    "lessons per child",
    "a negative carry-over",
    "rows before the first top-up",
    "positive and negative adjustments",
    "a voided charge and its rebooking",
    "a voided adjustment",
    "a voided top-up",
    "a lesson's Berlin day after midnight",
    "a lesson's Berlin day after midnight in summer time",
    "only voided rows before the first top-up",
]
"""The set SFP-1c's acceptance criteria name, spelled out; together the scenarios cover every case."""
STATEMENT_CASES = frozenset(get_args(StatementCase))


def _utc(value: AwareDatetime) -> AwareDatetime:
    if value.utcoffset() != timedelta(0):
        raise ValueError("a time is given in UTC, as billing stores it")
    return value


Utc = Annotated[AwareDatetime, AfterValidator(_utc)]
Cents = Annotated[int, Field(ge=0)]
SignedCents = int
InvoiceNumber = Annotated[str, Field(pattern=r"^RE-9[0-9]{3}$")]
"""A synthetic sevDesk invoice number; none belongs to a real account."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


# --- Input: what the account holds -------------------------------------------------------------------------------


class Student(_Strict):
    key: Key
    firstname: Text
    lastname: Text


class Account(_Strict):
    opened_on: date
    """The payer's account; the payer pays for every student of the scenario."""


class Voiding(_Strict):
    voided_at: Utc
    void_reason: Text


class Entry(_Strict):
    """A ``billing.prepaid_entry`` as stored: a top-up names its invoice's number, an adjustment its note (PD12)."""

    key: Key
    kind: Literal["topup", "adjustment"]
    amount_cents: SignedCents
    effective_on: date
    invoice_number: InvoiceNumber | None = None
    note: Text | None = None
    created_at: Utc
    voided: Voiding | None = None

    @model_validator(mode="after")
    def _as_the_database_holds_it(self) -> Self:
        if self.kind == "topup" and (self.amount_cents <= 0 or self.invoice_number is None or self.note is not None):
            raise ValueError(f"entry {self.key}: a top-up is above 0 and names its invoice, without a note")
        if self.kind == "adjustment" and (self.amount_cents == 0 or self.note is None or self.invoice_number):
            raise ValueError(f"entry {self.key}: an adjustment is not 0 and carries a note, without an invoice")
        return self


class Lesson(_Strict):
    key: Key
    student: Key
    subject: Text
    starts_at: Utc
    minutes: Minutes
    notes: Text
    """Its Berlin day."""


class Charge(_Strict):
    """A ``billing.lesson_charge`` on the account as stored: student, minutes and rate frozen at the charge."""

    key: Key
    lesson: Key
    student: Key
    minutes: Minutes
    rate_cents_per_hour: CentsPerHour
    amount_cents: Cents
    created_at: Utc
    voided: Voiding | None = None
    notes: Text
    """Its arithmetic in integer cents."""


class Input(_Strict):
    account: Account
    students: tuple[Student, ...]
    entries: tuple[Entry, ...]
    lessons: tuple[Lesson, ...]
    charges: tuple[Charge, ...]


# --- Expected: the statement -------------------------------------------------------------------------------------


class Row(_Strict):
    row: Key
    """An entry's or a charge's key."""
    day: date
    amount_cents: SignedCents
    balance_cents: SignedCents
    voided: bool


class Child(_Strict):
    student: Key
    lesson_count: Annotated[int, Field(gt=0)]
    minutes: Minutes
    amount_cents: Cents


class Section(_Strict):
    carry_over_cents: SignedCents
    topup: Row | None
    rows: tuple[Row, ...]
    children: tuple[Child, ...]
    """By the student's name, then id; the scenarios' names sort by their keys."""
    remainder_cents: SignedCents
    notes: Text


class Statement(_Strict):
    balance_cents: SignedCents
    sections: tuple[Section, ...]


class StatementScenario(_Strict):
    id: Text
    title: Text
    notes: Text
    covers: tuple[StatementCase, ...]
    input: Input
    expected: Statement
    """The statement by default: active rows only."""
    expected_with_voided: Statement
    """The statement with ``include_voided``."""
    pending: tuple[Pending, ...] = ()

    @model_validator(mode="after")
    def _parts_agree(self) -> Self:
        given = self.input
        students = set(_unique("student", [student.key for student in given.students]))
        _unique("row", [*(entry.key for entry in given.entries), *(charge.key for charge in given.charges)])
        lessons = set(_unique("lesson", [lesson.key for lesson in given.lessons]))
        for owner in [*given.lessons, *given.charges]:
            if owner.student not in students:
                raise ValueError(f"student {owner.student} is not among the scenario's students")
        for charge in given.charges:
            if charge.lesson not in lessons:
                raise ValueError(f"charge {charge.key}: lesson {charge.lesson} is not among the scenario's lessons")
        active_charges = [charge for charge in given.charges if not charge.voided]
        if len({charge.lesson for charge in active_charges}) != len(active_charges):
            raise ValueError("a lesson has one active charge at most (money rule 5)")
        for with_voided, statement in ((False, self.expected), (True, self.expected_with_voided)):
            _agrees(statement, given, with_voided=with_voided)
        if _without_voided(self.expected_with_voided) != _without_voided(self.expected):
            raise ValueError("the statement with its voided rows is the default one plus those rows, nothing else")
        dumped = self.model_dump(mode="json")
        for pending in self.pending:
            _resolve(dumped, pending.field)
        return self


def _agrees(statement: Statement, given: Input, *, with_voided: bool) -> None:
    """Every row once - the voided ones only ``with_voided`` -, each a copy of what is stored, each balance following
    from the one before, and the lessons per child the sum of the section's active charges."""
    entries = {entry.key: entry for entry in given.entries}
    charges = {charge.key: charge for charge in given.charges}
    stored = {*(key for key, entry in entries.items() if with_voided or not entry.voided)}
    stored |= {key for key, charge in charges.items() if with_voided or not charge.voided}
    any_active = any(entry.voided is None for entry in entries.values()) or any(
        charge.voided is None for charge in charges.values()
    )
    shown = [row for section in statement.sections for row in _rows(section)]
    if sorted(_unique("statement row", [row.row for row in shown])) != sorted(stored):
        raise ValueError(f"the statement {'with' if with_voided else 'without'} voided rows shows another set of rows")
    balance = 0
    for number, section in enumerate(statement.sections):
        if section.carry_over_cents != balance:
            raise ValueError(f"section {number}: the carry-over is not the balance before it")
        if section.topup is not None and (section.topup.voided or entries[section.topup.row].kind != "topup"):
            raise ValueError(f"section {number}: only an active top-up starts a section")
        if number > 0 and section.topup is None:
            raise ValueError(f"section {number}: only the first section is without a top-up")
        if section.topup is None and any_active and all(row.voided for row in section.rows):
            raise ValueError(f"section {number}: a section without a top-up holds an active row")
        if any(row.row in entries and entries[row.row].kind == "topup" and not row.voided for row in section.rows):
            raise ValueError(f"section {number}: an active top-up inside a section starts the next one")
        children: dict[str, list[int]] = {}
        for row in _in_order(section, entries, charges, first=number == 0):
            entry, charge = entries.get(row.row), charges.get(row.row)
            voiding = entry.voided if entry is not None else charges[row.row].voided
            if row.voided != (voiding is not None):
                raise ValueError(f"row {row.row}: voided differs from what is stored")
            if entry is not None and (row.amount_cents, row.day) != (entry.amount_cents, entry.effective_on):
                raise ValueError(f"row {row.row}: amount or day differ from the entry's")
            if charge is not None and row.amount_cents != -charge.amount_cents:
                raise ValueError(f"row {row.row}: a lesson's row is its charge negated")
            balance += 0 if row.voided else row.amount_cents
            if row.balance_cents != balance:
                raise ValueError(f"row {row.row}: the running balance does not follow from the row before")
            if charge is not None and not row.voided:
                totals = children.setdefault(charge.student, [0, 0, 0])
                totals[0], totals[1], totals[2] = (
                    totals[0] + 1,
                    totals[1] + charge.minutes,
                    totals[2] + charge.amount_cents,
                )
        if section.remainder_cents != balance:
            raise ValueError(f"section {number}: the remainder is not the balance after its last row")
        listed = {child.student: [child.lesson_count, child.minutes, child.amount_cents] for child in section.children}
        if listed != children or [child.student for child in section.children] != sorted(listed):
            raise ValueError(f"section {number}: the lessons per child are not its active charges, by name")
    if statement.balance_cents != balance:
        raise ValueError("the balance is not the last remainder")


def _rows(section: Section) -> tuple[Row, ...]:
    return (*([section.topup] if section.topup else []), *section.rows)


def _in_order(section: Section, entries: dict[str, Entry], charges: dict[str, Charge], *, first: bool) -> list[Row]:
    """A section's rows in the statement's order: its top-up first, but for the voided rows that lead the first
    section's rows because they come before its top-up."""
    if section.topup is None:
        return list(section.rows)

    def order(row: Row) -> tuple[date, int, AwareDatetime]:
        stored = entries[row.row] if row.row in entries else charges[row.row]
        return row.day, 0 if row.row in entries else 1, stored.created_at

    before = [row for row in section.rows if order(row) < order(section.topup)]
    if before and (not first or not all(row.voided for row in before) or list(section.rows[: len(before)]) != before):
        raise ValueError("only voided rows lead the first section, before its top-up")
    return [*before, section.topup, *section.rows[len(before) :]]


def _without_voided(statement: Statement) -> dict[str, object]:
    """The statement without its voided rows and its notes."""
    dumped = statement.model_dump(exclude={"sections": {"__all__": {"notes"}}})
    for section in dumped["sections"]:
        section["rows"] = [row for row in section["rows"] if not row["voided"]]
    return dumped
