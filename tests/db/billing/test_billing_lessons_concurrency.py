"""Overlapping writes answer by a service rule, never by a database constraint as a 500, and lose nothing.

This needs two real transactions, so it cannot run on the rolled-back ``session`` fixture: it commits, and removes
what it created.
"""

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import delete, select, text

from app.core.db import Database
from app.core.db.models import (
    Invoice,
    InvoiceKind,
    InvoiceState,
    Lesson,
    LessonCharge,
    LessonStatus,
    Party,
    PreferredMeetingTool,
    PrepaidAccount,
    PrepaidEntry,
)
from app.services.billing import lessons, prepaid
from app.services.billing.errors import (
    LessonAlreadyExistsError,
    LessonChargedError,
    PrepaidAccountChargedAheadError,
    PrepaidAccountClosedError,
    PrepaidAccountNotSettledError,
    UnknownStudentError,
)
from app.services.billing.prepaid import balance_cents, open_prepaid_account
from app.services.crm import parties, persons
from app.services.crm.inputs import StudentRoleData
from tests.db.billing.charge_support import CHARGING, charge

pytestmark = pytest.mark.db

START = datetime(2026, 3, 29, 0, 30, tzinfo=UTC)
PRINCIPAL = {"principal_type": "application", "principal_id": "operator"}


@pytest.fixture
async def students(db: Database) -> AsyncIterator[list[uuid.UUID]]:
    """Two committed synthetic students; afterwards their charges, invoices, credit accounts, lessons and whatever is
    left of them are removed."""
    async with db.session() as setup:
        created = [
            await persons.create_person(
                setup,
                firstname="Race",
                lastname=lastname,
                student=StudentRoleData(preferred_meeting_tool=PreferredMeetingTool.DISCORD),
            )
            for lastname in ("A", "B")
        ]
    ids = [party.id for party in created]
    try:
        yield ids
    finally:
        async with db.session() as cleanup:
            await cleanup.execute(delete(LessonCharge).where(LessonCharge.student_party_id.in_(ids)))
            accounts = select(PrepaidAccount.id).where(PrepaidAccount.payer_party_id.in_(ids))
            await cleanup.execute(delete(PrepaidEntry).where(PrepaidEntry.prepaid_account_id.in_(accounts)))
            await cleanup.execute(delete(Invoice).where(Invoice.payer_party_id.in_(ids)))
            await cleanup.execute(delete(PrepaidAccount).where(PrepaidAccount.payer_party_id.in_(ids)))
            await cleanup.execute(delete(Lesson).where(Lesson.student_party_id.in_(ids)))
            await cleanup.execute(delete(Party).where(Party.id.in_(ids)))


async def _add(session, student_id: uuid.UUID) -> Lesson:
    return await lessons.create_lesson(
        session, student_id=student_id, subject="Mathe", starts_at=START, minutes=60, charging=CHARGING
    )


async def test_an_overlapping_add_of_the_same_lesson_waits_and_then_is_lesson_already_exists(
    db: Database, students: list[uuid.UUID]
):
    student = students[0]
    first, second = db.session_factory(), db.session_factory()
    try:
        # The first request has added the lesson but not committed yet ...
        await _add(first, student)
        # ... when the retry arrives: no check-then-insert lets it pass, it waits on uq_lesson_student_start.
        retry = asyncio.create_task(_add(second, student))
        await asyncio.sleep(0.5)
        assert not retry.done(), "the retry waits for the first request"

        await first.commit()
        with pytest.raises(LessonAlreadyExistsError):
            await asyncio.wait_for(retry, timeout=10)
    finally:
        await first.close()
        await second.close()


@pytest.mark.parametrize("write", ["add", "move"])
async def test_a_write_naming_a_student_whose_delete_is_under_way_waits_and_then_is_unknown_student(
    db: Database, students: list[uuid.UUID], write: str
):
    """The add (or the move to that student) waits for the delete and finds no party: `unknown_student`, not the
    foreign key's 500."""
    kept, deleted = students
    async with db.session() as setup:
        lesson_id = (await _add(setup, kept)).id

    async def name_the_deleted_student(session):
        if write == "add":
            return await _add(session, deleted)
        return await lessons.update_lesson(session, lesson_id, student_id=deleted, charging=CHARGING)

    deleting, writing = db.session_factory(), db.session_factory()
    try:
        # The delete has removed the party but not committed yet ...
        await parties.delete_party(deleting, deleted)
        # ... when the write arrives: it waits on the party's lock instead of reading the party it still sees.
        pending = asyncio.create_task(name_the_deleted_student(writing))
        await asyncio.sleep(0.5)
        assert not pending.done(), "the write waits for the delete"

        await deleting.commit()
        with pytest.raises(UnknownStudentError):
            await asyncio.wait_for(pending, timeout=10)
    finally:
        await deleting.close()
        await writing.close()


async def test_an_overlapping_patch_waits_and_then_starts_from_the_others_row(db: Database, students: list[uuid.UUID]):
    """Without the lesson's row lock the second PATCH would compute its changes from the stale row and lose its
    explicit `billable: true`."""
    async with db.session() as setup:
        lesson_id = (await _add(setup, students[0])).id
        await lessons.update_lesson(setup, lesson_id, status=LessonStatus.HELD, charging=CHARGING)

    first, second = db.session_factory(), db.session_factory()
    try:
        # Goodwill on the held lesson, not committed yet ...
        await lessons.update_lesson(first, lesson_id, billable=False, charging=CHARGING)
        # ... when the maintainer bills it as a late cancellation.
        overlapping = asyncio.create_task(
            lessons.update_lesson(second, lesson_id, status=LessonStatus.CANCELLED, billable=True, charging=CHARGING)
        )
        await asyncio.sleep(0.5)
        assert not overlapping.done(), "the second PATCH waits for the first"

        await first.commit()
        await asyncio.wait_for(overlapping, timeout=10)
        await second.commit()
    finally:
        await first.close()
        await second.close()

    async with db.session(write=False) as check:
        row = (await check.execute(select(Lesson.status, Lesson.billable).where(Lesson.id == lesson_id))).one()
    assert tuple(row) == (LessonStatus.CANCELLED, True)


async def test_an_edit_overlapping_a_charge_insert_waits_and_then_is_lesson_charged(
    db: Database, students: list[uuid.UUID]
):
    """The edit checks for a charge only once it holds the lesson `FOR UPDATE`, which the charge's foreign key
    blocks: a charge committed meanwhile is seen, and its frozen price never drifts from the lesson (money rule 2)."""
    async with db.session() as setup:
        lesson_id = (await _add(setup, students[0])).id
        await lessons.update_lesson(setup, lesson_id, status=LessonStatus.HELD, charging=CHARGING)

    charging, editing = db.session_factory(), db.session_factory()
    try:
        # The charge is inserted, not committed yet ...
        await charge(charging, lesson_id)
        # ... when the edit arrives: it waits on the lesson's lock instead of checking before it.
        pending = asyncio.create_task(
            lessons.update_lesson(editing, lesson_id, note="Synthetic note", charging=CHARGING)
        )
        await asyncio.sleep(0.5)
        assert not pending.done(), "the edit waits for the charge"

        await charging.commit()
        with pytest.raises(LessonChargedError):
            await asyncio.wait_for(pending, timeout=10)
    finally:
        await charging.close()
        await editing.close()


# A wrong lock mode makes the second transaction wait: it fails after this instead of hanging.
LOCK_TIMEOUT = text("SET LOCAL lock_timeout = '1s'")
# The lock the CRM's `saved` takes on every party it touches.
NO_KEY_UPDATE = text("SELECT id FROM core.party WHERE id = :party_id FOR NO KEY UPDATE")


async def test_the_student_lock_blocks_neither_another_lesson_write_nor_a_crm_write(
    db: Database, students: list[uuid.UUID]
):
    """A lesson write holds its student `FOR KEY SHARE`, the weakest lock that keeps `delete_party` out: a second
    lesson write naming the same student and the CRM's `FOR NO KEY UPDATE` are granted at once."""
    student = students[0]
    holding, other, crm = db.session_factory(), db.session_factory(), db.session_factory()
    try:
        # The first lesson write holds the student's lock, not committed ...
        await _add(holding, student)
        for session in (other, crm):
            await session.execute(LOCK_TIMEOUT)

        # ... and neither a second lesson write naming the student nor a CRM write on it waits.
        await lessons.create_lesson(
            other,
            student_id=student,
            subject="Mathe",
            starts_at=START + timedelta(days=7),
            minutes=60,
            charging=CHARGING,
        )
        assert await crm.scalar(NO_KEY_UPDATE, {"party_id": student}) == student
    finally:
        await holding.close()
        await other.close()
        await crm.close()


async def _prepaid_lesson(db: Database, student: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID]:
    """A planned lesson of a student who pays for itself from an open credit account; both committed."""
    async with db.session() as setup:
        opened = await open_prepaid_account(setup, student, opened_on=date(2026, 3, 1), charging=CHARGING)
        lesson_id = (await _add(setup, student)).id
    return opened.account.id, lesson_id


async def _tick(session, lesson_id: uuid.UUID) -> Lesson:
    return await lessons.update_lesson(session, lesson_id, status=LessonStatus.HELD, charging=CHARGING)


async def _charges(db: Database, lesson_id: uuid.UUID) -> list[tuple[uuid.UUID | None, bool]]:
    async with db.session(write=False) as check:
        rows = await check.execute(
            select(LessonCharge.prepaid_account_id, LessonCharge.voided_at.is_(None)).where(
                LessonCharge.lesson_id == lesson_id
            )
        )
        return [(account_id, active) for account_id, active in rows]


async def test_two_overlapping_ticks_charge_the_lesson_once(db: Database, students: list[uuid.UUID]):
    """The second tick waits for the first and finds the lesson charged: one charge, none voided (money rule 5)."""
    account_id, lesson_id = await _prepaid_lesson(db, students[0])
    first, second = db.session_factory(), db.session_factory()
    try:
        await _tick(first, lesson_id)
        overlapping = asyncio.create_task(_tick(second, lesson_id))
        await asyncio.sleep(0.5)
        assert not overlapping.done(), "the second tick waits for the first"

        await first.commit()
        await asyncio.wait_for(overlapping, timeout=10)
        await second.commit()
    finally:
        await first.close()
        await second.close()

    assert await _charges(db, lesson_id) == [(account_id, True)]


@pytest.mark.parametrize(
    ("write", "first", "closed", "charges", "credit"),
    [
        pytest.param("tick", "close", True, [], None, id="tick after the close"),
        pytest.param("tick", "write", False, [True], None, id="tick before the close"),
        pytest.param("untick", "close", True, [True], True, id="untick after the close"),
        pytest.param("untick", "write", False, [False], True, id="untick before the close"),
        pytest.param("move", "close", True, [True], True, id="move after the close"),
        pytest.param("move", "write", False, [True], True, id="move past today before the close"),
        pytest.param("void", "close", True, [True], True, id="void after the close"),
        pytest.param("void", "write", False, [True], False, id="void before the close"),
        pytest.param("adjust", "close", True, [], None, id="adjust after the close"),
        pytest.param("adjust", "write", False, [], True, id="adjust before the close"),
        pytest.param("credit", "close", True, [], None, id="credit at issue after the close"),
        pytest.param("credit", "write", False, [], True, id="credit at issue before the close"),
    ],
)
async def test_a_write_that_races_a_close_lands_before_it_or_finds_the_account_closed(
    db: Database,
    students: list[uuid.UUID],
    write: str,
    first: str,
    closed: bool,
    charges: list[bool],
    credit: bool | None,
):
    """The close (`close_prepaid_account`) takes the account `FOR UPDATE`, then reads its balance in a statement of its
    own. A write that meets a close under way waits for it and finds the account closed: a tick charges nothing - its
    lesson routes to the invoice -, an untick, a move, an adjustment and the void of one are `prepaid_account_closed`,
    and the closed account stays at 0; a top-up's credit at issue (SFP-2b) posts nothing. A close that meets a write
    under way waits for it, reads what the write left and is `prepaid_account_not_settled` - or
    `prepaid_account_charged_ahead`, when the write moved the lesson past today at the same price. Before an untick, a
    move or a void, the account holds the lesson's charge and an adjustment that settles it. A credit commits with its
    top-up's `issued`: the close that waited reads both, so the balance refuses it, not an outstanding top-up."""
    account_id, lesson_id = await _prepaid_lesson(db, students[0])
    entry_id = None
    if write in ("untick", "move", "void"):
        async with db.session() as setup:
            await _tick(setup, lesson_id)
            entry = await prepaid.add_adjustment(
                setup, account_id, amount_cents=3000, note="Synthetic", effective_on=date(2026, 3, 1), **PRINCIPAL
            )
            entry_id = entry.id
    topup_id = None
    if write == "credit":
        async with db.session() as setup:
            topup = Invoice(
                payer_party_id=students[0],
                state=InvoiceState.ISSUED if first == "close" else InvoiceState.CREATED,
                kind=InvoiceKind.TOPUP,
                prepaid_account_id=account_id,
                sevdesk_contact_id="1",
                sevdesk_invoice_id="9001",
                invoice_date=date(2026, 3, 2),
                delivery_from=date(2026, 3, 2),
                head_text="Synthetic head",
                foot_text="Synthetic foot",
                total_cents=500,
                **PRINCIPAL,
            )
            setup.add(topup)
            await setup.flush()
            topup_id = topup.id
    closing, writing = db.session_factory(), db.session_factory()

    async def close() -> None:
        await prepaid.close_prepaid_account(closing, account_id, today=date(2026, 4, 1))

    async def change() -> None:
        nonlocal entry_id
        if write == "adjust":
            entry = await prepaid.add_adjustment(
                writing, account_id, amount_cents=500, note="Synthetic", effective_on=date(2026, 3, 2), **PRINCIPAL
            )
            entry_id = entry.id
        elif write == "credit":
            topup = await writing.get(Invoice, topup_id, with_for_update=True)
            assert topup is not None
            topup.state = InvoiceState.ISSUED
            await prepaid.post_topup_credit(
                writing, topup, amount_cents=500, effective_on=date(2026, 3, 2), **PRINCIPAL
            )
            entry_id = await writing.scalar(select(PrepaidEntry.id).where(PrepaidEntry.invoice_id == topup_id))
        elif write == "void":
            assert entry_id is not None
            await prepaid.void_adjustment(writing, account_id, entry_id, reason="Synthetic")
        elif write == "move":
            moved = datetime(2026, 4, 2, 15, tzinfo=UTC)
            await lessons.update_lesson(writing, lesson_id, starts_at=moved, charging=CHARGING)
        else:
            status = LessonStatus.HELD if write == "tick" else LessonStatus.PLANNED
            await lessons.update_lesson(writing, lesson_id, status=status, charging=CHARGING)

    refusal = PrepaidAccountChargedAheadError if write == "move" else PrepaidAccountNotSettledError
    try:
        if first == "close":
            await close()
            pending = asyncio.create_task(change())
        else:
            await change()
            pending = asyncio.create_task(close())
        await asyncio.sleep(0.5)
        assert not pending.done(), "the second waits for the first"

        await (closing if first == "close" else writing).commit()
        if first == "close" and write not in ("tick", "credit"):
            with pytest.raises(PrepaidAccountClosedError):
                await asyncio.wait_for(pending, timeout=10)
        elif first == "write":
            with pytest.raises(refusal):
                await asyncio.wait_for(pending, timeout=10)
        else:
            await asyncio.wait_for(pending, timeout=10)
            await writing.commit()
    finally:
        await closing.close()
        await writing.close()

    async with db.session(write=False) as check:
        account = await check.get(PrepaidAccount, account_id)
        balance = await check.scalar(select(balance_cents()).where(PrepaidAccount.id == account_id))
        active = await check.scalar(select(PrepaidEntry.voided_at.is_(None)).where(PrepaidEntry.id == entry_id))
        lesson = await lessons.get_lesson(check, lesson_id)
        read = await lessons.lesson_read(check, lesson, default_cents_per_hour=3000)
    assert account is not None
    assert (account.closed_on is not None) == closed
    assert [active for _, active in await _charges(db, lesson_id)] == charges
    assert active is credit
    assert (balance == 0) == (closed or write == "move")
    if write == "tick" and first == "close":
        assert (read.route.value, read.prepaid_account_id) == ("invoice", None)
