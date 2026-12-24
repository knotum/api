"""How a party is named: one rule for the CRM's own reads and for the names billing shows (billing spec, decision AI).

``display_name`` is pure and takes a party whose person or company is loaded - the CRM's ``from_model`` mappers call
it on what ``PARTY_GRAPH`` loads. ``display_names`` is the batch read for other domains: one statement for any number
of parties, so a page of rows costs the same whatever it holds.
"""

import uuid
from collections.abc import Iterable
from typing import assert_never

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app.core.db.models import Party, PartyType


def display_name(party: Party) -> str:
    """First and last name of a person, or the name of a company."""
    match party.type:
        case PartyType.PERSON:
            assert party.person is not None, "a party of type person has a person row"
            return f"{party.person.firstname} {party.person.lastname}"
        case PartyType.COMPANY:
            assert party.company is not None, "a party of type company has a company row"
            return party.company.name
        case _:
            assert_never(party.type)


async def display_names(session: AsyncSession, party_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, str]:
    """Return the display name of every party among ``party_ids`` that exists, in one statement. A read: it writes
    nothing and takes no lock."""
    wanted = set(party_ids)
    if not wanted:
        return {}

    parties = await session.scalars(
        select(Party)
        .where(Party.id.in_(wanted))
        .options(joinedload(Party.person), joinedload(Party.company))
        .execution_options(populate_existing=True)
    )
    return {party.id: display_name(party) for party in parties.unique()}
