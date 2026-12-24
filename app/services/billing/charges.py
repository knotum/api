"""What a lesson's charges allow (billing spec, decision O): the one place that asks ``billing.lesson_charge``
about a lesson.

A charge is active while ``voided_at`` is NULL; ``uq_lesson_charge_active`` keeps one per lesson, on an invoice or on a
credit account alike (``ck_lesson_charge_target``). A lesson with any active charge is not open: no preview, block or
create takes it. A lesson with an active charge on an invoice cannot be edited (``lesson_charged``); one charged to a
credit account can, and its charge follows (``prepaid.settle_prepaid``). A lesson with any charge - a voided one
included - has charge history: the import never changes or deletes it (money rule 14).
"""

import uuid
from collections.abc import Collection
from dataclasses import dataclass

from sqlalchemy import Exists, exists, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db.models import Lesson, LessonCharge

from . import builder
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


@dataclass(frozen=True, slots=True)
class ActiveCharge:
    """A lesson's active charge as a read shows it: its invoice or credit account - exactly one of them - and the price
    frozen on it (decisions F and O)."""

    invoice_id: uuid.UUID | None
    prepaid_account_id: uuid.UUID | None
    price: builder.Price


async def active_charges(session: AsyncSession, lesson_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, ActiveCharge]:
    """The active charge of each lesson among ``lesson_ids`` that has one, in one statement."""
    if not lesson_ids:
        return {}
    found = await session.execute(
        select(
            LessonCharge.lesson_id,
            LessonCharge.invoice_id,
            LessonCharge.prepaid_account_id,
            LessonCharge.rate_cents_per_hour,
            LessonCharge.rate_source,
            LessonCharge.amount_cents,
        ).where(LessonCharge.lesson_id.in_(set(lesson_ids)), LessonCharge.voided_at.is_(None))
    )
    return {
        lesson_id: ActiveCharge(
            invoice_id,
            account_id,
            builder.Price(builder.ResolvedRate(rate, builder.RateSource(source.value)), amount),
        )
        for lesson_id, invoice_id, account_id, rate, source, amount in found
    }


async def void_invoice_charges(session: AsyncSession, invoice_id: uuid.UUID, reason: str) -> None:
    """Void the invoice's active charges with ``reason``: its lessons are open again (money rule 5 - a charge is
    voided, never deleted). Only a proven outcome calls it: ``failed``, ``discarded`` or ``cancelled``."""
    await session.execute(
        update(LessonCharge)
        .where(LessonCharge.invoice_id == invoice_id, LessonCharge.voided_at.is_(None))
        .values(voided_at=func.now(), void_reason=reason)
    )


async def with_charge_history(session: AsyncSession, lesson_ids: Collection[uuid.UUID]) -> set[uuid.UUID]:
    """The lessons among ``lesson_ids`` that have a charge, voided or not."""
    if not lesson_ids:
        return set()
    found = await session.scalars(select(LessonCharge.lesson_id).where(LessonCharge.lesson_id.in_(lesson_ids)))
    return set(found)
