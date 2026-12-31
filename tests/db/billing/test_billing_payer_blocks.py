"""Payer blocks and deferrals on Postgres (billing spec, SF5-6; BIL-30): the open lessons as one block per payer and
route, their state, the numbers above them, the next lesson, and a deferral's day. Every name is synthetic.

Where a Berlin day decides, the service runs at a fixed ``now``; the routes run at the request's time. A charge is
written directly (``charge_support``): the create is SF6-1's.
"""

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.billing.params import get_sevdesk_account_id
from app.core.db.models import PartyRelationType, PayerDeferral, PreferredMeetingTool, PrepaidAccount
from app.main import app
from app.services.billing import blocks, payers
from app.services.billing.blocks import BlockState
from app.services.billing.errors import DeferralNotAfterTodayError
from app.services.crm import persons, relations
from app.services.crm.inputs import StudentRoleData
from tests.db.billing.charge_support import charge
from tests.db.billing.subject_support import link_parts
from tests.integrations.sevdesk.fake_sevdesk import ACCOUNT_ID

pytestmark = pytest.mark.db

PART_IDS = {"Mathe": 58956695}
NOW = datetime(2026, 12, 16, 9, tzinfo=UTC)
"""10:00 in Berlin on 2026-12-16; every lesson of the fixed-time tests ended in November."""
BY = {"principal_type": "application", "principal_id": "operator"}


@pytest.fixture(autouse=True)
async def _parts(client: AsyncClient, session: AsyncSession) -> None:
    """The subjects linked in the account the routes of ``client`` read, whose teardown clears the overrides."""
    await link_parts(session, PART_IDS)
    app.dependency_overrides[get_sevdesk_account_id] = lambda: ACCOUNT_ID


async def _student(session: AsyncSession, letter: str) -> uuid.UUID:
    role = StudentRoleData(preferred_meeting_tool=PreferredMeetingTool.DISCORD)
    return (await persons.create_person(session, firstname="Student", lastname=letter, student=role)).id


async def _parent(session: AsyncSession, letter: str, *children: uuid.UUID) -> uuid.UUID:
    parent = (await persons.create_person(session, firstname="Parent", lastname=letter)).id
    for child in children:
        await relations.put_relation(session, parent, PartyRelationType.PAYS_FOR, child)
    return parent


async def _lesson(client: AsyncClient, student: uuid.UUID, starts_at: datetime, **fields: Any) -> str:
    body = {"student_id": str(student), "subject": "Mathe", "starts_at": starts_at.isoformat(), "minutes": 60}
    response = await client.post("/lessons", json={**body, **fields})
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _held(client: AsyncClient, student: uuid.UUID, starts_at: datetime, **fields: Any) -> str:
    return await _lesson(client, student, starts_at, status="held", **fields)


async def _link(client: AsyncClient, party: uuid.UUID, contact: str = "1234567") -> None:
    response = await client.put(f"/parties/{party}/sevdesk-contact", json={"sevdesk_contact_id": contact})
    assert response.status_code == 200, response.text


async def _blocks_at(session: AsyncSession, now: datetime) -> list[blocks.PayerBlock]:
    return await blocks.payer_blocks(session, now=now, default_cents_per_hour=3000, sevdesk_account_id=ACCOUNT_ID)


def _berlin_today() -> date:
    return datetime.now(ZoneInfo("Europe/Berlin")).date()


def _nov(day: int) -> datetime:
    return datetime(2026, 11, day, 15, tzinfo=UTC)


async def test_every_open_lesson_is_in_one_block_and_the_states_and_the_summary_agree_with_the_lessons(
    client: AsyncClient, session: AsyncSession
):
    """One block per payer and route, ordered by its oldest lesson; a lesson without a stored payer forms one under
    its student. The amounts are the open lessons' as `GET /billable-lessons` prices them: 60 minutes at the default
    3000 cents, 45 at an own 2000, 30 at 3000. A blocker or the route `manual` blocks; a deferral defers. The
    summary counts blocks - its ready numbers only the ready one - and the lessons not confirmed yet."""
    b, c, d, e, f, g = [await _student(session, letter) for letter in "BCDEFG"]
    family = await _parent(session, "A", b, c)
    e1 = await _parent(session, "E1", e)
    await _parent(session, "E2", e)
    # Only `pays_for` names a payer: E1 as B's parent leaves the family the one payer.
    await relations.put_relation(session, e1, PartyRelationType.PARENT_OF, b)
    for index, party in enumerate((family, f, g)):
        await _link(client, party, contact=str(1000 + index))
    assert (await client.put(f"/parties/{f}/manual-billing", json={})).status_code == 200
    until = _berlin_today() + timedelta(days=30)
    assert (await client.put(f"/parties/{g}/deferral", json={"until": until.isoformat()})).status_code == 200

    b_held = await _held(client, b, _nov(2))
    c_held = await _held(client, c, _nov(3), minutes=45, rate_cents_per_hour=2000)
    d_held = await _held(client, d, _nov(4), minutes=30)
    e_held = await _held(client, e, _nov(5))
    f_held = await _held(client, f, _nov(6))
    g_held = await _held(client, g, _nov(7))
    await charge(session, uuid.UUID(await _held(client, b, _nov(9))))
    await _lesson(client, b, _nov(10))  # planned and ended: not open, not confirmed yet
    await _lesson(client, b, _nov(20) + timedelta(days=365))  # planned, not ended: nothing to confirm yet

    response = await client.get("/billable-payers")
    ready = await client.get("/billable-payers", params={"state": "ready"})
    summary = await client.get("/billable-payers/summary")
    open_lessons = (await client.get("/billable-lessons")).json()["items"]

    assert response.status_code == 200, response.text
    found = [
        (
            item["payer_id"],
            item["route"],
            [student["name"] for student in item["students"]],
            item["lesson_ids"],
            item["lesson_count"],
            item["total_cents"],
            item["state"],
            [(blocker["code"], blocker["lesson_ids"]) for blocker in item["blockers"]],
            item["deferred_until"],
            item["prepaid_account_id"],
        )
        for item in response.json()["items"]
    ]
    assert found == [
        (str(family), "invoice", ["Student B", "Student C"], [b_held, c_held], 2, 4500, "ready", [], None, None),
        (
            str(d),
            "invoice",
            ["Student D"],
            [d_held],
            1,
            1500,
            "blocked",
            [("no_sevdesk_contact", [d_held])],
            None,
            None,
        ),
        (
            None,
            "invoice",
            ["Student E"],
            [e_held],
            1,
            3000,
            "blocked",
            [("payer_ambiguous", [e_held]), ("payer_missing", [e_held])],
            None,
            None,
        ),
        (str(f), "manual", ["Student F"], [f_held], 1, 3000, "blocked", [("manual_payer", [f_held])], None, None),
        (str(g), "invoice", ["Student G"], [g_held], 1, 3000, "deferred", [], until.isoformat(), None),
    ]
    in_blocks = [lesson_id for item in response.json()["items"] for lesson_id in item["lesson_ids"]]
    assert sorted(in_blocks) == sorted(item["id"] for item in open_lessons)
    assert sum(item["total_cents"] for item in response.json()["items"]) == sum(
        item["amount_cents"] for item in open_lessons
    )
    assert [item["payer_id"] for item in ready.json()["items"]] == [str(family)]
    assert ready.json()["total"] == 1
    assert summary.json() == {
        "ready_count": 1,
        "ready_total_cents": 4500,
        "deferred_count": 1,
        "deferred_total_cents": 3000,
        "blocked_count": 3,
        "unconfirmed_count": 1,
    }


async def test_a_page_of_blocks_costs_as_many_statements_as_one_block(
    client: AsyncClient, session: AsyncSession, statements: list[str]
):
    """BIL-30 at a fixed number of statements: names, rates, payers, links, deferrals and next lessons are read once
    per request, not once per block."""

    async def measured() -> tuple[int, int]:
        statements.clear()
        response = await client.get("/billable-payers")
        return len(response.json()["items"]), len(statements)

    first = await _student(session, "B")
    await _link(client, first)
    await _held(client, first, _nov(2))
    one = await measured()
    for index, letter in enumerate("CDEF"):
        student = await _student(session, letter)
        await _link(client, student, contact=str(1000 + index))
        await _held(client, student, _nov(3 + index))
        await _lesson(client, student, _nov(20) + timedelta(days=365 + index))
    five = await measured()

    assert (one[0], five[0]) == (1, 5)
    assert five[1] == one[1]


@pytest.mark.parametrize(
    ("planned", "cancelled", "next_lesson_on", "until_next_lesson"),
    [
        # 16:00 in Berlin, today: the block is ready again tomorrow, when that lesson has joined it.
        pytest.param(
            {"C": datetime(2026, 12, 16, 15, tzinfo=UTC)}, {}, date(2026, 12, 16), date(2026, 12, 17), id="today"
        ),
        # The sibling's lesson comes first; the other's comes later, and a cancelled one counts for nothing.
        pytest.param(
            {"B": datetime(2026, 12, 23, 15, tzinfo=UTC), "C": datetime(2026, 12, 20, 15, tzinfo=UTC)},
            {"B": datetime(2026, 12, 18, 15, tzinfo=UTC)},
            date(2026, 12, 20),
            date(2026, 12, 20),
            id="a sibling's first",
        ),
        # 00:30 on the 21st in Berlin, still the 20th in UTC.
        pytest.param(
            {"B": datetime(2026, 12, 20, 23, 30, tzinfo=UTC)},
            {},
            date(2026, 12, 21),
            date(2026, 12, 21),
            id="berlin day",
        ),
        # Started at 9:30 in Berlin: no next lesson.
        pytest.param({"B": datetime(2026, 12, 16, 8, 30, tzinfo=UTC)}, {}, None, None, id="started"),
    ],
)
async def test_the_next_lesson_is_the_students_next_planned_one_and_a_put_with_until_next_lesson_is_accepted_that_day(
    client: AsyncClient,
    session: AsyncSession,
    planned: dict[str, datetime],
    cancelled: dict[str, datetime],
    next_lesson_on: date | None,
    until_next_lesson: date | None,
):
    students = {letter: await _student(session, letter) for letter in "BC"}
    family = await _parent(session, "A", *students.values())
    await _held(client, students["B"], _nov(2))
    await _held(client, students["C"], _nov(3))
    for letter, starts_at in planned.items():
        await _lesson(client, students[letter], starts_at)
    for letter, starts_at in cancelled.items():
        lesson = await _lesson(client, students[letter], starts_at)
        assert (await client.patch(f"/lessons/{lesson}", json={"status": "cancelled"})).status_code == 200

    (block,) = await _blocks_at(session, NOW)

    assert (block.next_lesson_on, block.until_next_lesson) == (next_lesson_on, until_next_lesson)
    if until_next_lesson is not None:
        # 23:59 in Berlin, the day it was read.
        last_minute = datetime(2026, 12, 16, 22, 59, tzinfo=UTC)
        deferral = await payers.put_deferral(session, family, until=until_next_lesson, now=last_minute, **BY)
        assert deferral.until == until_next_lesson


async def test_a_block_without_a_payer_has_a_next_lesson_but_no_until_and_is_never_deferred(
    client: AsyncClient, session: AsyncSession
):
    """Its student has two payers, so the ticked lesson stored none: a deferral of the student's own party holds no
    block, and the block stays blocked until `resolve-payer` stores its payer."""
    student = await _student(session, "E")
    await _parent(session, "E1", student)
    await _parent(session, "E2", student)
    await _held(client, student, _nov(2))
    await _lesson(client, student, datetime(2026, 12, 20, 15, tzinfo=UTC))
    await payers.put_deferral(session, student, until=date(2026, 12, 24), now=NOW, **BY)

    (block,) = await _blocks_at(session, NOW)

    assert (block.payer_id, block.next_lesson_on, block.until_next_lesson) == (None, date(2026, 12, 20), None)
    assert (block.state, block.deferred_until) == (BlockState.BLOCKED, None)


EVE = datetime(2026, 12, 23, 22, 59, tzinfo=UTC)
"""23:59 in Berlin on the day before the deferral's ``until``, 2026-12-24."""


@pytest.mark.parametrize(
    ("route", "now", "state", "deferred_until", "blockers"),
    [
        pytest.param("invoice", EVE, BlockState.DEFERRED, date(2026, 12, 24), [], id="eve"),
        # Midnight in Berlin on `until`, still the 23rd in UTC.
        pytest.param("invoice", datetime(2026, 12, 23, 23, 0, tzinfo=UTC), BlockState.READY, None, [], id="until"),
        # A deferral holds a blocked `invoice` block and keeps its blockers listed.
        pytest.param("no contact", EVE, BlockState.DEFERRED, date(2026, 12, 24), ["no_sevdesk_contact"], id="blocker"),
        # The routes `manual` and `prepaid` never become an invoice: blocked while deferred, the deferral's day still
        # shown; a `prepaid` block names the account it is settled to.
        pytest.param("manual", EVE, BlockState.BLOCKED, date(2026, 12, 24), ["manual_payer"], id="manual"),
        pytest.param("prepaid", EVE, BlockState.BLOCKED, date(2026, 12, 24), ["prepaid_payer"], id="prepaid"),
    ],
)
async def test_a_deferral_holds_an_invoice_block_until_the_day_before_until_and_lets_it_go_on_that_day(
    client: AsyncClient,
    session: AsyncSession,
    route: str,
    now: datetime,
    state: BlockState,
    deferred_until: date | None,
    blockers: list[str],
):
    """A deferral groups: a lesson ticked after it joins the deferred block. The summary's deferred numbers are the
    deferred blocks', and "Create all" (its ready numbers) takes none of them, with a blocker or without."""
    student = await _student(session, "G")
    if route != "no contact":
        await _link(client, student)
    if route == "manual":
        assert (await client.put(f"/parties/{student}/manual-billing", json={})).status_code == 200
    first = await _held(client, student, _nov(2))
    await payers.put_deferral(session, student, until=date(2026, 12, 24), now=NOW, **BY)
    joined = await _held(client, student, _nov(9))
    account_id = None
    if route == "prepaid":
        # An account the ticks missed, written directly: one opened through the route charges them (SFP-1b).
        account = PrepaidAccount(payer_party_id=student, opened_on=date(2026, 11, 1))
        session.add(account)
        await session.flush()
        account_id = account.id

    (block,) = await _blocks_at(session, now)
    summary = await blocks.block_summary(session, now=now, default_cents_per_hour=3000, sevdesk_account_id=ACCOUNT_ID)

    assert (block.state, block.deferred_until, block.prepaid_account_id) == (state, deferred_until, account_id)
    assert [finding.code for finding in block.blockers] == blockers
    assert block.lesson_ids == (uuid.UUID(first), uuid.UUID(joined))
    deferred = state is BlockState.DEFERRED
    assert (summary.deferred_count, summary.deferred_total_cents) == (int(deferred), 6000 * deferred)
    ready = state is BlockState.READY
    assert (summary.ready_count, summary.ready_total_cents) == (int(ready), 6000 * ready)


@pytest.mark.parametrize(
    ("now", "until"),
    [
        # 00:30 on the 17th in Berlin, still the 16th in UTC: the 17th is today.
        pytest.param(datetime(2026, 12, 16, 23, 30, tzinfo=UTC), date(2026, 12, 17), id="berlin today"),
        pytest.param(NOW, date(2026, 12, 15), id="yesterday"),
    ],
)
async def test_a_deferral_ends_after_the_berlin_day_of_the_request(
    session: AsyncSession, student: uuid.UUID, now: datetime, until: date
):
    """The day after is accepted: the `today` row of the next-lesson test."""
    with pytest.raises(DeferralNotAfterTodayError):
        await payers.put_deferral(session, student, until=until, now=now, **BY)


async def test_put_sets_and_moves_a_deferral_refuses_today_and_delete_twice_answers_204(
    client: AsyncClient, session: AsyncSession, student: uuid.UUID
):
    """The same day again writes nothing: the row keeps who set it. An unknown party is a 404 before its day is
    looked at. Any later day is taken, ten years on too."""
    today, later = _berlin_today(), _berlin_today() + timedelta(days=14)
    path = f"/parties/{student}/deferral"
    author = select(PayerDeferral.principal_id).where(PayerDeferral.payer_party_id == student)

    unknown = await client.put(f"/parties/{uuid.uuid4()}/deferral", json={"until": today.isoformat()})
    refused = await client.put(path, json={"until": today.isoformat()})
    first = await client.put(path, json={"until": later.isoformat()})
    set_by = await session.scalar(author)
    again = await client.put(path, json={"until": later.isoformat()})
    await payers.put_deferral(session, student, until=later, now=datetime.now(UTC), **BY)
    kept_by = await session.scalar(author)
    moved = await client.put(path, json={"until": (later + timedelta(days=3650)).isoformat()})
    deleted = [(await client.delete(path)).status_code for _ in range(2)]

    assert (unknown.status_code, unknown.json()["code"]) == (404, "party_not_found")
    assert (refused.status_code, refused.json()["code"]) == (422, "deferral_not_after_today")
    assert (first.status_code, first.json()["party_id"], first.json()["until"]) == (200, str(student), str(later))
    assert again.json() == first.json()
    assert set_by != BY["principal_id"]
    assert kept_by == set_by
    assert moved.json()["until"] == str(later + timedelta(days=3650))
    assert deleted == [204, 204]
