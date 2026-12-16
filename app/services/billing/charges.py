"""What a lesson's charges allow (billing spec, decision O): the one place that asks ``billing.lesson_charge``
about a lesson.

A charge is active while ``voided_at`` is NULL; ``uq_lesson_charge_active`` keeps one per lesson. A lesson with an
active charge on an invoice cannot be edited (``lesson_charged``), and a lesson with any charge - a voided one
included - has charge history: the import never changes or deletes it (money rule 14).
"""

import uuid
from collections.abc import Collection

from sqlalchemy import Exists, exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db.models import Lesson, LessonCharge

from .errors import LessonChargedError


def active_charge(lesson_id: uuid.UUID | None = None, *, on_an_invoice: bool = False) -> Exists:
    """Whether the lesson ``lesson_id`` - without one, the ``Lesson`` of the query - has an active charge; with
    ``on_an_invoice``, one on an invoice."""
    conditions = [
        LessonCharge.lesson_id == (Lesson.id if lesson_id is None else lesson_id),
        LessonCharge.voided_at.is_(None),
    ]
    if on_an_invoice:
        conditions.append(LessonCharge.invoice_id.is_not(None))
    return exists().where(*conditions)


async def require_not_charged(session: AsyncSession, lesson_id: uuid.UUID) -> None:
    """Refuse an edit of a lesson that has an active charge on an invoice (``LessonChargedError``).

    The caller holds the lesson ``FOR UPDATE``: inserting a charge takes ``FOR KEY SHARE`` on it through the foreign
    key, so no charge can appear between this check and the edit.
    """
    if await session.scalar(select(active_charge(lesson_id, on_an_invoice=True))):
        raise LessonChargedError(f"Lesson {lesson_id} has an active charge on an invoice")


async def active_invoices(session: AsyncSession, lesson_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID]:
    """The invoice of each lesson among ``lesson_ids`` that has an active charge, in one statement."""
    if not lesson_ids:
        return {}
    found = await session.execute(
        select(LessonCharge.lesson_id, LessonCharge.invoice_id).where(
            LessonCharge.lesson_id.in_(set(lesson_ids)), LessonCharge.voided_at.is_(None)
        )
    )
    return {lesson_id: invoice_id for lesson_id, invoice_id in found}


async def with_charge_history(session: AsyncSession, lesson_ids: Collection[uuid.UUID]) -> set[uuid.UUID]:
    """The lessons among ``lesson_ids`` that have a charge, voided or not."""
    if not lesson_ids:
        return set()
    found = await session.scalars(select(LessonCharge.lesson_id).where(LessonCharge.lesson_id.in_(lesson_ids)))
    return set(found)
