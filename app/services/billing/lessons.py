"""Lessons: one appointment of one student, from ``planned`` to ticked (billing spec, "A lesson's life").

Every public write here ends with ``settle_prepaid`` (billing spec, "Charging at the tick"): a lesson its route sends
to a credit account is charged, corrected or uncharged there by the write that changed it. Each write takes the
``Charging`` that needs; the ``WRITES`` registry of ``tests/db/billing/test_billing_write_services.py`` pins every one.
"""

import enum
import uuid
from collections.abc import AsyncGenerator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, assert_never, overload

from sqlalchemy import ColumnElement, Interval, func, select, type_coerce, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from app.core.db.integrity import violated_constraint
from app.core.db.models import (
    CalendarEvent,
    CancellationChannel,
    CancellationKind,
    CancellationReason,
    Lesson,
    LessonStatus,
)
from app.core.unset import UNSET, Unset
from app.services.crm.names import display_names
from app.services.crm.payers import resolve_payer
from app.services.jobs import queue

from . import builder, charges, payers
from .berlin import berlin_day, berlin_midnight
from .errors import LessonAlreadyExistsError, LessonNotBillableError, LessonNotFoundError, LessonNotStartedError
from .payers import LessonRoute
from .prepaid import Charging, price_after_edit, settle_prepaid
from .rates import as_billable, require_quarter_hour_rate, student_rates
from .students import require_named_student

# Only these statuses admit `billable` (ck_lesson_billable_status); of them only the tick makes a lesson billable by
# itself - a late cancellation becomes billable only when the maintainer says so (decision M).
BILLABLE_STATUSES = frozenset({LessonStatus.HELD, LessonStatus.CANCELLED})

_UNIQUE_START = "uq_lesson_student_start"

HELD_WINDOW = timedelta(minutes=30)
"""How long before its start a lesson may be ticked (billing spec, decision AO, SF2-8): a person's write that leaves a
lesson ``held`` while its start is further ahead of the request's time is ``LessonNotStartedError``. ``is_holdable`` is
the one rule: of that refusal, of the list's filter ``holdable`` and of the quote's ``holdable``. Every route that
writes a lesson for a person passes the request's time as ``now`` to ``create_lesson`` and ``update_lesson``;
``now=None`` skips the check, for the writers that never tick ahead (the import, ``assign_event``, ``seed-demo``)."""


class CalendarState(enum.StrEnum):
    """Where a lesson stands with its appointment, from its occurrence's flags."""

    NONE = "none"
    """Added by hand: no appointment."""
    IN_CALENDAR = "in_calendar"
    """The appointment is in the calendar, and nothing waits for the maintainer."""
    CHANGED = "changed"
    """The appointment differs from the lesson, and the maintainer has to look."""
    VANISHED = "vanished"
    """The appointment is gone from the calendar while the lesson stays."""


@dataclass(frozen=True)
class LessonRead:
    """A lesson with what its read shows beside it: its occurrence as last seen, its student's and its stored payer's
    names, its price, its route with the account that routed it, and the invoice or credit account of its active
    charge."""

    lesson: Lesson
    occurrence: CalendarEvent | None
    student_name: str
    payer_name: str | None
    """The stored payer's display name; ``None`` without a stored payer."""
    price: builder.Price
    """The price frozen on the lesson's active charge (decisions F and O, money rule 2); without one, what the preview
    would freeze now: ``amount_cents`` over ``resolve_rate`` (``builder.price``, decision AL)."""
    route: LessonRoute
    """The path the lesson takes while it has no active charge; a charged lesson's ``invoice_id`` says where it was
    billed."""
    routed_account_id: uuid.UUID | None
    """The open credit account whose window routed the lesson to ``prepaid``; ``None`` on every other route. Not the
    account of an active charge (``prepaid_account_id``): a block takes it, so it names the account the same marks
    routed by."""
    invoice_id: uuid.UUID | None
    """The invoice of the lesson's active charge; ``None`` without one, or for one on a credit account."""
    prepaid_account_id: uuid.UUID | None
    """The credit account of the lesson's active charge; ``None`` without one, or for one on an invoice."""

    @property
    def calendar_state(self) -> CalendarState:
        if self.occurrence is None:
            return CalendarState.NONE
        if self.occurrence.vanished:
            return CalendarState.VANISHED
        if self.occurrence.changed:
            return CalendarState.CHANGED
        return CalendarState.IN_CALENDAR


async def lesson_reads(
    session: AsyncSession, lessons: Sequence[Lesson], *, default_cents_per_hour: int
) -> list[LessonRead]:
    """Return the reads of ``lessons``, in their order, at a fixed number of statements for any number of them: their
    occurrences, the names of their students and stored payers (decision AI), their students' rates, the payers'
    route marks (``route_marks``) and the active charges. A charged lesson shows the price its charge froze; every
    other lesson the price ``builder.price`` gives over the rates read now, as the preview's (decision AL).
    ``default_cents_per_hour`` is ``BILLING__DEFAULT_RATE_CENTS_PER_HOUR``."""
    event_ids = {lesson.calendar_event_id for lesson in lessons if lesson.calendar_event_id is not None}
    events: dict[uuid.UUID, CalendarEvent] = {}
    if event_ids:
        found = await session.scalars(select(CalendarEvent).where(CalendarEvent.id.in_(event_ids)))
        events = {event.id: event for event in found}
    students = {lesson.student_party_id for lesson in lessons}
    payer_ids = {lesson.payer_party_id for lesson in lessons if lesson.payer_party_id is not None}
    names = await display_names(session, students | payer_ids)
    rates = await student_rates(session, students)
    marks = await payers.route_marks(session, payer_ids)
    charged = await charges.active_charges(session, [lesson.id for lesson in lessons])

    def read(lesson: Lesson) -> LessonRead:
        charge = charged.get(lesson.id)
        payer_id = lesson.payer_party_id
        route = payers.route_lesson(payer_id, berlin_day(lesson.starts_at), marks)
        window = marks.prepaid.get(payer_id) if route is LessonRoute.PREPAID and payer_id is not None else None
        return LessonRead(
            lesson,
            events[lesson.calendar_event_id] if lesson.calendar_event_id is not None else None,
            names[lesson.student_party_id],
            names[lesson.payer_party_id] if lesson.payer_party_id is not None else None,
            charge.price if charge is not None else builder.price(as_billable(lesson), rates, default_cents_per_hour),
            route,
            window.account_id if window is not None else None,
            charge.invoice_id if charge is not None else None,
            charge.prepaid_account_id if charge is not None else None,
        )

    return [read(lesson) for lesson in lessons]


async def lesson_read(session: AsyncSession, lesson: Lesson, *, default_cents_per_hour: int) -> LessonRead:
    """Return the read of one lesson."""
    return (await lesson_reads(session, [lesson], default_cents_per_hour=default_cents_per_hour))[0]


QUOTED = uuid.UUID(int=0)
"""The lesson id of a quote that names no lesson: ``builder.price`` reads neither the id nor the subject."""


@dataclass(frozen=True)
class Quote:
    """What a lesson would have, were it added or edited now (billing spec, "Open lessons per payer"): its price, its
    payer and its route. Nothing is stored."""

    price: builder.Price
    payer_id: uuid.UUID | None
    """The CRM's payer now - of a billable lesson whose student and Berlin day stay, the stored one; ``None`` when the
    student has several (ambiguous)."""
    payer_name: str | None
    route: LessonRoute
    holdable: bool
    """Whether the lesson could be ticked at the request's time (``is_holdable``)."""


async def quote_lesson(
    session: AsyncSession,
    *,
    student_id: uuid.UUID,
    starts_at: datetime,
    minutes: int,
    rate_cents_per_hour: int | None | Unset = UNSET,
    lesson_id: uuid.UUID | None = None,
    default_cents_per_hour: int,
    now: datetime,
) -> Quote:
    """Quote a lesson of the student at ``starts_at`` for ``minutes``, with its own rate if given: the price, payer
    and route a lesson added now would have, through the functions of the read and the preview, and whether it could be
    ticked at ``now``, the request's time. Reads only.

    With ``lesson_id``, what ``update_lesson`` with these fields would leave that lesson at, through the write's own
    rules (``_changed``, ``_reprices``, ``_resolves_payer``, ``price_after_edit``): ``UNSET`` keeps the stored own rate,
    ``None`` clears it, and a lesson charged to a credit account keeps its frozen rate unless the change re-prices it.
    An unknown lesson is ``LessonNotFoundError``; a change the write would refuse is refused alike, by a charge on an
    invoice (``LessonChargedError``) or on a closed account (``PrepaidAccountClosedError``). Two exceptions are
    quoted, and only the write refuses them: a start at which the student already has a lesson
    (``LessonAlreadyExistsError``) and a ``held`` lesson moved ahead (``LessonNotStartedError``; ``holdable``).

    A party that is no student is ``UnknownStudentError``, an own rate off rule G ``RateNotQuarterHourError`` - as
    for ``create_lesson``."""
    lesson = None if lesson_id is None else await get_lesson(session, lesson_id)
    sent: dict[str, Any] = {"student_party_id": student_id, "starts_at": starts_at, "minutes": minutes}
    if rate_cents_per_hour is not UNSET:
        sent["rate_cents_per_hour"] = rate_cents_per_hour
    changes = sent if lesson is None else _changed(lesson, sent)
    if lesson is not None and changes:
        await charges.require_not_charged(session, lesson.id)
    if "student_party_id" in changes:
        await require_named_student(session, student_id)
    if rate_cents_per_hour is not UNSET and rate_cents_per_hour is not None:
        require_quarter_hour_rate(rate_cents_per_hour)

    if lesson is not None and lesson.billable and not _resolves_payer(lesson, changes):
        payer_id = lesson.payer_party_id
    else:
        payer_id = (await resolve_payer(session, student_id)).payer_id
    # Never added to the session: the lesson as the write would make it.
    quoted = Lesson(
        id=QUOTED if lesson is None else lesson.id,
        student_party_id=student_id,
        payer_party_id=payer_id,
        subject="" if lesson is None else lesson.subject,
        starts_at=starts_at,
        minutes=minutes,
        rate_cents_per_hour=changes.get("rate_cents_per_hour", None if lesson is None else lesson.rate_cents_per_hour),
        billable=lesson is not None and lesson.billable,
    )
    price = await price_after_edit(
        session,
        quoted,
        default_cents_per_hour=default_cents_per_hour,
        reprice=lesson is not None and _reprices(lesson, changes),
    )
    names = await display_names(session, [payer_id] if payer_id is not None else [])
    return Quote(
        price=price,
        payer_id=payer_id,
        payer_name=names.get(payer_id) if payer_id is not None else None,
        route=payers.route_lesson(payer_id, berlin_day(starts_at), await payers.route_marks(session, [payer_id])),
        holdable=is_holdable(starts_at, now),
    )


def lesson_end() -> ColumnElement[datetime]:
    """When a lesson ends: its start plus its minutes."""
    return Lesson.starts_at + type_coerce(func.make_interval(0, 0, 0, 0, 0, Lesson.minutes), Interval)


async def list_lessons(
    session: AsyncSession,
    *,
    limit: int,
    offset: int,
    from_day: date | None = None,
    to_day: date | None = None,
    student_id: uuid.UUID | None = None,
    status: LessonStatus | None = None,
    payer_id: uuid.UUID | None = None,
    billable: bool | None = None,
    ended: bool | None = None,
    confirmed: bool | None = None,
    holdable: bool | None = None,
    now: datetime | None = None,
) -> tuple[list[Lesson], int]:
    """Return one page of lessons by start, plus the size of the filtered set (``lesson_filters``).

    Filters never fail: a combination nothing can match (a reversed range, a party without lessons) is an empty page.
    """
    filters = lesson_filters(
        from_day=from_day,
        to_day=to_day,
        student_id=student_id,
        status=status,
        payer_id=payer_id,
        billable=billable,
        ended=ended,
        confirmed=confirmed,
        holdable=holdable,
        now=now,
    )
    total = await session.scalar(select(func.count()).select_from(Lesson).where(*filters))
    lessons = await session.scalars(
        select(Lesson).where(*filters).order_by(Lesson.starts_at, Lesson.id).limit(limit).offset(offset)
    )
    return list(lessons), total or 0


def lesson_filters(
    *,
    from_day: date | None = None,
    to_day: date | None = None,
    student_id: uuid.UUID | None = None,
    status: LessonStatus | None = None,
    payer_id: uuid.UUID | None = None,
    billable: bool | None = None,
    ended: bool | None = None,
    confirmed: bool | None = None,
    holdable: bool | None = None,
    now: datetime | None = None,
) -> list[ColumnElement[bool]]:
    """The conditions of ``GET /lessons``' filters; ``None`` filters nothing.

    ``from_day`` and ``to_day`` are Berlin days, both included. ``ended`` compares a lesson's end with ``now``, the
    request's time: a lesson that ends at ``now`` has ended. ``payer_id`` is the stored payer (PD1).
    ``ended=True, confirmed=False`` is "not confirmed yet" (decision AA). ``holdable`` keeps the lessons whose start
    lets them be ticked at ``now`` (``True``, ``is_holdable``) or not yet (``False``), whatever their status; with
    ``confirmed=False`` it lists the lessons that may be ticked and nobody decided (decision AO).
    """
    filters: list[ColumnElement[bool]] = []
    if from_day is not None:
        filters.append(Lesson.starts_at >= berlin_midnight(from_day))
    if to_day is not None:
        filters.append(Lesson.starts_at < berlin_midnight(to_day + timedelta(days=1)))
    if student_id is not None:
        filters.append(Lesson.student_party_id == student_id)
    if status is not None:
        filters.append(Lesson.status == status)
    if payer_id is not None:
        filters.append(Lesson.payer_party_id == payer_id)
    if billable is not None:
        filters.append(Lesson.billable.is_(billable))
    if ended is not None:
        if now is None:
            raise ValueError("ended needs the request's time")
        filters.append(lesson_end() <= now if ended else lesson_end() > now)
    if confirmed is not None:
        filters.append(Lesson.confirmed_at.is_not(None) if confirmed else Lesson.confirmed_at.is_(None))
    if holdable is not None:
        if now is None:
            raise ValueError("holdable needs the request's time")
        may_be_held = is_holdable(Lesson.starts_at, now)
        filters.append(may_be_held if holdable else ~may_be_held)
    return filters


async def get_lesson(session: AsyncSession, lesson_id: uuid.UUID) -> Lesson:
    lesson = await session.get(Lesson, lesson_id)
    if lesson is None:
        raise LessonNotFoundError(f"No lesson with id {lesson_id}")

    return lesson


async def create_lesson(
    session: AsyncSession,
    *,
    student_id: uuid.UUID,
    subject: str,
    starts_at: datetime,
    minutes: int,
    rate_cents_per_hour: int | None = None,
    note: str | None = None,
    calendar_event_id: uuid.UUID | None = None,
    status: LessonStatus = LessonStatus.PLANNED,
    decided: bool = False,
    now: datetime | None = None,
    charging: Charging,
) -> Lesson:
    """Add a lesson - by hand, or for an occurrence of the lesson calendar (``calendar_event_id``; the import and an
    assignment). It starts ``planned`` and not billable, or - added by hand as ``held`` - ticked: billable, with its
    payer stored (PD1), and charged to its payer's credit account when it routes there (``settle_prepaid``).
    ``decided`` says that a person added it (decision AA): a lesson that starts in another status than ``planned`` is
    then confirmed at once. ``now``, the request's time of a person's write, refuses a ``held`` lesson that starts
    more than ``HELD_WINDOW`` later (``require_started``) before anything is stored."""
    await require_named_student(session, student_id)
    if rate_cents_per_hour is not None:
        require_quarter_hour_rate(rate_cents_per_hour)
    require_started(status, starts_at, now=now)

    billable = status == LessonStatus.HELD
    lesson = Lesson(
        student_party_id=student_id,
        subject=subject,
        starts_at=starts_at,
        minutes=minutes,
        status=status,
        billable=billable,
        payer_party_id=await payers.lesson_payer(session, student_id=student_id, billable=billable),
        rate_cents_per_hour=rate_cents_per_hour,
        note=note,
        calendar_event_id=calendar_event_id,
        confirmed_at=func.now() if decided and status != LessonStatus.PLANNED else None,
    )
    async with _unique_start(session):
        session.add(lesson)

    await session.refresh(lesson)
    await settle_prepaid(session, lesson, charging=charging)
    return lesson


# The columns of a recorded cancellation (decision AC): a status set through `update_lesson` clears them all.
CANCELLATION_DETAILS = ("cancellation_kind", "cancelled_at", "cancellation_channel", "cancellation_reason")

_TAKING_BACK = frozenset({LessonStatus.PLANNED, LessonStatus.HELD})
"""The statuses that take a cancellation back - from ``cancelled`` or ``not_held`` - while ``Abgesagt`` may stay."""

MARK_CANCELLED_CATEGORY = "billing.mark_cancelled_category"
"""The job that adds ``Abgesagt`` to the appointment of a lesson recorded ``cancelled`` (decision AD); its payload and
key are the lesson's id. Its handler, ``mark_cancelled_category``, is in ``jobs.py``, which imports this module: the
kind lives here, beside the one write that stores it."""


async def update_lesson(
    session: AsyncSession,
    lesson_id: uuid.UUID,
    *,
    status: LessonStatus | None = None,
    billable: bool | None = None,
    student_id: uuid.UUID | None = None,
    subject: str | None = None,
    starts_at: datetime | None = None,
    minutes: int | None = None,
    rate_cents_per_hour: int | None | Unset = UNSET,
    note: str | None | Unset = UNSET,
    decided: bool = False,
    now: datetime | None = None,
    charging: Charging,
) -> Lesson:
    """Change the given fields, then bring the lesson's charge on a credit account in line (``settle_prepaid``): a
    change of the student, the Berlin day or the own rate prices it afresh, a change of the minutes alone keeps its
    frozen rate (billing spec, "Corrections").

    ``_update_lesson`` says the rest."""
    lesson, reprice = await _update_lesson(
        session,
        lesson_id,
        status=status,
        billable=billable,
        student_id=student_id,
        subject=subject,
        starts_at=starts_at,
        minutes=minutes,
        rate_cents_per_hour=rate_cents_per_hour,
        note=note,
        decided=decided,
        now=now,
    )
    await settle_prepaid(session, lesson, charging=charging, reprice=reprice)
    return lesson


async def _update_lesson(
    session: AsyncSession,
    lesson_id: uuid.UUID,
    *,
    status: LessonStatus | None,
    billable: bool | None,
    student_id: uuid.UUID | None,
    subject: str | None,
    starts_at: datetime | None,
    minutes: int | None,
    rate_cents_per_hour: int | None | Unset,
    note: str | None | Unset,
    decided: bool,
    now: datetime | None,
) -> tuple[Lesson, bool]:
    """Change the given fields; return the lesson and whether the change moves what its rate depends on - the
    student, the Berlin day or the own rate (``_reprices``). ``None`` means unchanged for the ``NOT NULL`` columns,
    ``UNSET`` for the others, whose ``None`` clears them. A field sent with its current value changes nothing, and
    neither does an empty body.

    The lesson is locked first: two overlapping changes of one lesson - a tick and a move to ``planned`` - must not
    combine into a row ``ck_lesson_billable_status`` refuses. A lesson with an active charge on an invoice is
    ``LessonChargedError``, whatever is sent: its invoice is discarded or cancelled first. A change that makes the
    lesson billable stores its payer (PD1, ``_resolves_payer``).

    ``decided`` says the change is a person's decision (decision AA): a ``status`` or a ``billable`` sent then
    confirms a lesson that ends up in another status than ``planned`` - also when the value equals the stored one,
    since deciding to keep it is a decision. A lesson that ends up ``planned`` is unconfirmed, whoever moves it. The
    import never passes ``decided``.

    ``now`` is the request's time of a person's write: a change that leaves the lesson ``held`` with a start more than
    ``HELD_WINDOW`` later is ``LessonNotStartedError`` before anything is changed (``require_started``) - a tick, a
    ``held`` lesson moved ahead, and any other change of a ``held`` lesson that starts that late.

    A ``cancelled`` or ``not_held`` lesson set to ``planned`` or ``held`` takes its cancellation back. Its occurrence is
    then stored as cancelled and what was acknowledged of it ends (``dismissed`` cleared), whatever an import has seen:
    the job, or the maintainer, may have set ``Abgesagt`` since. The next import reads the calendar: with the category
    it flags the occurrence, until it goes or the maintainer dismisses it, and never cancels the lesson again; without
    it the calendar agrees (billing spec, "``Abgesagt`` in the calendar").
    """
    lesson = await _get_lesson_for_update(session, lesson_id)
    await charges.require_not_charged(session, lesson.id)
    if student_id is not None and student_id != lesson.student_party_id:
        await require_named_student(session, student_id)

    sent: dict[str, Any] = {
        name: value
        for name, value in (
            ("status", status),
            ("billable", billable_after(lesson, status=status, billable=billable)),
            ("student_party_id", student_id),
            ("subject", subject),
            ("starts_at", starts_at),
            ("minutes", minutes),
        )
        if value is not None
    }
    if rate_cents_per_hour is not UNSET:
        if rate_cents_per_hour is not None:
            require_quarter_hour_rate(rate_cents_per_hour)
        sent["rate_cents_per_hour"] = rate_cents_per_hour
    if note is not UNSET:
        sent["note"] = note

    changes = _changed(lesson, sent)
    require_started(changes.get("status", lesson.status), changes.get("starts_at", lesson.starts_at), now=now)
    if "status" in changes:
        # A status set here takes a recorded cancellation back; `record_cancellation` writes it again after this.
        changes.update(dict.fromkeys(CANCELLATION_DETAILS))
    if changes.get("status", lesson.status) == LessonStatus.PLANNED:
        if lesson.confirmed_at is not None:
            changes["confirmed_at"] = None
    elif decided and lesson.confirmed_at is None and (status is not None or billable is not None):
        changes["confirmed_at"] = func.now()
    if not changes:
        return lesson, False
    reprice = _reprices(lesson, changes)
    if _resolves_payer(lesson, changes):
        changes["payer_party_id"] = await payers.lesson_payer(
            session,
            student_id=changes.get("student_party_id", lesson.student_party_id),
            billable=changes.get("billable", lesson.billable),
        )

    taken_back = lesson.status not in _TAKING_BACK and changes.get("status") in _TAKING_BACK
    async with _unique_start(session):
        for name, value in changes.items():
            setattr(lesson, name, value)
    if taken_back:
        await _keep_taken_back(session, lesson)

    await session.refresh(lesson)
    return lesson, reprice


async def record_cancellation(
    session: AsyncSession,
    lesson_id: uuid.UUID,
    *,
    kind: CancellationKind,
    status: LessonStatus,
    cancelled_at: datetime | None = None,
    channel: CancellationChannel | None = None,
    reason: CancellationReason | None = None,
    billable: bool,
    charging: Charging,
) -> Lesson:
    """Record who cancelled a lesson, when and how, with its status and ``billable``, in one write (billing spec,
    "Cancellations"). A person's decision, so it confirms the lesson (decision AA). ``billable`` is what was sent:
    a late cancellation or a no-show is never billable by itself (decision M); a billable one stores its payer (PD1)
    and is charged to its payer's credit account like any lesson (``settle_prepaid``).
    ``reason`` is stored as sent, so a request without one clears it (M21); nothing reads it to decide anything.
    Idempotent: the same request again changes nothing in the lesson. A lesson with an active charge on an invoice is
    ``LessonChargedError``, as for every edit (``update_lesson``).

    A ``cancelled`` lesson with an occurrence stores ``MARK_CANCELLED_CATEGORY`` in the same transaction, one pending
    job per lesson: its handler adds ``Abgesagt`` to the appointment, reading first (billing spec, "``Abgesagt`` in the
    calendar"). Every other cancellation, and a lesson added by hand, writes nothing to the calendar.

    The combination is the caller's to check against the table (``CancellationRequest``); the database refuses one
    off it (``ck_lesson_cancellation``, ``ck_lesson_cancellation_reason``).
    """
    lesson, reprice = await _update_lesson(
        session,
        lesson_id,
        status=status,
        billable=billable,
        student_id=None,
        subject=None,
        starts_at=None,
        minutes=None,
        rate_cents_per_hour=UNSET,
        note=UNSET,
        decided=True,
        now=None,
    )
    details = dict(zip(CANCELLATION_DETAILS, (kind, cancelled_at, channel, reason), strict=True))
    if any(getattr(lesson, name) != value for name, value in details.items()):
        for name, value in details.items():
            setattr(lesson, name, value)
        await session.flush()
        await session.refresh(lesson)
    if lesson.status is LessonStatus.CANCELLED and lesson.calendar_event_id is not None:
        key = str(lesson.id)
        await queue.enqueue(session, MARK_CANCELLED_CATEGORY, {"lesson_id": key}, dedupe_key=key)
    await settle_prepaid(session, lesson, charging=charging, reprice=reprice)
    return lesson


async def resolve_lesson_payer(session: AsyncSession, lesson_id: uuid.UUID, *, charging: Charging) -> Lesson:
    """Resolve the payer of a lesson afresh and store it: the maintainer's choice when the CRM's payer changed (PD1).

    A lesson that is not billable keeps no payer, so nothing changes for it. A lesson with an active charge on an
    invoice keeps the payer it was billed to (``LessonChargedError``). The new payer's route decides the lesson's
    charge on a credit account (``settle_prepaid``): one moved to another account keeps its frozen rate.
    """
    lesson = await _get_lesson_for_update(session, lesson_id)
    await charges.require_not_charged(session, lesson.id)

    lesson.payer_party_id = await payers.lesson_payer(
        session, student_id=lesson.student_party_id, billable=lesson.billable
    )
    await session.flush()
    await settle_prepaid(session, lesson, charging=charging)
    return lesson


async def preview_cancellation(
    session: AsyncSession, lesson_id: uuid.UUID, *, cancelled_at: datetime | None, default_cents_per_hour: int
) -> tuple[int | None, builder.Price]:
    """What a cancellation reaching the maintainer at ``cancelled_at`` would show before it is saved:
    ``minutes_before`` and the lesson's price as its read shows it (``lesson_read``). Reads the lesson and stores
    nothing."""
    lesson = await get_lesson(session, lesson_id)
    read = await lesson_read(session, lesson, default_cents_per_hour=default_cents_per_hour)
    return minutes_before(lesson.starts_at, cancelled_at), read.price


LATE_NOTICE_HOURS = 24
"""The 24 hours of the terms (M12): a family's cancellation that reaches the maintainer less than this before the
start is late."""
LATE_NOTICE_MINUTES = LATE_NOTICE_HOURS * 60
"""``LATE_NOTICE_HOURS`` in the whole minutes of ``minutes_before``: 1439 is late, 1440 in time."""


class Notice(enum.StrEnum):
    """How early a cancellation came (M12): `late` under 1440 minutes (24 hours) before the start, `in_time` from 1440
    on."""

    LATE = "late"
    IN_TIME = "in_time"


@dataclass(frozen=True)
class Suggestion:
    """The 24-hour suggestion (M12, SF2-6): computed for the preview and the read, never stored, and never read by a
    write - ``billable`` stays what the maintainer sends (decision M)."""

    notice: Notice | None
    """``late`` or ``in_time``; ``None`` without a time, so always for a no-show."""
    suggest_billable: bool | None
    """``True`` for a late family cancellation and a no-show, ``False`` for one in time and the maintainer's; ``None``
    for a family's cancellation without a time - the status the maintainer chose is the record."""


def suggestion(kind: CancellationKind, minutes: int | None) -> Suggestion:
    """The suggestion for a cancellation of ``kind`` that came ``minutes`` before the start (``minutes_before``)."""
    notice = None if minutes is None else Notice.LATE if minutes < LATE_NOTICE_MINUTES else Notice.IN_TIME
    match kind:
        case CancellationKind.FAMILY:
            return Suggestion(notice, None if notice is None else notice is Notice.LATE)
        case CancellationKind.MAINTAINER:
            return Suggestion(notice, False)
        case CancellationKind.NO_SHOW:
            return Suggestion(None, True)
        case _:
            assert_never(kind)


def minutes_before(starts_at: datetime, cancelled_at: datetime | None) -> int | None:
    """The whole minutes from ``cancelled_at`` to the start, negative when the cancellation came after it; ``None``
    without a time. Both are whole minutes, so the division is exact across both clock changes."""
    if cancelled_at is None:
        return None
    # In UTC: two datetimes that share a zone subtract by wall clock, which is off by an hour across a clock change.
    return (starts_at.astimezone(UTC) - cancelled_at.astimezone(UTC)) // timedelta(minutes=1)


@overload
def is_holdable(starts_at: datetime, now: datetime) -> bool: ...
@overload
def is_holdable(starts_at: InstrumentedAttribute[datetime], now: datetime) -> ColumnElement[bool]: ...
def is_holdable(starts_at: datetime | InstrumentedAttribute[datetime], now: datetime) -> bool | ColumnElement[bool]:
    """Whether a lesson that starts at ``starts_at`` may be ticked at ``now`` (decision AO): it starts at most
    ``HELD_WINDOW`` later, exactly that included, or has started. One comparison for a datetime and for the column."""
    return starts_at <= now + HELD_WINDOW


def require_started(status: LessonStatus, starts_at: datetime, *, now: datetime | None) -> None:
    """Refuse a lesson that would be ``held`` while it starts more than ``HELD_WINDOW`` after ``now`` (decision AO):
    a lesson is ticked once it is about to start, not ahead (``is_holdable``). ``None`` checks nothing: only a
    person's write passes the request's time - the import never ticks, and a cancellation is never refused for its
    time."""
    if now is not None and status == LessonStatus.HELD and not is_holdable(starts_at, now):
        raise LessonNotStartedError("held more than HELD_WINDOW before the start")


def billable_after(lesson: Lesson, *, status: LessonStatus | None, billable: bool | None) -> bool:
    """Return the lesson's ``billable`` after a change of ``status`` and ``billable`` (``None``: not sent).

    Entering a status sets its default: the tick (``held``) makes a lesson billable, every other status does not, so
    a billable lesson moved to ``planned`` or ``not_held`` - or to ``cancelled`` - loses the flag. Sending the status
    the lesson already has enters nothing: a ``held`` lesson whose flag was switched off (goodwill) stays off. A
    ``billable`` sent along wins over the default, and ``true`` needs a status of ``BILLABLE_STATUSES``.
    """
    new_status = lesson.status if status is None else status
    if billable is None:
        return lesson.billable if new_status == lesson.status else new_status == LessonStatus.HELD
    if billable and new_status not in BILLABLE_STATUSES:
        raise LessonNotBillableError(f"A {new_status} lesson cannot be billable")

    return billable


def _changed(lesson: Lesson, sent: Mapping[str, Any]) -> dict[str, Any]:
    """The fields of ``sent`` whose value the lesson does not have yet: one sent with its current value is no change."""
    return {name: value for name, value in sent.items() if getattr(lesson, name) != value}


def _reprices(lesson: Lesson, changes: Mapping[str, Any]) -> bool:
    """Whether ``changes`` move what the lesson's rate depends on (``resolve_rate``): its student, its Berlin day or
    its own rate. A charge is then priced afresh; a change of the minutes alone keeps the frozen rate (billing spec,
    "Corrections")."""
    moved_day = "starts_at" in changes and berlin_day(changes["starts_at"]) != berlin_day(lesson.starts_at)
    return moved_day or "student_party_id" in changes or "rate_cents_per_hour" in changes


def _resolves_payer(lesson: Lesson, changes: Mapping[str, Any]) -> bool:
    """Whether ``changes`` set the lesson's payer afresh (PD1): it becomes billable, or a billable lesson changes its
    student or its Berlin day - and a lesson that stops being billable drops its payer. Every other edit keeps the
    stored payer, even when the CRM's payer has changed since."""
    if "billable" in changes:
        return True
    if not lesson.billable:
        return False

    moved_day = "starts_at" in changes and berlin_day(changes["starts_at"]) != berlin_day(lesson.starts_at)
    return moved_day or "student_party_id" in changes


async def abgesagt_written(session: AsyncSession, lesson_id: uuid.UUID) -> None:
    """The calendar carries ``Abgesagt`` for this lesson now. If its cancellation was taken back while the job wrote, an
    import may have found the calendar without the category since, so the next one would read it as new."""
    try:
        lesson = await _get_lesson_for_update(session, lesson_id)
    except LessonNotFoundError:
        return
    if lesson.status in _TAKING_BACK:
        await _keep_taken_back(session, lesson)


async def _keep_taken_back(session: AsyncSession, lesson: Lesson) -> None:
    """Store the occurrence of a lesson whose cancellation was taken back as cancelled, whether or not the calendar
    carries ``Abgesagt``: the import must not read it as a new cancellation. An acknowledgment made before - an
    assignment, a dismissed change - must not silence it."""
    if lesson.calendar_event_id is None:
        return
    await session.execute(
        update(CalendarEvent)
        .where(CalendarEvent.id == lesson.calendar_event_id)
        .values(dismissed=False, cancelled=True)
    )


async def _get_lesson_for_update(session: AsyncSession, lesson_id: uuid.UUID) -> Lesson:
    lesson = await session.scalar(
        select(Lesson).where(Lesson.id == lesson_id).with_for_update().execution_options(populate_existing=True)
    )
    if lesson is None:
        raise LessonNotFoundError(f"No lesson with id {lesson_id}")

    return lesson


@asynccontextmanager
async def _unique_start(session: AsyncSession) -> AsyncGenerator[None]:
    """Write the change made inside the block in a SAVEPOINT and translate a ``uq_lesson_student_start`` conflict.

    Uniqueness is decided by the constraint, not by check-then-insert, so two overlapping requests cannot both pass:
    the second waits on the index and then fails here, not as a 500. Any other violation is raised as it is. The
    change must happen *inside* the block: ``begin_nested()`` first flushes whatever is pending into the enclosing
    transaction, where a violation would take it down.
    """
    try:
        async with session.begin_nested():
            yield
            await session.flush()
    except IntegrityError as exc:
        if violated_constraint(exc) != _UNIQUE_START:
            raise
        raise LessonAlreadyExistsError(f"{_UNIQUE_START} violated") from exc
