"""Subjects linked to sevDesk parts for the billing tests, written directly: no sevDesk is asked for the part."""

from collections.abc import Mapping

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db.models import Subject, SubjectPart
from tests.integrations.sevdesk.fake_sevdesk import ACCOUNT_ID


async def link_parts(session: AsyncSession, parts: Mapping[str, int], *, account_id: int = ACCOUNT_ID) -> list[int]:
    """Link each title's CRM subject - created when there is none - to its part in the account; return their ids."""
    ids = []
    for title, part_id in parts.items():
        subject = await session.scalar(select(Subject).where(Subject.title == title))
        if subject is None:
            subject = Subject(title=title)
            session.add(subject)
            await session.flush()
        session.add(SubjectPart(sevdesk_account_id=account_id, subject_id=subject.id, part_id=part_id))
        ids.append(subject.id)
    await session.flush()
    return ids
