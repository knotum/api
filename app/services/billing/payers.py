"""Who pays for a lesson (billing spec, decision I and PD1), where its invoice goes (decision J), who is billed by
hand (PD5) or from a credit account (decision S) - and so the route a lesson takes (``route_lesson``, the one route
rule) - and whose block is deferred (decision AB).

The marks ``route_lesson`` reads live here too: the manual marks (``manual_payers``) and the window of each payer's
open credit account (``prepaid_windows``), which ``prepaid.py`` writes and charges.

The payer is the CRM's (``resolve_payer``) and is stored on a lesson when it becomes billable, so a later change of
``pays_for`` leaves the lesson with the payer it had; ``lessons.py`` decides when, this module what. It is the one
writer of ``ext.sevdesk_contact`` (architecture test), of ``billing.manual_payer`` and of ``billing.payer_deferral``.
A contact id is stored as given: nothing here calls sevDesk, and no message repeats a contact id.
"""

import enum
import uuid
from collections.abc import Collection, Mapping, Set
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import delete, exists, func, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db.models import ManualPayer, PayerDeferral, PrepaidAccount, SevdeskContact
from app.services.crm.errors import PartyNotFoundError
from app.services.crm.payers import PayerResolution, resolve_payer

from .berlin import berlin_day
from .errors import DeferralNotAfterTodayError, PrepaidAccountAlreadyOpenError, SevdeskContactAlreadyLinkedError
from .locks import hold_party, lock_payer_mode


class LessonRoute(enum.StrEnum):
    """The path a lesson without an active charge takes; a charged lesson's charge says where it was billed."""

    INVOICE = "invoice"
    """On an invoice the knotum API creates in sevDesk."""
    MANUAL = "manual"
    """By hand: its payer is billed by hand (PD5), so it never reaches a draft."""
    PREPAID = "prepaid"
    """From its payer's credit account (decision S): settled to the account, not invoiced."""


@dataclass(frozen=True, slots=True)
class PrepaidWindow:
    """The window of a payer's open credit account: from ``opened_on`` on, with no end while the account is open."""

    account_id: uuid.UUID
    opened_on: date

    def holds(self, day: date) -> bool:
        """Whether a lesson on the Berlin day ``day`` belongs to the account."""
        return self.opened_on <= day


async def prepaid_windows(
    session: AsyncSession, payer_party_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, PrepaidWindow]:
    """The window of each payer among ``payer_party_ids`` that has an open account, in one statement.

    A closed account routes nothing - after a close, lessons inside its window go to the invoice (billing spec,
    "Closing") - so a window here has no end."""
    if not payer_party_ids:
        return {}
    found = await session.execute(
        select(PrepaidAccount.payer_party_id, PrepaidAccount.id, PrepaidAccount.opened_on).where(
            PrepaidAccount.payer_party_id.in_(set(payer_party_ids)), PrepaidAccount.closed_on.is_(None)
        )
    )
    return {payer_id: PrepaidWindow(account_id, opened_on) for payer_id, account_id, opened_on in found}


@dataclass(frozen=True, slots=True)
class RouteMarks:
    """What ``route_lesson`` reads about the payers: who is billed by hand, and the window of each open credit
    account."""

    manual: Set[uuid.UUID]
    prepaid: Mapping[uuid.UUID, PrepaidWindow]


async def route_marks(session: AsyncSession, payer_ids: Collection[uuid.UUID | None]) -> RouteMarks:
    """The marks of the parties among ``payer_ids``, in two statements; ``None`` is no party."""
    wanted = {payer_id for payer_id in payer_ids if payer_id is not None}
    return RouteMarks(await manual_payers(session, wanted), await prepaid_windows(session, wanted))


def route_lesson(payer_id: uuid.UUID | None, day: date, marks: RouteMarks) -> LessonRoute:
    """The route of a lesson on the Berlin day ``day`` whose payer is ``payer_id`` - the stored one (PD1), or for a
    quote the CRM's now: ``prepaid`` when the window of the payer's open credit account holds the day, else
    ``manual`` when the payer is billed by hand, else ``invoice`` - also without a payer, which the preview blocks
    (``payer_missing``). Pure: the caller reads the marks (``route_marks``).

    No payer has both: each write refuses the other's (``put_manual_payer``, ``open_prepaid_account``). Should the
    database hold both all the same, the account wins: neither route reaches a draft, and what is settled to the
    account stays a charge in the knotum API that can be voided."""
    if payer_id is None:
        return LessonRoute.INVOICE
    window = marks.prepaid.get(payer_id)
    if window is not None and window.holds(day):
        return LessonRoute.PREPAID
    if payer_id in marks.manual:
        return LessonRoute.MANUAL
    return LessonRoute.INVOICE


async def manual_payers(session: AsyncSession, payer_ids: Collection[uuid.UUID | None]) -> set[uuid.UUID]:
    """The parties among ``payer_ids`` that are billed by hand, in one statement; ``None`` is no party."""
    wanted = {payer_id for payer_id in payer_ids if payer_id is not None}
    if not wanted:
        return set()
    return set(await session.scalars(select(ManualPayer.party_id).where(ManualPayer.party_id.in_(wanted))))


async def linked_payers(session: AsyncSession, payer_ids: Collection[uuid.UUID]) -> set[uuid.UUID]:
    """The parties among ``payer_ids`` that have a sevDesk contact, in one statement."""
    if not payer_ids:
        return set()
    return set(await session.scalars(select(SevdeskContact.party_id).where(SevdeskContact.party_id.in_(payer_ids))))


@dataclass(frozen=True)
class StudentPayer:
    """Who pays for a student now, and how that payer is billed."""

    resolution: PayerResolution
    sevdesk_contact_linked: bool
    """Whether the payer has a sevDesk contact; ``False`` while the payer is ambiguous."""
    manual_billing: bool
    """Whether the payer is billed by hand; ``False`` while the payer is ambiguous."""


async def get_student_payer(session: AsyncSession, student_id: uuid.UUID) -> StudentPayer:
    """Resolve the party's payer as a lesson becoming billable now would store it.

    The party must exist, not hold the student role: a former student's lessons are still billed.
    """
    resolution = await resolve_payer(session, student_id)
    if resolution.payer_id is None:
        return StudentPayer(resolution, sevdesk_contact_linked=False, manual_billing=False)

    linked = bool(await session.scalar(select(exists().where(SevdeskContact.party_id == resolution.payer_id))))
    manual = resolution.payer_id in await manual_payers(session, [resolution.payer_id])
    return StudentPayer(resolution, sevdesk_contact_linked=linked, manual_billing=manual)


async def lesson_payer(session: AsyncSession, *, student_id: uuid.UUID, billable: bool) -> uuid.UUID | None:
    """The payer to store on a lesson of the student (PD1): the CRM's payer, while the lesson is billable.

    ``None`` for a lesson that is not billable - it has no payer - and for a student with several payers: the tick is
    never refused, and the preview blocks a billable lesson without a payer instead of picking one.

    The payer is held (``hold_party``) before the lesson names it, so no delete of it commits before this
    transaction ends. A payer deleted meanwhile took its ``pays_for`` along, so the CRM is asked again; every round
    follows a party delete that committed, so the rounds end.
    """
    if not billable:
        return None

    while True:
        payer_id = (await resolve_payer(session, student_id)).payer_id
        if payer_id is None or await hold_party(session, payer_id):
            return payer_id


# Every unique key of `ext.sevdesk_contact`, each one a link's insert can meet; the look after an insert that did
# nothing covers them all (pinned against the table by a test).
SEVDESK_CONTACT_KEYS = (SevdeskContact.sevdesk_id, SevdeskContact.party_id)


async def link_sevdesk_contact(session: AsyncSession, party_id: uuid.UUID, sevdesk_id: str) -> SevdeskContact:
    """Link the party to its sevDesk contact. Idempotent: the same link again changes nothing.

    A contact linked to another party, or another contact for this party, is ``SevdeskContactAlreadyLinkedError``.
    One statement decides, so two racing requests cannot both link, and neither fails on a unique constraint.

    An insert that did nothing met a committed link (``ON CONFLICT`` waits for one that is not committed yet). When
    the look that follows finds neither this link nor another one in the way, that link's delete committed in
    between - the party lock does not keep an unlink out - and the insert runs again. Every round follows such a
    committed delete, so the rounds end - as long as the look covers every unique key of the table
    (``SEVDESK_CONTACT_KEYS``): a conflict on one it missed would look like nothing in the way, round after round.
    """
    await _require_party(session, party_id)
    wanted = {"sevdesk_id": sevdesk_id, "party_id": party_id}

    while True:
        linked = (
            await session.scalars(
                insert(SevdeskContact).values(**wanted).on_conflict_do_nothing().returning(SevdeskContact),
                execution_options={"populate_existing": True},
            )
        ).one_or_none()
        if linked is not None:
            return linked

        # Something conflicted: exactly this link - nothing to do -, another one in the way, or nothing any more.
        in_the_way = (
            await session.scalars(
                select(SevdeskContact).where(or_(*(key == wanted[key.key] for key in SEVDESK_CONTACT_KEYS))),
                execution_options={"populate_existing": True},
            )
        ).all()
        match in_the_way:
            case [link] if (link.sevdesk_id, link.party_id) == (sevdesk_id, party_id):
                return link
            case []:
                continue
            case _:
                raise SevdeskContactAlreadyLinkedError(f"Party {party_id} or the contact is linked elsewhere")


async def unlink_sevdesk_contact(session: AsyncSession, party_id: uuid.UUID) -> None:
    """Remove the party's sevDesk contact link; a party without one is left as it is."""
    await _require_party(session, party_id)
    await session.execute(delete(SevdeskContact).where(SevdeskContact.party_id == party_id))


async def put_manual_payer(session: AsyncSession, party_id: uuid.UUID, *, note: str | None = None) -> ManualPayer:
    """Mark the party as billed by hand, or replace the note of its mark. The same note again changes nothing.

    A payer with an open credit account is ``PrepaidAccountAlreadyOpenError``: its lessons are settled to the account,
    so a payer is one or the other. The party is locked against a racing open (``lock_payer_mode``) before the
    accounts are read.

    The first statement takes the table lock the insert would take anyway, as ``open_prepaid_account`` does on its
    table: ``billing-backfill --apply`` holds the marks against writes and then locks its payers, so a mark that
    locked the payer first could deadlock with it. Every caller that locks a party before it marks a payer takes that
    lock first as well."""
    await session.execute(text("LOCK TABLE billing.manual_payer IN ROW EXCLUSIVE MODE"))
    if not await lock_payer_mode(session, party_id):
        raise PartyNotFoundError(f"No party with id {party_id}")
    if await prepaid_windows(session, [party_id]):
        raise PrepaidAccountAlreadyOpenError(f"Party {party_id} has an open credit account")

    mark = insert(ManualPayer).values(party_id=party_id, note=note)
    written = (
        await session.scalars(
            mark.on_conflict_do_update(
                index_elements=[ManualPayer.party_id],
                # ON CONFLICT runs no Python-side `onupdate`, so the timestamp is set here.
                set_={"note": note, "updated_at": func.now()},
                where=ManualPayer.note.is_distinct_from(mark.excluded.note),
            ).returning(ManualPayer),
            execution_options={"populate_existing": True},
        )
    ).one_or_none()
    if written is not None:
        return written

    # The note did not differ, so nothing was written: the mark is as the request wants it.
    return (await session.scalars(select(ManualPayer).where(ManualPayer.party_id == party_id))).one()


async def delete_manual_payer(session: AsyncSession, party_id: uuid.UUID) -> None:
    """Unmark the party; a party that is not marked is left as it is. Never refused: the way to a credit account.

    It needs no table lock before the party: it holds the party ``FOR KEY SHARE``, which ``billing-backfill --apply``
    never waits for."""
    await _require_party(session, party_id)
    await session.execute(delete(ManualPayer).where(ManualPayer.party_id == party_id))


async def put_deferral(
    session: AsyncSession,
    party_id: uuid.UUID,
    *,
    until: date,
    now: datetime,
    principal_type: str,
    principal_id: str,
) -> PayerDeferral:
    """Defer the payer's block until the Berlin day ``until`` (decision AB), or move its deferral there. ``until``
    must lie after the Berlin day of ``now``, the request's time (``DeferralNotAfterTodayError``); the party is
    checked first. The same day again changes nothing - the row keeps who set it; a deferral that ended (``until``
    reached) is replaced."""
    await _require_party(session, party_id)
    if until <= berlin_day(now):
        raise DeferralNotAfterTodayError(f"{until} is not after the Berlin day of the request")

    deferral = insert(PayerDeferral).values(
        payer_party_id=party_id, until=until, principal_type=principal_type, principal_id=principal_id
    )
    written = (
        await session.scalars(
            deferral.on_conflict_do_update(
                index_elements=[PayerDeferral.payer_party_id],
                # ON CONFLICT runs no Python-side `onupdate`, so the timestamp is set here.
                set_={
                    "until": until,
                    "principal_type": principal_type,
                    "principal_id": principal_id,
                    "updated_at": func.now(),
                },
                where=PayerDeferral.until.is_distinct_from(deferral.excluded.until),
            ).returning(PayerDeferral),
            execution_options={"populate_existing": True},
        )
    ).one_or_none()
    if written is not None:
        return written

    # The day did not differ, so nothing was written: the deferral is as the request wants it.
    return (await session.scalars(select(PayerDeferral).where(PayerDeferral.payer_party_id == party_id))).one()


async def delete_deferral(session: AsyncSession, party_id: uuid.UUID) -> None:
    """Release the payer's block ("bill now"); a party without a deferral is left as it is."""
    await _require_party(session, party_id)
    await session.execute(delete(PayerDeferral).where(PayerDeferral.payer_party_id == party_id))


async def _require_party(session: AsyncSession, party_id: uuid.UUID) -> None:
    """Hold the party until the request ends (``hold_party``): a party deleted first is ``PartyNotFoundError``,
    never a foreign-key violation."""
    if not await hold_party(session, party_id):
        raise PartyNotFoundError(f"No party with id {party_id}")
