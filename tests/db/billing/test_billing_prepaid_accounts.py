"""Credit accounts on Postgres (billing spec, SFP-1a; BIL-42): opening one, its read with balance and students, and
the route `prepaid` of a lesson in its window. Every name is synthetic.

No route writes an entry or closes an account before SFP-1c, so entries and a closed account are written directly.
"""

import uuid
from datetime import UTC, date, datetime
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db.models import (
    Invoice,
    InvoiceState,
    ManualPayer,
    PartyRelationType,
    PreferredMeetingTool,
    PrepaidAccount,
    PrepaidEntry,
    PrepaidEntryKind,
)
from app.services.crm import persons, relations
from app.services.crm.inputs import StudentRoleData
from app.services.crm.payers import resolve_payer, students_paid_by

pytestmark = pytest.mark.db

BY = {"principal_type": "application", "principal_id": "operator"}
FIELDS = {
    "id",
    "payer_id",
    "payer_name",
    "opened_on",
    "closed_on",
    "default_topup_cents",
    "note",
    "balance_cents",
    "students",
}


async def _student(session: AsyncSession, lastname: str) -> uuid.UUID:
    role = StudentRoleData(preferred_meeting_tool=PreferredMeetingTool.DISCORD)
    return (await persons.create_person(session, firstname="Student", lastname=lastname, student=role)).id


async def _parent(session: AsyncSession, lastname: str, *children: uuid.UUID) -> uuid.UUID:
    parent = (await persons.create_person(session, firstname="Parent", lastname=lastname)).id
    for child in children:
        await relations.put_relation(session, parent, PartyRelationType.PAYS_FOR, child)
    return parent


async def _open(client: AsyncClient, payer: uuid.UUID, opened_on: str, **fields: Any) -> dict[str, Any]:
    response = await client.post("/prepaid-accounts", json={"payer_id": str(payer), "opened_on": opened_on, **fields})
    assert response.status_code == 201, response.text
    return response.json()


async def _close(session: AsyncSession, account_id: str, closed_on: date) -> None:
    """A close as SFP-1c will write it: no route closes an account yet."""
    await session.execute(
        update(PrepaidAccount).where(PrepaidAccount.id == uuid.UUID(account_id)).values(closed_on=closed_on)
    )


async def test_one_open_account_per_payer_and_a_new_one_starts_on_or_after_the_last_close(
    client: AsyncClient, session: AsyncSession
):
    """An account opens at balance 0 with the default top-up of 10000 cents; a second open one for the payer is
    `prepaid_account_already_open`. Once it closed, a new one before the close is
    `prepaid_account_starts_before_last_close`, one on the day of the close opens."""
    payer = await _parent(session, "A")

    first = await client.post("/prepaid-accounts", json={"payer_id": str(payer), "opened_on": "2026-11-01"})
    again = await client.post("/prepaid-accounts", json={"payer_id": str(payer), "opened_on": "2026-12-01"})
    await _close(session, first.json()["id"], date(2026, 11, 20))
    before = await client.post("/prepaid-accounts", json={"payer_id": str(payer), "opened_on": "2026-11-19"})
    on_the_day = await client.post(
        "/prepaid-accounts", json={"payer_id": str(payer), "opened_on": "2026-11-20", "default_topup_cents": 5000}
    )

    assert first.status_code == 201, first.text
    assert first.headers["location"] == f"/api/v1/billing/prepaid-accounts/{first.json()['id']}"
    assert (first.json()["default_topup_cents"], first.json()["balance_cents"]) == (10000, 0)
    assert (again.status_code, again.json()["code"]) == (409, "prepaid_account_already_open")
    assert (before.status_code, before.json()["code"]) == (409, "prepaid_account_starts_before_last_close")
    assert on_the_day.status_code == 201, on_the_day.text
    assert (on_the_day.json()["opened_on"], on_the_day.json()["default_topup_cents"]) == ("2026-11-20", 5000)
    accounts = (await session.scalars(select(PrepaidAccount).where(PrepaidAccount.payer_party_id == payer))).all()
    assert sorted((account.opened_on, account.closed_on) for account in accounts) == [
        (date(2026, 11, 1), date(2026, 11, 20)),
        (date(2026, 11, 20), None),
    ]


async def test_a_payer_is_billed_by_hand_or_has_an_open_account_never_both(client: AsyncClient, session: AsyncSession):
    """Decided 2026-12-21: marking a payer with an open account is `prepaid_account_already_open`, opening one for a
    marked payer `payer_billed_by_hand`, and neither writes. Removing the mark, and the close, clear the way."""
    payer = await _parent(session, "A")
    mark, body = f"/parties/{payer}/manual-billing", {"payer_id": str(payer), "opened_on": "2026-11-01"}

    account = await _open(client, payer, "2026-11-01")
    refused_mark = await client.put(mark, json={})
    unmarked = await session.get(ManualPayer, payer) is None
    await _close(session, account["id"], date(2026, 11, 1))
    marked = await client.put(mark, json={})
    refused_open = await client.post("/prepaid-accounts", json=body)
    accounts = (await client.get("/prepaid-accounts", params={"payer_id": str(payer)})).json()["total"]
    cleared = await client.delete(mark)
    opened = await client.post("/prepaid-accounts", json=body)

    assert (refused_mark.status_code, refused_mark.json()["code"], unmarked) == (
        409,
        "prepaid_account_already_open",
        True,
    )
    assert marked.status_code == 200, marked.text
    assert (refused_open.status_code, refused_open.json()["code"], accounts) == (409, "payer_billed_by_hand", 1)
    assert (cleared.status_code, opened.status_code) == (204, 201)


async def test_patch_changes_only_what_is_sent_and_an_unknown_account_is_not_found(
    client: AsyncClient, session: AsyncSession
):
    """BIL-42: an account `PATCH` changes only what is sent - a top-up leaves the note, a cleared note the top-up."""
    account = await _open(client, await _parent(session, "A"), "2026-11-01", note="Synthetic note")
    unknown = uuid.uuid4()

    topup = await client.patch(f"/prepaid-accounts/{account['id']}", json={"default_topup_cents": 2000})
    cleared = await client.patch(f"/prepaid-accounts/{account['id']}", json={"note": None})
    missing = [
        await client.get(f"/prepaid-accounts/{unknown}"),
        await client.patch(f"/prepaid-accounts/{unknown}", json={"note": "Synthetic"}),
    ]

    assert (topup.json()["default_topup_cents"], topup.json()["note"]) == (2000, "Synthetic note")
    assert (cleared.json()["default_topup_cents"], cleared.json()["note"]) == (2000, None)
    assert [(response.status_code, response.json()["code"]) for response in missing] == [
        (404, "prepaid_account_not_found")
    ] * 2


async def test_the_account_read_carries_its_balance_and_exactly_the_students_its_payer_pays_for(
    client: AsyncClient, session: AsyncSession
):
    """BIL-42 (SFP-1a's part). The balance is the account's active entries - a voided one does not count. The
    students are those `resolve_payer` answers the payer for: a child with a second payer, a child of another payer
    and a person without the student role are absent; a student no party pays for is its own account's; a student
    another party pays for is not its own. The list is newest `opened_on` first and filters by payer."""
    a, b, c, d, own, paid_student = [await _student(session, name) for name in ("A", "B", "C", "D", "E", "F")]
    no_student = (await persons.create_person(session, firstname="Person", lastname="G")).id
    family = await _parent(session, "P", a, b, no_student)
    other = await _parent(session, "Q", b, c)
    await relations.put_relation(session, paid_student, PartyRelationType.PAYS_FOR, d)
    await _parent(session, "Z", paid_student)
    accounts = {
        payer: await _open(client, payer, opened_on)
        for payer, opened_on in (
            (family, "2026-11-01"),
            (other, "2026-11-03"),
            (own, "2026-11-02"),
            (paid_student, "2026-11-04"),
        )
    }
    invoice = Invoice(
        payer_party_id=family,
        state=InvoiceState.ISSUED,
        sevdesk_contact_id="1",
        invoice_date=date(2026, 11, 2),
        delivery_from=date(2026, 11, 2),
        head_text="Synthetic head",
        foot_text="Synthetic foot",
        total_cents=10000,
        **BY,
    )
    session.add(invoice)
    await session.flush()
    account_id = uuid.UUID(accounts[family]["id"])
    entries = [
        PrepaidEntry(kind=PrepaidEntryKind.TOPUP, amount_cents=10000, invoice_id=invoice.id),
        PrepaidEntry(kind=PrepaidEntryKind.ADJUSTMENT, amount_cents=-2500, note="Synthetic correction"),
        PrepaidEntry(
            kind=PrepaidEntryKind.ADJUSTMENT,
            amount_cents=700,
            note="Synthetic mistake",
            voided_at=datetime(2026, 11, 5, tzinfo=UTC),
        ),
    ]
    for entry in entries:
        entry.prepaid_account_id, entry.effective_on, entry.principal_type, entry.principal_id = (
            account_id,
            date(2026, 11, 2),
            *BY.values(),
        )
    session.add_all(entries)
    await session.flush()

    read = (await client.get(f"/prepaid-accounts/{account_id}")).json()
    listed = (await client.get("/prepaid-accounts")).json()
    filtered = (await client.get("/prepaid-accounts", params={"payer_id": str(other)})).json()

    assert set(read) == FIELDS
    assert read["balance_cents"] == sum(entry.amount_cents for entry in entries if entry.voided_at is None) == 7500
    assert (read["payer_id"], read["payer_name"], read["opened_on"], read["closed_on"]) == (
        str(family),
        "Parent P",
        "2026-11-01",
        None,
    )
    assert [item["id"] for item in listed["items"]] == [
        accounts[payer]["id"] for payer in (paid_student, other, own, family)
    ]
    students = {item["payer_id"]: [student["id"] for student in item["students"]] for item in listed["items"]}
    assert students == {
        str(family): [str(a)],
        str(other): [str(c)],
        str(own): [str(own)],
        str(paid_student): [str(d)],
    }
    assert [item["id"] for item in filtered["items"]] == [accounts[other]["id"]]
    # students_paid_by is resolve_payer read from the payer's side.
    paid_by = await students_paid_by(session, accounts)
    for student in (a, b, c, d, own, paid_student):
        resolved = (await resolve_payer(session, student)).payer_id
        assert {payer for payer, paid in paid_by.items() if student in paid} == ({resolved} & accounts.keys())


async def test_a_page_of_accounts_costs_as_many_statements_as_one_account(
    client: AsyncClient, session: AsyncSession, statements: list[str]
):
    """BIL-42 at a fixed number of statements: balances, students and names are read once per page."""

    async def measured() -> tuple[int, int]:
        statements.clear()
        response = await client.get("/prepaid-accounts")
        return len(response.json()["items"]), len(statements)

    await _open(client, await _parent(session, "A", await _student(session, "A")), "2026-11-01")
    one = await measured()
    for letter in "BCDE":
        await _open(client, await _parent(session, letter, await _student(session, letter)), "2026-11-01")
    five = await measured()

    assert (one[0], five[0]) == (1, 5)
    assert five[1] == one[1]


# 2026-11-10 begins at 23:00 UTC on the 9th in Berlin (CET).
MIDNIGHT = "2026-11-09T23:00:00Z"
LATE_EVENING = "2026-11-09T22:45:00Z"


@pytest.mark.parametrize(
    ("starts_at", "closed", "route"),
    [
        pytest.param(MIDNIGHT, False, "prepaid", id="opened that berlin day"),
        pytest.param(LATE_EVENING, False, "invoice", id="the berlin day before"),
        # After a close, lessons inside the closed window go to the invoice (SFP-1c's close).
        pytest.param(MIDNIGHT, True, "invoice", id="closed window"),
    ],
)
async def test_a_lesson_routes_to_prepaid_from_the_berlin_day_its_payers_open_account_opens(
    client: AsyncClient,
    session: AsyncSession,
    new_student,
    starts_at: str,
    closed: bool,
    route: str,
):
    """The lesson read, the open lessons, the quote and the invoice preview answer the same route, from one rule
    (`route_lesson`) on the lesson's Berlin day: the preview blocks the lesson as `prepaid_payer` exactly when the
    route is `prepaid`, so no draft plans a lesson the reads settle to the account (money rule 9). A lesson's active
    charge is the only source of its `prepaid_account_id`, so it stays `null` before SFP-1b."""
    student = await new_student()
    account = await _open(client, student, "2026-11-10")
    if closed:
        await _close(session, account["id"], date(2026, 11, 20))
    body = {"student_id": str(student), "subject": "Mathe", "starts_at": starts_at, "minutes": 60}
    lesson = await client.post("/lessons", json={**body, "status": "held"})

    listed = (await client.get("/billable-lessons", params={"payer_id": str(student)})).json()["items"]
    quote = await client.post("/lessons/quote", json=body)
    preview = await client.post("/invoices/preview", json={"lesson_ids": [lesson.json()["id"]]})

    assert lesson.status_code == 201, lesson.text
    assert (lesson.json()["route"], lesson.json()["prepaid_account_id"]) == (route, None)
    assert [item["route"] for item in listed] == [route]
    assert quote.json()["route"] == route
    assert preview.status_code == 200, preview.text
    blocked = {blocker["code"] for blocker in preview.json()["blockers"]}
    assert ("prepaid_payer" in blocked) == (route == "prepaid")
