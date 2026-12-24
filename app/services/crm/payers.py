"""Who pays for a party, and for whom a payer pays: the CRM's answers from its ``pays_for`` relations (billing spec,
decision I). ``students_paid_by`` is ``resolve_payer`` read from the payer's side, so the two agree.

A read: it writes nothing and takes no lock. Billing stores what it answers on a lesson (PD1); the CRM keeps no
payer of its own.
"""

import uuid
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from sqlalchemy import Exists, Subquery, exists, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute, aliased

from app.core.db.models import Party, PartyRelation, PartyRelationType, Student

from .errors import PartyNotFoundError


@dataclass(frozen=True)
class PayerResolution:
    """The payer of a student as the CRM holds it now."""

    student_id: uuid.UUID
    payer_id: uuid.UUID | None
    """The one party with a ``pays_for`` relation to the student - a person or a company - or the student itself when
    none has. ``None`` when several have: the payer is ambiguous, and nothing picks one."""

    @property
    def ambiguous(self) -> bool:
        return self.payer_id is None


async def resolve_payer(session: AsyncSession, student_id: uuid.UUID) -> PayerResolution:
    """Resolve who pays for the party: none ``pays_for`` - itself, exactly one - that party, several - ambiguous."""
    if await session.scalar(select(Party.id).where(Party.id == student_id)) is None:
        raise PartyNotFoundError(f"No party with id {student_id}")

    # Two rows are enough to tell one payer from several.
    payer_ids = (
        await session.scalars(
            select(PartyRelation.from_party_id)
            .where(PartyRelation.to_party_id == student_id, PartyRelation.type == PartyRelationType.PAYS_FOR)
            .limit(2)
        )
    ).all()
    return _resolution(student_id, payer_ids)


async def resolve_payers(session: AsyncSession, student_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, PayerResolution]:
    """Resolve the payer of each party among ``student_ids`` as ``resolve_payer`` does, in one statement for any
    number of them. The parties are the caller's: rows it holds name them, so none is looked up."""
    wanted = set(student_ids)
    if not wanted:
        return {}
    payers: defaultdict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
    relations = await session.execute(
        select(PartyRelation.to_party_id, PartyRelation.from_party_id).where(
            PartyRelation.to_party_id.in_(wanted), PartyRelation.type == PartyRelationType.PAYS_FOR
        )
    )
    for student_id, payer_id in relations:
        payers[student_id].append(payer_id)
    return {student_id: _resolution(student_id, payers[student_id]) for student_id in wanted}


async def students_paid_by(session: AsyncSession, payer_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, list[uuid.UUID]]:
    """Return, for each party among ``payer_ids``, the students whose payer ``resolve_payer`` answers it is, in one
    statement for any number of payers (``paid_students``). A payer without any maps to an empty list; the order is the
    caller's. The parties are the caller's, so none is looked up."""
    wanted = set(payer_ids)
    if not wanted:
        return {}
    paid = paid_students()
    students: dict[uuid.UUID, list[uuid.UUID]] = {payer_id: [] for payer_id in wanted}
    for payer_id, student_id in await session.execute(select(paid).where(paid.c.payer_id.in_(wanted))):
        students[payer_id].append(student_id)
    return students


def paid_students() -> Subquery:
    """Every pair ``(payer_id, student_id)`` for which ``resolve_payer`` answers the payer: the students a party
    ``pays_for`` that no other party pays for, and a student no party pays for with itself - one rule for
    ``students_paid_by`` and for a query that filters it by a column (billing's ``low_credit``)."""
    other = aliased(PartyRelation)

    def paid_by_another(
        student_id: InstrumentedAttribute[uuid.UUID], payer_id: InstrumentedAttribute[uuid.UUID] | None = None
    ) -> Exists:
        """A ``pays_for`` names the student - one other than ``payer_id``'s, or any."""
        conditions = [other.to_party_id == student_id, other.type == PartyRelationType.PAYS_FOR]
        if payer_id is not None:
            conditions.append(other.from_party_id != payer_id)
        return exists().where(*conditions)

    paid_for = select(
        PartyRelation.from_party_id.label("payer_id"), PartyRelation.to_party_id.label("student_id")
    ).where(
        PartyRelation.type == PartyRelationType.PAYS_FOR,
        exists().where(Student.person_id == PartyRelation.to_party_id),
        ~paid_by_another(PartyRelation.to_party_id, PartyRelation.from_party_id),
    )
    own = select(Student.person_id, Student.person_id).where(~paid_by_another(Student.person_id))
    return union_all(paid_for, own).subquery("paid_students")


def _resolution(student_id: uuid.UUID, payer_ids: Sequence[uuid.UUID]) -> PayerResolution:
    """The one rule: no ``pays_for`` - the party itself, exactly one - that party, several - ambiguous."""
    match payer_ids:
        case []:
            return PayerResolution(student_id=student_id, payer_id=student_id)
        case [payer_id]:
            return PayerResolution(student_id=student_id, payer_id=payer_id)
        case _:
            return PayerResolution(student_id=student_id, payer_id=None)
