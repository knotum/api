"""Open lessons per payer: the blocks, their state and the numbers above them (billing spec, "Open lessons per payer",
decisions AB and AN; SF5-6).

A block is one payer's open lessons (``is_open``) on one route (``route_lesson``, through the lesson reads); a lesson
without a stored payer forms a block of its own under its student. One block is one invoice. Its amounts are the
lesson reads' prices (``lesson_reads``, ``builder.price``), its blockers and warnings the preview's that need no
sevDesk read (``preview.lesson_findings``), so neither rule exists twice. A deferral (``billing.payer_deferral``)
groups and never blocks: the preview and the create never read it.

Reads only, at a fixed number of statements whatever the number of blocks: the open lessons, their reads, the
students' payers now, the payers' sevDesk links, deferrals and open credit accounts, and the students' next planned
lessons. Every block is built before a page is cut, since a block's state needs all of its lessons. A ``prepaid``
block names the open account it is settled to (``prepaid_account_id``), the one whose window routed its lessons.
"""

import enum
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db.models import Lesson, LessonStatus, PayerDeferral
from app.services.crm.payers import PayerResolution, resolve_payers

from .berlin import berlin_day
from .invoices import is_open
from .lessons import LessonRead, lesson_filters, lesson_reads
from .payers import LessonRoute, linked_payers
from .prepaid import PrepaidWindow, prepaid_windows
from .preview import Finding, PreviewBlocker, PreviewWarning, findings, lesson_findings


class BlockState(enum.StrEnum):
    """Where a block stands (decision AN)."""

    READY = "ready"
    """Route ``invoice``, no blocker, no active deferral: "Create all" creates it."""
    DEFERRED = "deferred"
    """Route ``invoice`` and its payer's deferral is active; its blockers are still listed."""
    BLOCKED = "blocked"
    """A route other than ``invoice`` - deferred or not, ``deferred_until`` still shown - or any blocker of the closed
    list without an active deferral."""


@dataclass(frozen=True, slots=True)
class BlockStudent:
    id: uuid.UUID
    name: str
    """The student's display name (decision AI)."""


@dataclass(frozen=True, slots=True)
class PayerBlock:
    """One payer's open lessons on one route, or one student's open lessons without a stored payer."""

    payer_id: uuid.UUID | None
    payer_name: str | None
    route: LessonRoute
    students: tuple[BlockStudent, ...]
    """By name."""
    lesson_ids: tuple[uuid.UUID, ...]
    """By start."""
    total_cents: int
    """The sum of the lessons' amounts, as their reads price them."""
    next_lesson_on: date | None
    """The Berlin day of the next ``planned`` lesson of any of the block's students that has not started."""
    until_next_lesson: date | None
    """The ``until`` of a deferral "until the next lesson": ``next_lesson_on``, at the earliest tomorrow; ``None``
    without a next lesson or a payer."""
    deferred_until: date | None
    """The ``until`` of the payer's active deferral."""
    prepaid_account_id: uuid.UUID | None
    """The open credit account a ``prepaid`` block is settled to; ``None`` on every other route."""
    state: BlockState
    blockers: tuple[Finding[PreviewBlocker], ...]
    warnings: tuple[Finding[PreviewWarning], ...]

    @property
    def lesson_count(self) -> int:
        return len(self.lesson_ids)


@dataclass(frozen=True, slots=True)
class BlockSummary:
    """The numbers above the blocks: every count counts blocks but ``unconfirmed_count``, which counts lessons."""

    ready_count: int
    ready_total_cents: int
    deferred_count: int
    deferred_total_cents: int
    blocked_count: int
    unconfirmed_count: int
    """Ended lessons nobody decided: "not confirmed yet" (decision AA)."""


async def list_payer_blocks(
    session: AsyncSession,
    *,
    limit: int,
    offset: int,
    now: datetime,
    default_cents_per_hour: int,
    part_ids: Mapping[str, int],
    state: BlockState | None = None,
) -> tuple[list[PayerBlock], int]:
    """Return one page of the blocks at ``now`` - only those in ``state``, if given - plus their number."""
    blocks = await payer_blocks(session, now=now, default_cents_per_hour=default_cents_per_hour, part_ids=part_ids)
    if state is not None:
        blocks = [block for block in blocks if block.state is state]
    return blocks[offset : offset + limit], len(blocks)


async def block_summary(
    session: AsyncSession, *, now: datetime, default_cents_per_hour: int, part_ids: Mapping[str, int]
) -> BlockSummary:
    """Sum up the blocks at ``now`` by state, and count the lessons not confirmed yet."""
    blocks = await payer_blocks(session, now=now, default_cents_per_hour=default_cents_per_hour, part_ids=part_ids)
    unconfirmed = await session.scalar(
        select(func.count()).select_from(Lesson).where(*lesson_filters(ended=True, confirmed=False, now=now))
    )
    ready = [block for block in blocks if block.state is BlockState.READY]
    deferred = [block for block in blocks if block.state is BlockState.DEFERRED]
    return BlockSummary(
        ready_count=len(ready),
        ready_total_cents=sum(block.total_cents for block in ready),
        deferred_count=len(deferred),
        deferred_total_cents=sum(block.total_cents for block in deferred),
        blocked_count=sum(block.state is BlockState.BLOCKED for block in blocks),
        unconfirmed_count=unconfirmed or 0,
    )


async def payer_blocks(
    session: AsyncSession, *, now: datetime, default_cents_per_hour: int, part_ids: Mapping[str, int]
) -> list[PayerBlock]:
    """Every block of the lessons open at ``now``, ordered by its oldest lesson. ``part_ids`` is
    ``SEVDESK__PART_IDS``, read from the configuration: ``subject_without_part`` needs no sevDesk read."""
    lessons = list(await session.scalars(select(Lesson).where(is_open(now)).order_by(Lesson.starts_at, Lesson.id)))
    reads = await lesson_reads(session, lessons, default_cents_per_hour=default_cents_per_hour)
    students = {lesson.student_party_id for lesson in lessons}
    payer_ids = {lesson.payer_party_id for lesson in lessons if lesson.payer_party_id is not None}
    context = _Context(
        resolutions=await resolve_payers(session, students),
        linked=await linked_payers(session, payer_ids),
        deferrals=await _deferrals(session, payer_ids),
        windows=await prepaid_windows(session, payer_ids),
        next_starts=await _next_starts(session, students, now),
        part_ids=part_ids,
        today=berlin_day(now),
    )

    # The lessons come by start, so each group is in the order of its oldest lesson, and its lessons by start.
    groups: dict[tuple[uuid.UUID | None, LessonRoute, uuid.UUID | None], list[LessonRead]] = {}
    for read in reads:
        lesson = read.lesson
        own = lesson.student_party_id if lesson.payer_party_id is None else None
        groups.setdefault((lesson.payer_party_id, read.route, own), []).append(read)
    return [_block(group, context) for group in groups.values()]


def is_active(until: date, today: date) -> bool:
    """Whether a deferral until ``until`` holds its block on the Berlin day ``today``: until the day before ``until``;
    on that day the block is ready again by itself (decision AB)."""
    return today < until


@dataclass(frozen=True, slots=True)
class _Context:
    """What every block is built from besides its lessons' reads."""

    resolutions: Mapping[uuid.UUID, PayerResolution]
    linked: Collection[uuid.UUID]
    """The payers that have a sevDesk contact."""
    deferrals: Mapping[uuid.UUID, date]
    """Each deferred payer's ``until``, active or not."""
    windows: Mapping[uuid.UUID, PrepaidWindow]
    """The window of each payer's open credit account."""
    next_starts: Mapping[uuid.UUID, datetime]
    """Each student's next ``planned`` start."""
    part_ids: Mapping[str, int]
    today: date
    """The Berlin day of the request."""


def _block(reads: Sequence[LessonRead], context: _Context) -> PayerBlock:
    first = reads[0]
    payer_id = first.lesson.payer_party_id
    blockers: dict[PreviewBlocker, list[uuid.UUID]] = {code: [] for code in PreviewBlocker}
    warnings: dict[PreviewWarning, list[uuid.UUID]] = {code: [] for code in PreviewWarning}
    for read in reads:
        lesson = read.lesson
        lesson_blockers, lesson_warnings = lesson_findings(
            lesson,
            route=read.route,
            resolution=context.resolutions[lesson.student_party_id],
            contact_linked=lesson.payer_party_id in context.linked,
            part_ids=context.part_ids,
        )
        for code in lesson_blockers:
            blockers[code].append(lesson.id)
        for code in lesson_warnings:
            warnings[code].append(lesson.id)

    students = sorted(
        {BlockStudent(read.lesson.student_party_id, read.student_name) for read in reads},
        key=lambda student: (student.name, student.id),
    )
    next_start = min(
        (context.next_starts[student.id] for student in students if student.id in context.next_starts), default=None
    )
    next_lesson_on = berlin_day(next_start) if next_start is not None else None
    until_next_lesson = (
        max(next_lesson_on, context.today + timedelta(days=1))
        if next_lesson_on is not None and payer_id is not None
        else None
    )
    until = context.deferrals.get(payer_id) if payer_id is not None else None
    deferred_until = until if until is not None and is_active(until, context.today) else None

    found = findings(blockers)
    # The window that routed the block's lessons. The reads saw it a statement earlier: a close committed in between
    # (SFP-1c) leaves the block without an account rather than failing the read.
    window = context.windows.get(payer_id) if first.route is LessonRoute.PREPAID and payer_id is not None else None
    # A route other than `invoice` never becomes an invoice, so no deferral holds it; a deferral holds an `invoice`
    # block with blockers, which stay listed (decision AN; the order is open in the PR, Decide 1).
    if first.route is not LessonRoute.INVOICE:
        state = BlockState.BLOCKED
    elif deferred_until is not None:
        state = BlockState.DEFERRED
    elif found:
        state = BlockState.BLOCKED
    else:
        state = BlockState.READY
    return PayerBlock(
        payer_id=payer_id,
        payer_name=first.payer_name,
        route=first.route,
        students=tuple(students),
        lesson_ids=tuple(read.lesson.id for read in reads),
        total_cents=sum(read.price.amount_cents for read in reads),
        next_lesson_on=next_lesson_on,
        until_next_lesson=until_next_lesson,
        deferred_until=deferred_until,
        prepaid_account_id=window.account_id if window is not None else None,
        state=state,
        blockers=found,
        warnings=findings(warnings),
    )


async def _deferrals(session: AsyncSession, payer_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, date]:
    if not payer_ids:
        return {}
    found = await session.execute(
        select(PayerDeferral.payer_party_id, PayerDeferral.until).where(PayerDeferral.payer_party_id.in_(payer_ids))
    )
    return {payer_id: until for payer_id, until in found}


async def _next_starts(
    session: AsyncSession, students: Collection[uuid.UUID], now: datetime
) -> dict[uuid.UUID, datetime]:
    """Each student's earliest ``planned`` lesson that has not started at ``now``. A ``planned`` lesson has no stored
    payer (``_resolves_payer``), so this reads students, never payers."""
    if not students:
        return {}
    found = await session.execute(
        select(Lesson.student_party_id, func.min(Lesson.starts_at))
        .where(Lesson.student_party_id.in_(students), Lesson.status == LessonStatus.PLANNED, Lesson.starts_at > now)
        .group_by(Lesson.student_party_id)
    )
    return {student_id: starts_at for student_id, starts_at in found}
