"""The invoice preview: what one payer's selection of lessons would make, with its blockers, its warnings and its
fingerprint (billing spec, "Pricing, charges and invoices", PD2, PD4; SF5-4).

The preview stores nothing and changes no row. It reads the lessons, their charges, the CRM's payers now, the
payer's sevDesk contact, manual mark and open credit account, the subjects' linked parts, the students' rates and
first names. Every blocker of
the closed list is reported at once (``PreviewBlocker``); a warning blocks nothing (``PreviewWarning``). Only a
selection without a blocker is planned: then sevDesk is read for the parts' names (PD4) - through ``translated``, so a
failed read is ``sevdesk_unavailable`` and a refusal ``sevdesk_refused`` - and ``build_invoice`` plans the invoice at
``now``. Its fingerprint covers everything the create would send and store: the payer, its contact and the planned
invoice with every position's rate, minutes, amount, description and part name (decision F).

Lessons of more than one stored payer are ``MixedPayersError``; an id that names no lesson ``LessonNotFoundError``.
"""

import hashlib
import json
import uuid
from collections.abc import Collection, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db.models import Lesson, Person, SevdeskContact
from app.core.logging import get_logger
from app.services.crm.names import display_names
from app.services.crm.payers import PayerResolution, resolve_payer

from . import builder
from .berlin import berlin_day
from .charges import active_charge
from .errors import LessonNotFoundError, MixedPayersError, SevdeskUnavailableError
from .lessons import lesson_end
from .payers import LessonRoute, RouteMarks, route_lesson, route_marks
from .rates import as_billable, student_rates
from .sevdesk import SevdeskConnect, translated
from .subject_parts import linked_parts

FINGERPRINT_VERSION = 1
"""Part of every fingerprint: a change of what it covers changes the version, so no old preview passes for new."""

logger = get_logger(__name__)


class PreviewBlocker(StrEnum):
    """The closed list of what stops a selection from becoming an invoice; reported all at once, in this order."""

    LESSON_NOT_OPEN = "lesson_not_open"
    """The lesson is not billable or already has an active charge."""
    LESSON_NOT_ENDED = "lesson_not_ended"
    """The lesson ends after now."""
    PAYER_AMBIGUOUS = "payer_ambiguous"
    """The student has more than one payer in the CRM now."""
    PAYER_MISSING = "payer_missing"
    """The lesson is billable and has no stored payer (PD1)."""
    NO_SEVDESK_CONTACT = "no_sevdesk_contact"
    """The payer has no sevDesk contact (decision J)."""
    MANUAL_PAYER = "manual_payer"
    """The payer is billed by hand (PD5)."""
    PREPAID_PAYER = "prepaid_payer"
    """The lesson belongs to a credit account: its route is ``prepaid``, so it is settled to the account."""
    SUBJECT_WITHOUT_PART = "subject_without_part"
    """The lesson's label is no CRM subject linked to a part in the sevDesk account (PD4)."""


class PreviewWarning(StrEnum):
    """The closed list of what the maintainer should see before creating; a warning blocks nothing."""

    PAYER_CHANGED = "payer_changed"
    """The payer stored on the lesson is not the one the CRM resolves now (PD1): creating keeps the stored payer,
    ``resolve-payer`` takes the CRM's."""


@dataclass(frozen=True, slots=True)
class Finding[Code: StrEnum]:
    """A blocker or a warning, with the lessons of the selection it concerns."""

    code: Code
    lesson_ids: tuple[uuid.UUID, ...]


@dataclass(frozen=True, slots=True)
class InvoicePreview:
    lesson_ids: tuple[uuid.UUID, ...]
    """The selection, by start."""
    payer_id: uuid.UUID | None
    """The lessons' stored payer; ``None`` when none of them has one."""
    payer_name: str | None
    sevdesk_contact_id: str | None
    """The payer's sevDesk contact, as the fingerprint covers it; ``None`` without one."""
    blockers: tuple[Finding[PreviewBlocker], ...]
    warnings: tuple[Finding[PreviewWarning], ...]
    invoice: builder.PlannedInvoice | None
    """The planned invoice; ``None`` while a blocker is reported."""
    fingerprint: str | None
    """What the create compares (PD2); ``None`` while a blocker is reported."""


async def preview_invoice(
    session: AsyncSession,
    connect: SevdeskConnect,
    lesson_ids: Sequence[uuid.UUID],
    *,
    sevdesk_account_id: int | None,
    default_cents_per_hour: int,
    now: datetime,
) -> InvoicePreview:
    """Preview the invoice for ``lesson_ids``, one payer's lessons, at ``now``; reads only.
    ``sevdesk_account_id`` is the account whose subject links count (``linked_parts``)."""
    selected = await _lessons(session, lesson_ids, now)
    lessons = [state.lesson for state in selected]
    payers = {lesson.payer_party_id for lesson in lessons if lesson.payer_party_id is not None}
    if len(payers) > 1:
        raise MixedPayersError(f"{len(lesson_ids)} lessons name {len(payers)} payers")
    payer_id = next(iter(payers), None)

    students = {lesson.student_party_id for lesson in lessons}
    resolutions = {student: await resolve_payer(session, student) for student in sorted(students)}
    contact_id, marks = await _payer_marks(session, payer_id)
    part_ids = await linked_parts(session, sevdesk_account_id)

    blockers: dict[PreviewBlocker, list[uuid.UUID]] = {code: [] for code in PreviewBlocker}
    warnings: dict[PreviewWarning, list[uuid.UUID]] = {code: [] for code in PreviewWarning}
    for state in selected:
        lesson = state.lesson
        lesson_blockers, lesson_warnings = lesson_findings(
            lesson,
            route=route_lesson(lesson.payer_party_id, berlin_day(lesson.starts_at), marks),
            resolution=resolutions[lesson.student_party_id],
            contact_linked=contact_id is not None,
            part_ids=part_ids,
        )
        for code in [*_open_blockers(state), *lesson_blockers]:
            blockers[code].append(lesson.id)
        for code in lesson_warnings:
            warnings[code].append(lesson.id)

    names = await display_names(session, [payer_id] if payer_id is not None else [])
    preview = InvoicePreview(
        lesson_ids=tuple(lesson.id for lesson in lessons),
        payer_id=payer_id,
        payer_name=names.get(payer_id) if payer_id is not None else None,
        sevdesk_contact_id=contact_id,
        blockers=findings(blockers),
        warnings=findings(warnings),
        invoice=None,
        fingerprint=None,
    )
    if preview.blockers:
        return preview

    # No blocker: every lesson is open and ended, its payer stored, linked and billed by invoice, its subject mapped.
    assert payer_id is not None and contact_id is not None
    parts = await read_parts(connect, {lesson.subject: part_ids[lesson.subject] for lesson in lessons})
    invoice = builder.build_invoice(
        [as_billable(lesson) for lesson in lessons],
        rates=await student_rates(session, students),
        default_cents_per_hour=default_cents_per_hour,
        first_names=await first_names(session, students),
        parts=parts,
        as_of=now,
    )
    return InvoicePreview(
        lesson_ids=preview.lesson_ids,
        payer_id=payer_id,
        payer_name=preview.payer_name,
        sevdesk_contact_id=contact_id,
        blockers=(),
        warnings=preview.warnings,
        invoice=invoice,
        fingerprint=fingerprint(invoice, payer_id=payer_id, sevdesk_contact_id=contact_id),
    )


def fingerprint(
    invoice: builder.PlannedInvoice | builder.PlannedTopup,
    *,
    payer_id: uuid.UUID,
    sevdesk_contact_id: str,
    prepaid_account_id: uuid.UUID | None = None,
    topup_count: int = 0,
    newest_topup_id: uuid.UUID | None = None,
) -> str:
    """The fingerprint of what a create would send and store (PD2): the payer, its contact, a top-up's credit account
    with the number of its top-ups and the newest of them (``None`` before the first), and the whole planned invoice -
    dates, texts and every position with its frozen rate, minutes, amount, description and part name. The top-ups
    make a preview outdated once a create stored one after it: one preview creates one top-up. The number is what
    pins it - top-ups are never deleted, so it only grows - whatever their ``created_at`` says."""
    covered: dict[str, object] = {
        "version": FINGERPRINT_VERSION,
        "payer_id": str(payer_id),
        "sevdesk_contact_id": sevdesk_contact_id,
        "invoice": asdict(invoice),
    }
    if prepaid_account_id is not None:
        covered["prepaid_account_id"] = str(prepaid_account_id)
        covered["topup_count"] = topup_count
        covered["newest_topup_id"] = str(newest_topup_id) if newest_topup_id is not None else "none"
    canonical = json.dumps(covered, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=_plain)
    return hashlib.sha256(canonical.encode()).hexdigest()


def _plain(value: object) -> str:
    """A value JSON has no form for, as a string: a day, an id; a ``RateSource`` is a ``str`` already."""
    if isinstance(value, date | uuid.UUID):
        return str(value)
    raise TypeError(f"{type(value).__name__} is not part of a fingerprint")


@dataclass(frozen=True, slots=True)
class _LessonState:
    """A selected lesson with the two parts of ``is_open`` besides ``billable``, read by the same predicates."""

    lesson: Lesson
    charged: bool
    """It has an active charge (``active_charge``)."""
    ended: bool
    """Its end is ``now`` or earlier (``lesson_end``), as ``is_open`` has it."""


async def _lessons(session: AsyncSession, lesson_ids: Sequence[uuid.UUID], now: datetime) -> list[_LessonState]:
    """The lessons by start, each with its charge and end at ``now``; an id without a lesson is
    ``LessonNotFoundError``."""
    rows = list(
        await session.execute(
            select(Lesson, active_charge(), lesson_end() <= now)
            .where(Lesson.id.in_(lesson_ids))
            .order_by(Lesson.starts_at, Lesson.id)
        )
    )
    if len(rows) != len(set(lesson_ids)):
        raise LessonNotFoundError(f"{len(set(lesson_ids)) - len(rows)} of the lessons do not exist")
    return [_LessonState(lesson, charged, ended) for lesson, charged, ended in rows]


async def _payer_marks(session: AsyncSession, payer_id: uuid.UUID | None) -> tuple[str | None, RouteMarks]:
    """The payer's sevDesk contact id, if linked, and the marks ``route_lesson`` reads: the payer's own manual mark
    and open credit account."""
    if payer_id is None:
        return None, await route_marks(session, [])
    contact_id = await session.scalar(select(SevdeskContact.sevdesk_id).where(SevdeskContact.party_id == payer_id))
    return contact_id, await route_marks(session, [payer_id])


def _open_blockers(state: _LessonState) -> list[PreviewBlocker]:
    """The blockers of a lesson that is not open.

    ``is_open`` is the conjunction billable, ended, uncharged - the same predicates the billable-lessons list uses.
    The closed list names two codes for it, so the preview splits it: not billable or charged is
    ``lesson_not_open``, not ended ``lesson_not_ended``; a lesson that fails both reports both."""
    found = []
    if not state.lesson.billable or state.charged:
        found.append(PreviewBlocker.LESSON_NOT_OPEN)
    if not state.ended:
        found.append(PreviewBlocker.LESSON_NOT_ENDED)
    return found


def lesson_findings(
    lesson: Lesson,
    *,
    route: LessonRoute,
    resolution: PayerResolution,
    contact_linked: bool,
    part_ids: Mapping[str, int],
) -> tuple[list[PreviewBlocker], list[PreviewWarning]]:
    """The blockers and warnings of a lesson that need no sevDesk read - the preview's and a payer block's
    (``blocks.py``) alike: its student's payer now (``resolution``), its stored payer's sevDesk contact
    (``contact_linked``) and route, and its subject's part. Whether the lesson is open is the preview's own check."""
    blockers = []
    warnings = []
    if resolution.ambiguous:
        blockers.append(PreviewBlocker.PAYER_AMBIGUOUS)
    if lesson.billable and lesson.payer_party_id is None:
        blockers.append(PreviewBlocker.PAYER_MISSING)
    if lesson.payer_party_id is not None:
        if not contact_linked:
            blockers.append(PreviewBlocker.NO_SEVDESK_CONTACT)
        if route is LessonRoute.MANUAL:
            blockers.append(PreviewBlocker.MANUAL_PAYER)
        if route is LessonRoute.PREPAID:
            blockers.append(PreviewBlocker.PREPAID_PAYER)
        if _payer_changed(lesson.payer_party_id, resolution):
            warnings.append(PreviewWarning.PAYER_CHANGED)
    if lesson.subject not in part_ids:
        blockers.append(PreviewBlocker.SUBJECT_WITHOUT_PART)
    return blockers, warnings


def _payer_changed(stored: uuid.UUID, resolution: PayerResolution) -> bool:
    """The CRM resolves one payer now, and another than the stored one; an ambiguous one is ``payer_ambiguous``."""
    return resolution.payer_id is not None and resolution.payer_id != stored


def findings[Code: StrEnum](found: Mapping[Code, list[uuid.UUID]]) -> tuple[Finding[Code], ...]:
    """The codes that concern a lesson, each with its lessons, in the order of ``found``."""
    return tuple(Finding(code, tuple(lesson_ids)) for code, lesson_ids in found.items() if lesson_ids)


async def read_parts(
    connect: SevdeskConnect, wanted: Mapping[str, int], *, event: str = "invoice_preview"
) -> dict[str, builder.Part]:
    """Each subject's part with the name sevDesk holds now (PD4). A linked part sevDesk does not list is
    ``sevdesk_unavailable``: sevDesk answered what the preview cannot use."""
    async with translated(event), connect() as client:
        listed = {part.id: part.name for part in await client.parts()}
    if missing := set(wanted.values()) - listed.keys():
        logger.warning(f"{event}_part_unknown", count=len(missing))
        raise SevdeskUnavailableError(f"{len(missing)} linked parts are not in sevDesk")
    return {subject: builder.Part(part_id, listed[part_id]) for subject, part_id in wanted.items()}


async def first_names(session: AsyncSession, students: Collection[uuid.UUID]) -> dict[uuid.UUID, str]:
    """Each student's CRM first name, whole: a description names the child when the invoice holds several."""
    found = await session.execute(select(Person.party_id, Person.firstname).where(Person.party_id.in_(students)))
    return {party_id: firstname for party_id, firstname in found}
