"""Open lessons (billing spec, "Pricing, charges and invoices", "Open lessons per payer", decision O).

A lesson is open while it is billable, has ended and has no active charge (``A lesson's life``). Which way it is
billed is ``route_lesson``'s answer (``payers.py``): from its stored payer's open credit account when the account's
window holds its Berlin day (decision S), else by hand when the payer is marked so (PD5), else by invoice.
"Billed" is never stored: it is an active charge in ``billing.lesson_charge``.
"""

import uuid
from collections.abc import Collection
from datetime import datetime

from sqlalchemy import ColumnElement, and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db.models import Lesson

from .charges import active_charge
from .lessons import LessonRead, lesson_end, lesson_reads


def is_open(now: datetime) -> ColumnElement[bool]:
    """Whether the ``Lesson`` of the query is open at ``now``: billable, ended - its end is ``now`` or earlier - and
    without an active charge."""
    return and_(Lesson.billable, lesson_end() <= now, ~active_charge())


async def list_billable_lessons(
    session: AsyncSession,
    *,
    limit: int,
    offset: int,
    now: datetime,
    default_cents_per_hour: int,
    payer_id: uuid.UUID | None = None,
    lesson_ids: Collection[uuid.UUID] | None = None,
) -> tuple[list[LessonRead], int]:
    """Return one page of the lessons open at ``now`` by start, each read with its price and route, plus the size of
    the filtered set.

    ``payer_id`` keeps the lessons whose stored payer it is; ``lesson_ids`` the open lessons among them - a lesson
    without a stored payer included, so a block without a payer reads its rows. Each open lesson appears once: the
    page is one query over ``billing.lesson``, and an active charge - one per lesson (``uq_lesson_charge_active``) -
    only takes it out.
    """
    filters = [is_open(now)]
    if payer_id is not None:
        filters.append(Lesson.payer_party_id == payer_id)
    if lesson_ids is not None:
        filters.append(Lesson.id.in_(set(lesson_ids)))

    total = await session.scalar(select(func.count()).select_from(Lesson).where(*filters))
    lessons = list(
        await session.scalars(
            select(Lesson).where(*filters).order_by(Lesson.starts_at, Lesson.id).limit(limit).offset(offset)
        )
    )
    return await lesson_reads(session, lessons, default_cents_per_hour=default_cents_per_hour), total or 0
