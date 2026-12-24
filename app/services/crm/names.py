"""How a party is named and found by its name: one rule for the CRM's own reads and for the names billing shows and
searches (billing spec, decision AI; SF6-4).

``display_name`` is pure and takes a party whose person or company is loaded - the CRM's ``from_model`` mappers call
it on what ``PARTY_GRAPH`` loads. ``display_names`` is the batch read for other domains: one statement for any number
of parties, so a page of rows costs the same whatever it holds. ``words_match`` is the word rule of ``q`` that
``list_parties`` filters by, and ``party_ids_matching`` the same rule as one read for other domains.
"""

import uuid
from collections.abc import Iterable
from typing import assert_never

from sqlalchemy import ColumnElement, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app.core.db.models import Company, ContactInfo, Party, PartyType, Person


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


def words_match(q: str | None) -> list[ColumnElement[bool]]:
    """One condition per word of ``q``, split on whitespace: the word appears, ignoring case, in the first name, the
    last name, the company name or a contact value. The query joins ``Person`` and ``Company`` to ``Party`` outer;
    autoescape keeps ``%`` and ``_`` literal. No word, no condition."""
    return [
        or_(
            Person.firstname.icontains(word, autoescape=True),
            Person.lastname.icontains(word, autoescape=True),
            Company.name.icontains(word, autoescape=True),
            exists().where(ContactInfo.party_id == Party.id, ContactInfo.value.icontains(word, autoescape=True)),
        )
        for word in (q or "").split()
    ]


async def party_ids_matching(session: AsyncSession, q: str) -> frozenset[uuid.UUID]:
    """Return the ids of the parties every word of ``q`` matches - exactly those ``list_parties`` finds for it - in one
    statement. A read: it writes nothing and takes no lock."""
    found = await session.scalars(
        select(Party.id)
        .outerjoin(Person, Person.party_id == Party.id)
        .outerjoin(Company, Company.party_id == Party.id)
        .where(*words_match(q))
    )
    return frozenset(found)
