"""Open lessons and their route to an invoice (billing spec, "Pricing, charges and invoices", decision O).

A lesson is open while it is billable, has ended and has no active charge (``A lesson's life``). Which way it is
billed is ``route_lesson``'s answer: by invoice, or by hand when its stored payer is marked so (PD5). "Billed" is never
stored: it is an active charge in ``billing.lesson_charge``.
"""

import enum
import uuid
from collections.abc import Set
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import ColumnElement, and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db.models import Lesson, ManualPayer

from .charges import active_charge
from .lessons import LessonRead, lesson_end, lesson_reads


class LessonRoute(enum.StrEnum):
    """How an open lesson is billed."""

    INVOICE = "invoice"
    """On an invoice the knotum API creates in sevDesk."""
    MANUAL = "manual"
    """By hand: its payer is billed by hand (PD5), so it never reaches a draft."""


def route_lesson(lesson: Lesson, manual_payers: Set[uuid.UUID]) -> LessonRoute:
    """The route of ``lesson``, by its stored payer (PD1): ``manual`` when ``manual_payers`` holds it, else
    ``invoice`` - also for a lesson without a stored payer, which the preview blocks (``payer_missing``). Pure: the
    caller reads the marks."""
    if lesson.payer_party_id is not None and lesson.payer_party_id in manual_payers:
        return LessonRoute.MANUAL
    return LessonRoute.INVOICE


def is_open(now: datetime) -> ColumnElement[bool]:
    """Whether the ``Lesson`` of the query is open at ``now``: billable, ended - its end is ``now`` or earlier - and
    without an active charge."""
    return and_(Lesson.billable, lesson_end() <= now, ~active_charge())


@dataclass(frozen=True)
class BillableLesson:
    """An open lesson's read with its route."""

    read: LessonRead
    route: LessonRoute


async def list_billable_lessons(
    session: AsyncSession, *, limit: int, offset: int, now: datetime
) -> tuple[list[BillableLesson], int]:
    """Return one page of the lessons open at ``now`` by start, each with its route, plus the number of open lessons.

    Each open lesson appears once: the page is one query over ``billing.lesson``, and an active charge - one per lesson
    (``uq_lesson_charge_active``) - only takes it out.
    """
    total = await session.scalar(select(func.count()).select_from(Lesson).where(is_open(now)))
    lessons = list(
        await session.scalars(
            select(Lesson).where(is_open(now)).order_by(Lesson.starts_at, Lesson.id).limit(limit).offset(offset)
        )
    )
    payer_ids = {lesson.payer_party_id for lesson in lessons if lesson.payer_party_id is not None}
    manual_payers: set[uuid.UUID] = set()
    if payer_ids:
        manual_payers = set(
            await session.scalars(select(ManualPayer.party_id).where(ManualPayer.party_id.in_(payer_ids)))
        )
    reads = await lesson_reads(session, lessons)
    return [BillableLesson(read, route_lesson(read.lesson, manual_payers)) for read in reads], total or 0
