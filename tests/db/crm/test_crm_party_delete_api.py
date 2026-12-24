"""`DELETE /parties/{party_id}` - guarded by external links and billing rows - against the real database."""

import uuid
from datetime import UTC, date, datetime

import pytest
from httpx import AsyncClient
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db.models import (
    CalendarAlias,
    ClockodoCustomer,
    ClockodoProject,
    Company,
    ContactInfo,
    DiscordAccount,
    Invoice,
    InvoiceKind,
    InvoiceState,
    Lesson,
    LessonCharge,
    LessonStatus,
    ManualPayer,
    MicrosoftAccount,
    MicrosoftContact,
    Party,
    PartyRelation,
    PartyRelationType,
    PartyType,
    PayerDeferral,
    Person,
    PreferredMeetingTool,
    PrepaidAccount,
    Rate,
    RateSource,
    SevdeskContact,
    Student,
    StudentSubject,
    Subject,
    TopupPosition,
    Tutor,
    TutorSubject,
)
from app.services.billing import payers

pytestmark = pytest.mark.db

START = datetime(2026, 11, 2, 15, tzinfo=UTC)
# A charge needs its lesson and its invoice; they belong to another party, so only the charge names the one deleted.
OTHER_PARTY_ID, OTHER_LESSON_ID, OTHER_INVOICE_ID = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
# A top-up position needs its top-up, and the top-up its credit account; they belong to the other party too.
OTHER_ACCOUNT_ID, OTHER_TOPUP_ID = uuid.uuid4(), uuid.uuid4()


def _invoice(invoice_id: uuid.UUID, payer_id: uuid.UUID, *, account_id: uuid.UUID | None = None) -> Invoice:
    return Invoice(
        id=invoice_id,
        payer_party_id=payer_id,
        kind=InvoiceKind.LESSONS if account_id is None else InvoiceKind.TOPUP,
        prepaid_account_id=account_id,
        state=InvoiceState.CREATED,
        sevdesk_contact_id="1",
        invoice_date=date(2026, 11, 3),
        delivery_from=date(2026, 11, 2),
        head_text="Synthetic head",
        foot_text="Synthetic foot",
        total_cents=3000,
        principal_type="application",
        principal_id="operator",
    )


# Every kind of row that holds a party (``EXTERNAL_LINKS``): the ext links cascade, billing's are RESTRICT (billing
# spec, PD9) - either way the guard must answer before the database does.
LINKS = {
    "discord_account": lambda party_id: DiscordAccount(discord_id=4711, party_id=party_id),
    "sevdesk_contact": lambda party_id: SevdeskContact(sevdesk_id="sev-1", party_id=party_id),
    "clockodo_customer": lambda party_id: ClockodoCustomer(clockodo_customer_id="cc-1", party_id=party_id),
    "clockodo_project": lambda party_id: ClockodoProject(clockodo_project_id="cp-1", party_id=party_id),
    "microsoft_account": lambda party_id: MicrosoftAccount(user_id="ms-user-1", party_id=party_id),
    "microsoft_contact": lambda party_id: MicrosoftContact(contact_id="ms-contact-1", party_id=party_id),
    "manual_payer": lambda party_id: ManualPayer(party_id=party_id),
    "lesson": lambda party_id: Lesson(
        student_party_id=party_id, subject="Mathe", starts_at=datetime(2026, 11, 2, 15, tzinfo=UTC), minutes=60
    ),
    "rate": lambda party_id: Rate(student_party_id=party_id, cents_per_hour=3200, valid_from=date(2026, 11, 1)),
    "calendar_alias": lambda party_id: CalendarAlias(student_party_id=party_id, name_normalized="student b"),
    "invoice": lambda party_id: _invoice(uuid.uuid4(), party_id),
    "lesson_charge": lambda party_id: LessonCharge(
        lesson_id=OTHER_LESSON_ID,
        invoice_id=OTHER_INVOICE_ID,
        student_party_id=party_id,
        minutes=60,
        rate_cents_per_hour=3000,
        rate_source=RateSource.DEFAULT,
        amount_cents=3000,
        description="Synthetic position",
        part_name="Mathe-Online",
        principal_type="application",
        principal_id="operator",
    ),
    "prepaid_account": lambda party_id: PrepaidAccount(payer_party_id=party_id, opened_on=date(2026, 11, 1)),
    "payer_deferral": lambda party_id: PayerDeferral(
        payer_party_id=party_id, until=date(2026, 12, 24), principal_type="application", principal_id="operator"
    ),
    "topup_position": lambda party_id: TopupPosition(
        invoice_id=OTHER_TOPUP_ID,
        student_party_id=party_id,
        subject="Mathe",
        part_name="Synthetic part",
        minutes=60,
        rate_cents_per_hour=3000,
        amount_cents=3000,
        description="Synthetic prepayment",
    ),
}
# The rows a link needs before it can be written, each flushed in turn: nothing orders unrelated models.
NEEDS = {
    "lesson_charge": lambda: [
        Party(id=OTHER_PARTY_ID, type=PartyType.PERSON),
        Lesson(id=OTHER_LESSON_ID, student_party_id=OTHER_PARTY_ID, subject="Mathe", starts_at=START, minutes=60),
        _invoice(OTHER_INVOICE_ID, OTHER_PARTY_ID),
    ],
    "topup_position": lambda: [
        Party(id=OTHER_PARTY_ID, type=PartyType.PERSON),
        PrepaidAccount(id=OTHER_ACCOUNT_ID, payer_party_id=OTHER_PARTY_ID, opened_on=date(2026, 11, 1)),
        _invoice(OTHER_TOPUP_ID, OTHER_PARTY_ID, account_id=OTHER_ACCOUNT_ID),
    ],
}


async def _person(client: AsyncClient, firstname: str = "Max", **body) -> dict:
    response = await client.post("/persons", json={"firstname": firstname, "lastname": "Mustermann", **body})
    assert response.status_code == 201, response.text
    return response.json()


async def _count(session: AsyncSession, model, *where) -> int:
    return await session.scalar(select(func.count()).select_from(model).where(*where)) or 0


@pytest.mark.parametrize("kind", LINKS)
async def test_delete_is_409_party_in_use_while_a_link_exists_and_names_its_kind(
    client: AsyncClient, session: AsyncSession, kind: str
):
    person = await _person(client)
    party_id = uuid.UUID(person["id"])
    link = LINKS[kind](party_id)
    for row in [*NEEDS.get(kind, list)(), link]:
        session.add(row)
        await session.flush()

    response = await client.delete(f"/parties/{party_id}")

    assert response.status_code == 409
    assert response.json() == {"detail": f"Party is still in use: {kind}", "code": "party_in_use"}
    assert await _count(session, Party, Party.id == party_id) == 1
    assert await _count(session, type(link)) == 1
    assert (await client.get(f"/parties/{party_id}")).json() == person


async def test_delete_names_every_link_kind_in_a_fixed_order_without_their_identifiers(
    client: AsyncClient, session: AsyncSession
):
    party_id = uuid.UUID((await _person(client))["id"])
    for kind in ("rate", "microsoft_contact", "sevdesk_contact", "lesson", "discord_account"):
        session.add(LINKS[kind](party_id))
    await session.flush()

    response = await client.delete(f"/parties/{party_id}")

    assert response.json() == {
        "detail": "Party is still in use: discord_account, sevdesk_contact, microsoft_contact, lesson, rate",
        "code": "party_in_use",
    }
    assert "4711" not in response.text and "sev-1" not in response.text


async def test_delete_is_409_party_in_use_while_the_party_is_a_lessons_payer(
    client: AsyncClient, session: AsyncSession
):
    """A payer stored on a lesson (billing spec, PD1) keeps its party, as the lesson's student does."""
    payer = await _person(client)
    payer_id = uuid.UUID(payer["id"])
    student_id = uuid.UUID((await _person(client, "Erika"))["id"])
    session.add(
        Lesson(
            student_party_id=student_id,
            payer_party_id=payer_id,
            subject="Mathe",
            starts_at=datetime(2026, 11, 2, 15, tzinfo=UTC),
            minutes=60,
            status=LessonStatus.HELD,
            billable=True,
        )
    )
    await session.flush()

    response = await client.delete(f"/parties/{payer_id}")

    assert response.status_code == 409
    assert response.json() == {"detail": "Party is still in use: lesson_payer", "code": "party_in_use"}
    assert await _count(session, Party, Party.id == payer_id) == 1
    assert await _count(session, Lesson, Lesson.payer_party_id == payer_id) == 1
    assert (await client.get(f"/parties/{payer_id}")).json() == payer


async def test_a_deferred_party_can_be_deleted_once_its_deferral_is_released(
    client: AsyncClient, session: AsyncSession
):
    """BIL-30: the deferral is the one row that keeps the payer, and `DELETE .../deferral` releases it."""
    party_id = uuid.UUID((await _person(client))["id"])
    session.add(LINKS["payer_deferral"](party_id))
    await session.flush()

    refused = await client.delete(f"/parties/{party_id}")
    await payers.delete_deferral(session, party_id)

    assert refused.json() == {"detail": "Party is still in use: payer_deferral", "code": "party_in_use"}
    assert (await client.delete(f"/parties/{party_id}")).status_code == 204


async def test_a_deactivated_discord_link_goes_with_its_party(client: AsyncClient, session: AsyncSession):
    party_id = uuid.UUID((await _person(client))["id"])
    session.add(DiscordAccount(discord_id=4711, party_id=party_id, active=False, is_primary=False))
    await session.flush()

    assert (await client.delete(f"/parties/{party_id}")).status_code == 204
    remaining = await session.scalar(
        select(DiscordAccount).where(DiscordAccount.discord_id == 4711).execution_options(populate_existing=True)
    )
    assert remaining is None


async def test_a_link_of_another_party_does_not_guard_this_one(client: AsyncClient, session: AsyncSession):
    linked = uuid.UUID((await _person(client, "Erika"))["id"])
    free = uuid.UUID((await _person(client))["id"])
    session.add(LINKS["sevdesk_contact"](linked))
    await session.flush()

    assert (await client.delete(f"/parties/{free}")).status_code == 204
    assert (await client.delete(f"/parties/{linked}")).status_code == 409


async def test_delete_answers_204_and_takes_roles_contact_infos_and_relations_along(
    client: AsyncClient, session: AsyncSession, backdate, updated_at
):
    subject = Subject(title="Mathematics")
    session.add(subject)
    await session.flush()
    person = await _person(client, contact_infos=[{"type": "email", "value": "max@example.com"}])
    parent = await _person(client, "Erika")
    company = (await client.post("/companies", json={"name": "Musterfirma GmbH"})).json()
    party_id, parent_id, company_id = (uuid.UUID(party["id"]) for party in (person, parent, company))
    session.add_all([
        Student(
            person_id=party_id,
            preferred_meeting_tool=PreferredMeetingTool.DISCORD,
            student_subjects=[StudentSubject(subject_id=subject.id)],
        ),
        Tutor(person_id=party_id, tutor_subjects=[TutorSubject(subject_id=subject.id)]),
        PartyRelation(from_party_id=parent_id, to_party_id=party_id, type=PartyRelationType.PARENT_OF),
        PartyRelation(from_party_id=company_id, to_party_id=party_id, type=PartyRelationType.PAYS_FOR),
        PartyRelation(from_party_id=party_id, to_party_id=parent_id, type=PartyRelationType.TUTOR_OF),
    ])
    await backdate(party_id, parent_id, company_id)
    before = {related: await updated_at(related) for related in (parent_id, company_id)}

    response = await client.delete(f"/parties/{party_id}")

    assert response.status_code == 204
    assert response.content == b""
    assert (await client.get(f"/parties/{party_id}")).status_code == 404
    assert await _count(session, Party, Party.id == party_id) == 0
    assert await _count(session, Person, Person.party_id == party_id) == 0
    assert await _count(session, Student) == 0
    assert await _count(session, Tutor) == 0
    assert await _count(session, StudentSubject) == 0
    assert await _count(session, TutorSubject) == 0
    assert await _count(session, ContactInfo, ContactInfo.party_id == party_id) == 0
    touching = or_(PartyRelation.from_party_id == party_id, PartyRelation.to_party_id == party_id)
    assert await _count(session, PartyRelation, touching) == 0
    assert await _count(session, PartyRelation) == 0
    # What the party pointed at stays, and the parties on the other side of its relations changed.
    assert await _count(session, Subject) == 1
    assert await _count(session, Party) == 2
    assert all([await updated_at(related) > before[related] for related in (parent_id, company_id)])


async def test_delete_of_a_company_removes_its_company_row(client: AsyncClient, session: AsyncSession):
    company = (await client.post("/companies", json={"name": "Musterfirma GmbH"})).json()

    response = await client.delete(f"/parties/{company['id']}")

    assert response.status_code == 204
    assert await _count(session, Company) == 0
    assert await _count(session, Party) == 0


async def test_delete_of_an_unknown_party_is_404_and_so_is_deleting_twice(client: AsyncClient):
    person = await _person(client)
    expected = {"detail": "Party not found", "code": "party_not_found"}

    unknown = await client.delete(f"/parties/{uuid.uuid4()}")
    first = await client.delete(f"/parties/{person['id']}")
    second = await client.delete(f"/parties/{person['id']}")

    assert (unknown.status_code, unknown.json()) == (404, expected)
    assert first.status_code == 204
    assert (second.status_code, second.json()) == (404, expected)


async def test_the_guard_locks_the_party_row_before_it_looks_for_links(client: AsyncClient, statements: list[str]):
    """Every foreign key into core.party cascades: a link created between check and delete would vanish."""
    person = await _person(client)
    statements.clear()

    await client.delete(f"/parties/{person['id']}")

    lock = next(index for index, statement in enumerate(statements) if "FOR UPDATE" in statement)
    guard = next(index for index, statement in enumerate(statements) if "ext.discord_account" in statement)
    delete = next(index for index, statement in enumerate(statements) if statement.startswith("DELETE FROM core.party"))
    assert lock < guard < delete
    assert "FROM core.party" in statements[lock]
    assert not any(
        statement.startswith(("DELETE FROM ext.", "UPDATE ext.", "INSERT INTO ext.")) for statement in statements
    )
