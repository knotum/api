"""Every lesson write ends with `settle_prepaid` (billing spec, SFP-1b; BIL-42).

``WRITES`` holds one scenario per public write coroutine of ``app/services/billing/lessons.py``; each leaves a lesson
of a payer with an open credit account, and the write must leave its charge where `settle_prepaid` would: settling
it once more changes no row. ``test_every_lesson_write_has_a_scenario`` fails when a slice adds a write without a
scenario here. Every name is synthetic.
"""

import inspect
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from types import FunctionType

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db.models import CancellationKind, Lesson, LessonCharge, LessonStatus, PartyRelationType
from app.services.billing import lessons
from app.services.billing.prepaid import open_prepaid_account, settle_prepaid
from app.services.crm import persons, relations
from tests.db.billing.charge_support import CHARGING

pytestmark = pytest.mark.db

NOT_WRITES = {
    lessons.lesson_reads,
    lessons.lesson_read,
    lessons.quote_lesson,
    lessons.list_lessons,
    lessons.get_lesson,
    lessons.preview_cancellation,
    lessons.abgesagt_written,  # writes the occurrence, never the lesson
}
START = datetime(2026, 11, 10, 15, tzinfo=UTC)


@dataclass(frozen=True)
class Write:
    service: FunctionType
    run: Callable[[AsyncSession, uuid.UUID], Awaitable[Lesson]]
    """Runs the write on a lesson of the student, whose payer - the student itself - has an open account."""

    @property
    def id(self) -> str:
        return self.service.__name__


async def _planned(session: AsyncSession, student: uuid.UUID) -> uuid.UUID:
    lesson = await lessons.create_lesson(
        session, student_id=student, subject="Mathe", starts_at=START, minutes=60, charging=CHARGING
    )
    return lesson.id


async def _create(session: AsyncSession, student: uuid.UUID) -> Lesson:
    return await lessons.create_lesson(
        session,
        student_id=student,
        subject="Mathe",
        starts_at=START,
        minutes=60,
        status=LessonStatus.HELD,
        charging=CHARGING,
    )


async def _tick(session: AsyncSession, student: uuid.UUID) -> Lesson:
    lesson_id = await _planned(session, student)
    return await lessons.update_lesson(session, lesson_id, status=LessonStatus.HELD, charging=CHARGING)


async def _late_cancellation(session: AsyncSession, student: uuid.UUID) -> Lesson:
    """A late cancellation made billable is charged like a lesson (decision M)."""
    lesson_id = await _planned(session, student)
    return await lessons.record_cancellation(
        session,
        lesson_id,
        kind=CancellationKind.FAMILY,
        status=LessonStatus.CANCELLED,
        billable=True,
        charging=CHARGING,
    )


async def _resolve_payer(session: AsyncSession, student: uuid.UUID) -> Lesson:
    """Ticked while a parent without an account paid for the student; once the parent pays no more, the student
    pays itself, from its account."""
    parent = (await persons.create_person(session, firstname="Parent", lastname="W")).id
    await relations.put_relation(session, parent, PartyRelationType.PAYS_FOR, student)
    ticked = await _tick(session, student)
    await relations.remove_relation(session, parent, PartyRelationType.PAYS_FOR, student)
    return await lessons.resolve_lesson_payer(session, ticked.id, charging=CHARGING)


WRITES = [
    Write(lessons.create_lesson, _create),
    Write(lessons.update_lesson, _tick),
    Write(lessons.record_cancellation, _late_cancellation),
    Write(lessons.resolve_lesson_payer, _resolve_payer),
]


async def _charges(session: AsyncSession, lesson_id: uuid.UUID) -> list[tuple[uuid.UUID | None, bool]]:
    rows = await session.execute(
        select(LessonCharge.prepaid_account_id, LessonCharge.voided_at.is_(None))
        .where(LessonCharge.lesson_id == lesson_id)
        .order_by(LessonCharge.created_at, LessonCharge.id)
        .execution_options(populate_existing=True)
    )
    return [(account_id, active) for account_id, active in rows]


@pytest.mark.parametrize("write", WRITES, ids=lambda write: write.id)
async def test_a_lesson_write_ends_with_settle_prepaid(session: AsyncSession, new_student, write: Write):
    """Each scenario leaves its lesson billable on the route `prepaid`: one active charge on the payer's account,
    and nothing left for `settle_prepaid` to do."""
    student = await new_student()
    account = await open_prepaid_account(session, student, opened_on=date(2026, 11, 1), charging=CHARGING)

    lesson = await write.run(session, student)
    after_the_write = await _charges(session, lesson.id)
    await settle_prepaid(session, lesson, charging=CHARGING)

    assert after_the_write == [(account.account.id, True)]
    assert await _charges(session, lesson.id) == after_the_write


def test_every_lesson_write_has_a_scenario():
    public = {
        function
        for name, function in vars(lessons).items()
        if inspect.iscoroutinefunction(function)
        and not name.startswith("_")
        and function.__module__ == lessons.__name__
    }

    assert NOT_WRITES <= public, "the exclusion list names only functions that exist"
    assert public - NOT_WRITES == {write.service for write in WRITES}
