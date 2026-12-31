"""`just seed-demo`: synthetic families, students, payers, rates, lessons and a deferral for local screens (billing
spec, SF2-3, SF5-6).

Its payers are linked to the contacts of the fake sevDesk client and its subjects to that client's parts
(``app/integrations/sevdesk/fake.py``): a local API with ``SEVDESK__MODE=fake`` previews and plans their invoices
without a token and without reaching sevDesk.

It writes only to a local database: the configured URL must use the app's driver (`postgresql+asyncpg`), carry no
query parameters, and name `localhost` or a loopback address (`local_host_class` in `app/core/db/local_host.py`).
Anything else is refused before a connection opens. It writes through the CRM and billing services. Its lessons fall
in the current Berlin month and the one before: run again in the same month it changes no row, in a later month it
adds that month's lessons. It prints the class of the host and counts - never the URL, a password or another
setting.
"""

import argparse
import asyncio
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.principal import PrincipalType
from app.core.config import get_settings
from app.core.db import Database
from app.core.db.local_host import NotLocalError, local_host_class
from app.core.db.models import (
    CancellationChannel,
    CancellationKind,
    ContactInfo,
    ContactInfoType,
    LessonStatus,
    PartyRelationType,
    PreferredMeetingTool,
    Subject,
)
from app.core.errors import DomainError
from app.integrations.sevdesk.fake import FAKE_ACCOUNT_ID, FAKE_CONTACTS, FAKE_PARTS
from app.services.billing import lessons, payers, rates, subject_parts
from app.services.billing.berlin import BILLING_TIME_ZONE, berlin_midnight
from app.services.billing.errors import LessonAlreadyExistsError
from app.services.billing.prepaid import Charging
from app.services.crm import persons, relations, subjects
from app.services.crm.inputs import NewContactInfo, StudentRoleData, normalize_contact_value

# --- The demo data ---------------------------------------------------------------------------------------------
# Family A's parent pays for students B and C, siblings with different rates; student D pays for themselves and has
# the default rate. Every address ends in example.org, so a person is found again on the next run.


@dataclass(frozen=True)
class DemoPerson:
    firstname: str
    lastname: str
    email: str
    student: bool


@dataclass(frozen=True)
class DemoRate:
    student: str
    valid_from: date
    cents_per_hour: int
    note: str | None = None


@dataclass(frozen=True)
class DemoLesson:
    student: str
    previous_month: bool
    """In the month before the current one - ended and confirmed - or in the current one, still planned."""
    day: int
    hour: int
    minutes: int
    subject: str
    status: LessonStatus = LessonStatus.PLANNED
    billable: bool | None = None
    """``None``: the status's default - the tick makes a lesson billable."""
    rate_cents_per_hour: int | None = None
    cancellation: CancellationKind | None = None
    """Recorded as the maintainer records a cancellation (SF2-5): a family's late one, reaching the maintainer at
    20:00 Berlin the evening before, or a no-show."""


PERSONS = {
    "A": DemoPerson("Parent", "A", "family-a@demo.example.org", student=False),
    "B": DemoPerson("Student", "B", "student-b@demo.example.org", student=True),
    "C": DemoPerson("Student", "C", "student-c@demo.example.org", student=True),
    "D": DemoPerson("Student", "D", "student-d@demo.example.org", student=True),
}

RELATIONS = (
    ("A", PartyRelationType.PARENT_OF, "B"),
    ("A", PartyRelationType.PARENT_OF, "C"),
    ("A", PartyRelationType.PAYS_FOR, "B"),
    ("A", PartyRelationType.PAYS_FOR, "C"),
)

SEVDESK_CONTACTS = {"A": str(FAKE_CONTACTS[0].id), "D": str(FAKE_CONTACTS[1].id)}
"""Each payer's sevDesk contact: one of the fake's (``SEVDESK__MODE=fake``), so a preview of the demo data plans an
invoice against the fake client and never names a real contact."""

SUBJECT_PARTS = dict(zip(("Mathe", "Englisch", "Physik"), (part.id for part in FAKE_PARTS), strict=True))
"""Each demo subject's sevDesk part: one of the fake's, linked in the fake's account."""

DEFERRED = "D"
"""The payer whose block is deferred until the first day of the next Berlin month (decision AB): the same day all
month, so a rerun changes nothing, and always after today."""

DEMO_PRINCIPAL_ID = str(uuid.UUID(int=0))
"""Who wrote the demo deferral, in the form of ``auth.auth_audit_log``: an ``application`` and its client id - here
the nil id, since the command acts without a client or a token."""

RATES = (
    DemoRate("B", date(2026, 1, 1), 3200),
    DemoRate("C", date(2026, 1, 1), 2800),
    DemoRate("C", date(2026, 9, 1), 3000, note="Demo: a rate change"),
)

LESSONS = (
    DemoLesson("B", True, 3, 16, 60, "Mathe", LessonStatus.HELD),
    DemoLesson("B", True, 10, 16, 45, "Mathe", LessonStatus.HELD, billable=False),
    DemoLesson(
        "B", True, 17, 16, 60, "Mathe", LessonStatus.CANCELLED, billable=True, cancellation=CancellationKind.FAMILY
    ),
    DemoLesson("C", True, 4, 15, 90, "Englisch", LessonStatus.HELD),
    DemoLesson("C", True, 11, 15, 60, "Englisch", LessonStatus.CANCELLED),
    DemoLesson("C", True, 18, 15, 60, "Englisch", LessonStatus.NOT_HELD),
    DemoLesson("D", True, 5, 18, 60, "Physik", LessonStatus.HELD, rate_cents_per_hour=2000),
    DemoLesson("D", True, 12, 18, 30, "Physik", LessonStatus.HELD),
    DemoLesson("D", True, 19, 18, 60, "Physik", LessonStatus.CANCELLED, cancellation=CancellationKind.NO_SHOW),
    DemoLesson("B", False, 24, 16, 60, "Mathe"),
    DemoLesson("C", False, 25, 15, 60, "Englisch"),
    DemoLesson("D", False, 26, 18, 60, "Physik"),
)


@dataclass(frozen=True)
class SeedReport:
    persons_created: int
    lessons_created: int
    relations: int
    rates: int
    sevdesk_contacts: int
    subject_parts: int
    deferrals: int

    def lines(self) -> list[str]:
        return [
            f"persons: {self.persons_created} created, {len(PERSONS) - self.persons_created} already there",
            f"relations: {self.relations} in place",
            f"rates: {self.rates} in place",
            f"sevdesk contacts: {self.sevdesk_contacts} in place, the fake's",
            f"subjects: {self.subject_parts} linked to the fake's parts",
            f"lessons: {self.lessons_created} created, {len(LESSONS) - self.lessons_created} already there",
            f"deferrals: {self.deferrals} in place",
        ]


async def seed(session: AsyncSession, *, today: date, default_cents_per_hour: int) -> SeedReport:
    """Write the demo data through the services. The lessons fall in the month before ``today``'s and in its own,
    so a rerun in the same month changes nothing. ``default_cents_per_hour`` is what the lesson writes price a charge
    on a credit account with; the demo opens none, so nothing is charged."""
    charging = Charging(default_cents_per_hour, PrincipalType.APPLICATION, DEMO_PRINCIPAL_ID)
    party_ids: dict[str, uuid.UUID] = {}
    persons_created = 0
    for key, person in PERSONS.items():
        party_ids[key], created = await _ensure_person(session, person)
        persons_created += created

    for from_key, relation_type, to_key in RELATIONS:
        await relations.put_relation(session, party_ids[from_key], relation_type, party_ids[to_key])
    for rate in RATES:
        await rates.put_rate(
            session, party_ids[rate.student], rate.valid_from, cents_per_hour=rate.cents_per_hour, note=rate.note
        )

    for key, contact_id in SEVDESK_CONTACTS.items():
        await payers.link_sevdesk_contact(session, party_ids[key], contact_id)

    for title, part_id in SUBJECT_PARTS.items():
        await _ensure_subject_part(session, title, part_id)

    current_month = today.replace(day=1)
    previous_month = (current_month - timedelta(days=1)).replace(day=1)
    lessons_created = 0
    for lesson in LESSONS:
        month = previous_month if lesson.previous_month else current_month
        lessons_created += await _ensure_lesson(
            session, party_ids[lesson.student], lesson, month=month, charging=charging
        )

    next_month = (current_month + timedelta(days=31)).replace(day=1)
    await payers.put_deferral(
        session,
        party_ids[DEFERRED],
        until=next_month,
        now=berlin_midnight(today),
        principal_type=PrincipalType.APPLICATION,
        principal_id=DEMO_PRINCIPAL_ID,
    )

    return SeedReport(
        persons_created,
        lessons_created,
        relations=len(RELATIONS),
        rates=len(RATES),
        sevdesk_contacts=len(SEVDESK_CONTACTS),
        subject_parts=len(SUBJECT_PARTS),
        deferrals=1,
    )


async def _ensure_person(session: AsyncSession, person: DemoPerson) -> tuple[uuid.UUID, bool]:
    """The party carrying the person's address, created with it when there is none."""
    address = normalize_contact_value(ContactInfoType.EMAIL, person.email)
    party_id = await session.scalar(
        select(ContactInfo.party_id)
        .where(ContactInfo.type == ContactInfoType.EMAIL, ContactInfo.value == address)
        .order_by(ContactInfo.party_id)
        .limit(1)
    )
    if party_id is not None:
        return party_id, False

    party = await persons.create_person(
        session,
        firstname=person.firstname,
        lastname=person.lastname,
        contact_infos=[NewContactInfo(ContactInfoType.EMAIL, address)],
        student=StudentRoleData(preferred_meeting_tool=PreferredMeetingTool.DISCORD) if person.student else None,
    )
    return party.id, True


async def _ensure_subject_part(session: AsyncSession, title: str, part_id: int) -> None:
    """The CRM subject with this title, created when there is none, linked to the fake's part."""
    subject_id = await session.scalar(select(Subject.id).where(Subject.title == title))
    if subject_id is None:
        subject_id = (await subjects.create_subject(session, title=title)).id
    linked = (await subject_parts.linked_parts(session, FAKE_ACCOUNT_ID)).get(title)
    await subject_parts.store_link(session, FAKE_ACCOUNT_ID, subject_id, part_id=part_id, expected_part_id=linked)


async def _ensure_lesson(
    session: AsyncSession, student_id: uuid.UUID, lesson: DemoLesson, *, month: date, charging: Charging
) -> bool:
    """Create the lesson and bring it to its status; an existing one at that start is left as it is."""
    starts_at = datetime.combine(month.replace(day=lesson.day), time(lesson.hour), tzinfo=BILLING_TIME_ZONE)
    try:
        created = await lessons.create_lesson(
            session,
            student_id=student_id,
            subject=lesson.subject,
            starts_at=starts_at,
            minutes=lesson.minutes,
            rate_cents_per_hour=lesson.rate_cents_per_hour,
            charging=charging,
        )
    except LessonAlreadyExistsError:
        return False

    if lesson.cancellation is not None:
        late = lesson.cancellation is CancellationKind.FAMILY
        cancelled_at = datetime.combine(starts_at.date() - timedelta(days=1), time(20), tzinfo=starts_at.tzinfo)
        await lessons.record_cancellation(
            session,
            created.id,
            kind=lesson.cancellation,
            status=lesson.status,
            cancelled_at=cancelled_at if late else None,
            channel=CancellationChannel.WHATSAPP if late else None,
            billable=bool(lesson.billable),
            charging=charging,
        )
        return True

    # As the maintainer would have decided them - but a cancelled lesson that is not billable, which stays as the
    # import makes it from `Abgesagt`: "not confirmed yet" (decision AA).
    decided = lesson.status is not LessonStatus.CANCELLED or bool(lesson.billable)
    await lessons.update_lesson(
        session, created.id, status=lesson.status, billable=lesson.billable, decided=decided, charging=charging
    )
    return True


# --- The command ------------------------------------------------------------------------------------------------


async def seed_demo(*, today: date | None = None) -> None:
    """Check the host of the configured URL, then seed through it. Nothing connects before the check passed."""
    url = str(get_settings().db.url)
    try:
        host_class = local_host_class(url)
    except NotLocalError as exc:
        raise SystemExit(f"seed-demo refused: {exc}; it writes only to a local database") from None
    print(f"database host: {host_class}")

    db = Database.from_url(url)
    try:
        async with db.session() as session:
            report = await seed(
                session,
                today=today or datetime.now(BILLING_TIME_ZONE).date(),
                default_cents_per_hour=get_settings().billing.default_rate_cents_per_hour,
            )
    except DomainError as exc:
        raise SystemExit(f"{exc.code}: {exc}") from None
    finally:
        await db.dispose()

    for line in report.lines():
        print(line)


def main() -> None:
    argparse.ArgumentParser(prog="python -m app.cli.seed_demo", description=__doc__).parse_args()
    asyncio.run(seed_demo())


if __name__ == "__main__":
    main()
