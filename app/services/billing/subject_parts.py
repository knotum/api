"""Which sevDesk part a subject is billed as (billing spec, "Subjects and their parts", PD4; ADR 0014; SF5-7).

The CRM holds the subjects, ``billing.subject_part`` the link of a subject to its part in one sevDesk account, and
sevDesk the part itself. ``linked_parts`` is the one place a lesson's or a top-up position's label gets its part: by
the exact title of a linked subject, for one account. Nothing else matches - no other spelling, no other account's
link - so such a label blocks the preview (``subject_without_part``) instead of being billed as something else.

This module is the one writer of the links. A part is linked only after the confirmed account listed it.
"""

from dataclasses import dataclass

from sqlalchemy import and_, delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db.models import Subject, SubjectPart
from app.services.crm.errors import SubjectNotFoundError
from app.services.crm.subjects import get_subject

from .builder import Part
from .errors import SevdeskPartUnknownError, SevdeskRefusedError, SubjectPartChangedError
from .sevdesk import SevdeskConnect, translated


@dataclass(frozen=True, slots=True)
class SubjectLink:
    """A CRM subject and the part it is linked to in one sevDesk account; ``None`` while it has none."""

    subject_id: int
    title: str
    part_id: int | None


async def linked_parts(session: AsyncSession, account_id: int | None) -> dict[str, int]:
    """Each linked subject's title with its part in the account; none without a configured account."""
    if account_id is None:
        return {}
    links = await session.execute(
        select(Subject.title, SubjectPart.part_id)
        .join(SubjectPart, SubjectPart.subject_id == Subject.id)
        .where(SubjectPart.sevdesk_account_id == account_id)
    )
    return {title: part_id for title, part_id in links}


async def list_subject_links(
    session: AsyncSession, account_id: int | None, *, limit: int, offset: int
) -> tuple[list[SubjectLink], int]:
    """One page of every CRM subject by title, linked in the account or not, plus their number."""
    total = await session.scalar(select(func.count()).select_from(Subject))
    # Without a configured account the join compares with NULL: every subject, none linked.
    in_account = and_(SubjectPart.subject_id == Subject.id, SubjectPart.sevdesk_account_id == account_id)
    rows = await session.execute(
        select(Subject.id, Subject.title, SubjectPart.part_id)
        .outerjoin(SubjectPart, in_account)
        .order_by(func.lower(Subject.title), Subject.id)
        .limit(limit)
        .offset(offset)
    )
    return [SubjectLink(*row) for row in rows], total or 0


async def list_sevdesk_parts(connect: SevdeskConnect) -> list[Part]:
    """The account's parts by name, read from sevDesk now; nothing is stored."""
    async with translated("sevdesk_parts"), connect() as client:
        parts = [Part(part.id, part.name) for part in await client.parts()]
    return sorted(parts, key=lambda part: (part.name.casefold(), part.id))


async def link_subject(
    session: AsyncSession, connect: SevdeskConnect, subject_id: int, *, part_id: int, expected_part_id: int | None
) -> SubjectLink:
    """Link the subject to the part in the account sevDesk confirms, over the link the caller saw.

    A part the account does not list is ``SevdeskPartUnknownError``; the rest is ``store_link``'s."""
    await get_subject(session, subject_id)
    async with translated("subject_part_link"), connect() as client:
        account_id = client.account_id
        listed = {part.id for part in await client.parts()}
    if part_id not in listed:
        raise SevdeskPartUnknownError("The part is not in the sevDesk account")
    return await store_link(session, account_id, subject_id, part_id=part_id, expected_part_id=expected_part_id)


async def store_link(
    session: AsyncSession, account_id: int, subject_id: int, *, part_id: int, expected_part_id: int | None
) -> SubjectLink:
    """Store the link of a part the caller found in the account. The part that is linked already changes nothing,
    whatever was expected; any other link than the expected one is ``SubjectPartChangedError``."""
    title = await _hold_subject(session, subject_id)
    key = (SubjectPart.sevdesk_account_id == account_id, SubjectPart.subject_id == subject_id)
    linked = await session.scalar(select(SubjectPart.part_id).where(*key))
    if linked != part_id:
        if linked != expected_part_id:
            raise SubjectPartChangedError(f"Subject {subject_id} is linked otherwise than expected")
        await session.execute(
            insert(SubjectPart)
            .values(sevdesk_account_id=account_id, subject_id=subject_id, part_id=part_id)
            .on_conflict_do_update(
                index_elements=[SubjectPart.sevdesk_account_id, SubjectPart.subject_id],
                set_={"part_id": part_id, "updated_at": func.now()},
            )
        )
    return SubjectLink(subject_id, title, part_id)


async def unlink_subject(session: AsyncSession, account_id: int | None, subject_id: int) -> None:
    """Remove the subject's link in the account; a subject without one is left as it is."""
    if account_id is None:
        raise SevdeskRefusedError("SEVDESK__EXPECTED_ACCOUNT_ID is not set")
    await _hold_subject(session, subject_id)
    await session.execute(
        delete(SubjectPart).where(SubjectPart.sevdesk_account_id == account_id, SubjectPart.subject_id == subject_id)
    )


async def _hold_subject(session: AsyncSession, subject_id: int) -> str:
    """Lock the subject's row until the transaction ends and return its title: two writes of one subject's link run
    one after the other, and each sees what the other committed. The lock does not keep a role from naming the
    subject (``FOR NO KEY UPDATE``)."""
    title = await session.scalar(select(Subject.title).where(Subject.id == subject_id).with_for_update(key_share=True))
    if title is None:
        raise SubjectNotFoundError(f"No subject with id {subject_id}")
    return title
