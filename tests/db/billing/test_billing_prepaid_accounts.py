"""Credit accounts on Postgres (billing spec, SFP-1a, SFP-1b, SFP-2b; BIL-42): opening one, its read with balance,
students, `topup_pending` and `low_credit`, the route `prepaid` of a lesson in its window, and the lessons charged to
it. Every name is synthetic.

Entries and a closed account are written directly here: the close takes the Berlin day of the request, and these tests
close on a day of their own. SFP-1c's routes are tested in `test_billing_prepaid_statement.py`.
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
    InvoiceKind,
    InvoiceState,
    Lesson,
    LessonCharge,
    ManualPayer,
    PartyRelationType,
    PreferredMeetingTool,
    PrepaidAccount,
    PrepaidEntry,
    PrepaidEntryKind,
    Rate,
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
    "topup_pending",
    "low_credit",
    "hours_left",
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
    """A close on a given day, written directly: `close_prepaid_account` takes the day of the request."""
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


async def test_each_account_has_its_own_balance_beside_another_that_cancels_it_out(
    client: AsyncClient, session: AsyncSession
):
    """BIL-42 with two accounts at +6000 and -6000 cents: the single read, the list, `hours_left` and `low_credit` count
    each account's own rows, and neither account closes although the two add up to 0."""
    read: dict[str, dict[str, Any]] = {}
    for lastname, amount in (("A", 6000), ("B", -6000)):
        payer = await _parent(session, lastname, await _student(session, lastname))
        account = (await _open(client, payer, "2026-11-01"))["id"]
        entry = await client.post(
            f"/prepaid-accounts/{account}/entries", json={"amount_cents": amount, "note": "synthetic"}
        )
        assert entry.status_code == 201, entry.text
        read[account] = {"balance_cents": amount, "low_credit": amount < 0, "hours_left": "2" if amount > 0 else None}

    listed = {item["id"]: item for item in (await client.get("/prepaid-accounts")).json()["items"]}
    for account, expected in read.items():
        single = (await client.get(f"/prepaid-accounts/{account}")).json()
        assert {name: single[name] for name in expected} == expected
        assert {name: listed[account][name] for name in expected} == expected
        closed = await client.post(f"/prepaid-accounts/{account}/close")
        assert (closed.status_code, closed.json()["code"]) == (409, "prepaid_account_not_settled")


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
    (`route_lesson`) on the lesson's Berlin day (money rule 9), and the tick charges the lesson to the account exactly
    when the route is `prepaid`: it is then no open lesson, and the preview blocks it as `prepaid_payer` and
    `lesson_not_open`, so no draft plans a lesson charged to the account."""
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
    charged = route == "prepaid"
    assert (lesson.json()["route"], lesson.json()["prepaid_account_id"]) == (route, account["id"] if charged else None)
    assert [item["route"] for item in listed] == ([] if charged else [route])
    assert quote.json()["route"] == route
    assert preview.status_code == 200, preview.text
    blocked = {blocker["code"] for blocker in preview.json()["blockers"]}
    assert ("prepaid_payer" in blocked) == ("lesson_not_open" in blocked) == charged


async def _charges(session: AsyncSession, lesson_id: str) -> list[LessonCharge]:
    found = await session.scalars(
        select(LessonCharge)
        .where(LessonCharge.lesson_id == uuid.UUID(lesson_id))
        .order_by(LessonCharge.created_at, LessonCharge.voided_at.nulls_last())
        .execution_options(populate_existing=True)
    )
    return list(found)


TICK = {"status": "held"}


@pytest.mark.parametrize(
    ("patches", "active", "rows"),
    [
        pytest.param([TICK], ("A", 60, 4000), 1, id="ticked again"),
        pytest.param([{"minutes": 90}], ("A", 90, 4000), 2, id="minutes only"),
        pytest.param([{"starts_at": "2026-11-11T15:00:00Z"}], ("A", 60, 4800), 2, id="another day"),
        pytest.param([{"student_id": "B"}], ("B", 60, 3000), 2, id="another student"),
        pytest.param([{"rate_cents_per_hour": 2000}], ("A", 60, 2000), 2, id="own rate"),
        pytest.param([{"status": "planned"}, TICK], ("A", 60, 4800), 2, id="tick removed and ticked again"),
        pytest.param([{"status": "planned"}], None, 1, id="tick removed"),
        pytest.param([{"status": "not_held"}], None, 1, id="not held"),
        pytest.param([{"billable": False}], None, 1, id="goodwill"),
        pytest.param([{"starts_at": "2026-10-31T15:00:00Z"}], None, 1, id="moved before the window"),
    ],
)
async def test_a_tick_charges_the_account_at_the_frozen_rate_and_a_correction_voids_and_books_anew(
    client: AsyncClient, session: AsyncSession, patches: list[dict[str, Any]], active: tuple | None, rows: int
):
    """BIL-42, money rules 2, 5 and 6 ("Corrections"): the tick charges the lesson to its payer's account at the
    child's rate, never refused for lack of credit, and a later rate change touches the charge not. A correction voids
    and books anew - the minutes alone at the frozen rate, a new day, student or own rate, or a new tick after the old
    one was removed, at the rate valid now -, a lesson no longer due a charge has it voided, and a tick again changes
    nothing. The balance is the active entries minus the active charges."""
    a, b = await _student(session, "A"), await _student(session, "B")
    account = await _open(client, await _parent(session, "P", a, b), "2026-11-01")
    assert (await client.put(f"/students/{a}/rates/2026-11-01", json={"cents_per_hour": 4000})).is_success
    body = {"student_id": str(a), "subject": "Mathe", "starts_at": "2026-11-10T15:00:00Z", "minutes": 60}
    lesson = (await client.post("/lessons", json={**body, "status": "held"})).json()
    assert (await client.put(f"/students/{a}/rates/2026-11-01", json={"cents_per_hour": 4800})).is_success
    unchanged = (await client.get(f"/lessons/{lesson['id']}")).json()

    for patch in patches:
        patch = {**patch, "student_id": str(b)} if "student_id" in patch else patch
        assert (await client.patch(f"/lessons/{lesson['id']}", json=patch)).status_code == 200
    charges = await _charges(session, lesson["id"])
    balance = (await client.get(f"/prepaid-accounts/{account['id']}")).json()["balance_cents"]

    assert (lesson["prepaid_account_id"], lesson["invoice_id"], lesson["amount_cents"]) == (account["id"], None, 4000)
    assert unchanged["amount_cents"] == 4000
    assert len(charges) == rows
    kept = [charge for charge in charges if charge.voided_at is None]
    students = {"A": a, "B": b}
    expected = [] if active is None else [(students[active[0]], *active[1:], uuid.UUID(account["id"]))]
    assert [
        (charge.student_party_id, charge.minutes, charge.rate_cents_per_hour, charge.prepaid_account_id)
        for charge in kept
    ] == expected
    assert balance == -sum(charge.amount_cents for charge in kept)


@pytest.mark.parametrize(
    ("own", "status", "patch", "price"),
    [
        pytest.param(None, "held", {}, (4000, "student", 4000), id="nothing"),
        pytest.param(None, "held", {"minutes": 90}, (4000, "student", 6000), id="minutes only"),
        pytest.param(None, "held", {"starts_at": "2026-11-10T16:00:00Z"}, (4000, "student", 4000), id="another hour"),
        pytest.param(None, "held", {"starts_at": "2026-11-11T15:00:00Z"}, (4800, "student", 4800), id="another day"),
        pytest.param(None, "held", {"student_id": "B"}, (3000, "default", 3000), id="another student"),
        pytest.param(None, "held", {"rate_cents_per_hour": 2000}, (2000, "lesson", 2000), id="own rate"),
        pytest.param(None, "held", {"rate_cents_per_hour": None}, (4000, "student", 4000), id="null without own rate"),
        pytest.param(2000, "held", {"minutes": 90}, (2000, "lesson", 3000), id="own rate not sent"),
        pytest.param(2000, "held", {"rate_cents_per_hour": None}, (4800, "student", 4800), id="own rate cleared"),
        pytest.param(2000, "planned", {"minutes": 90}, (2000, "lesson", 3000), id="uncharged, own rate not sent"),
        pytest.param(2000, "planned", {"rate_cents_per_hour": None}, (4800, "student", 4800), id="uncharged, cleared"),
    ],
)
async def test_the_quote_of_an_edit_is_what_the_patch_leaves_the_lesson_at(
    client: AsyncClient,
    session: AsyncSession,
    own: int | None,
    status: str,
    patch: dict[str, Any],
    price: tuple[int, str, int],
):
    """BIL-42, money rule 2: with `lesson_id` the quote of a full edit form is the price the same `PATCH` stores - the
    frozen rate or the rate valid now, by one rule - with an own rate not sent and one sent as `null` kept apart, and
    the payer stored on a billable lesson although the CRM's changed since. The quote stores nothing."""
    a, b = await _student(session, "A"), await _student(session, "B")
    payer = await _parent(session, "P", a, b)
    await _open(client, payer, "2026-11-01")
    assert (await client.put(f"/students/{a}/rates/2026-11-01", json={"cents_per_hour": 4000})).is_success
    body = {"student_id": str(a), "starts_at": "2026-11-10T15:00:00Z", "minutes": 60}
    lesson = (
        await client.post("/lessons", json={**body, "subject": "Mathe", "status": status, "rate_cents_per_hour": own})
    ).json()
    assert (await client.put(f"/students/{a}/rates/2026-11-01", json={"cents_per_hour": 4800})).is_success
    if patch.keys() <= {"minutes"}:
        await relations.remove_relation(session, payer, PartyRelationType.PAYS_FOR, a)
    edit = body | patch | ({"student_id": str(b)} if "student_id" in patch else {})

    quote = await client.post("/lessons/quote", json={**edit, "lesson_id": lesson["id"]})
    untouched = (await client.get(f"/lessons/{lesson['id']}")).json()
    patched = await client.patch(f"/lessons/{lesson['id']}", json=edit)

    assert (quote.status_code, patched.status_code) == (200, 200), quote.text
    keys = ["rate_cents_per_hour", "rate_source", "amount_cents"]
    assert tuple(quote.json()[key] for key in keys) == price
    if status == "held":
        keys += ["payer_id", "payer_name", "route"]  # A lesson not billable stores no payer.
    assert {key: quote.json()[key] for key in keys} == {key: patched.json()[key] for key in keys}
    assert untouched["amount_cents"] == lesson["amount_cents"] or status == "planned"


async def test_opening_an_account_and_settle_charge_what_the_window_holds_once(
    client: AsyncClient, session: AsyncSession
):
    """ "Opening an account charges the open lessons in its window and reports them"; `settle` charges a lesson that
    routed to the account without a write of its own, once; a closed account charges nothing."""
    child = await _student(session, "A")
    payer = await _parent(session, "P", child)
    lessons = [
        (
            await client.post(
                "/lessons",
                json={
                    "student_id": str(child),
                    "subject": "Mathe",
                    "starts_at": starts_at,
                    "minutes": 60,
                    "status": "held",
                },
            )
        ).json()["id"]
        for starts_at in ("2026-11-09T22:45:00Z", "2026-11-09T23:00:00Z", "2026-11-12T15:00:00Z")
    ]
    opened = await _open(client, payer, "2026-11-10")
    # Ticked without a write of the lesson service: what a tick racing the open can leave behind.
    missed = (
        await client.post(
            "/lessons",
            json={"student_id": str(child), "subject": "Mathe", "starts_at": "2026-11-13T15:00:00Z", "minutes": 60},
        )
    ).json()["id"]
    await session.execute(
        update(Lesson).where(Lesson.id == uuid.UUID(missed)).values(status="held", billable=True, payer_party_id=payer)
    )
    settled = await client.post(f"/prepaid-accounts/{opened['id']}/settle")
    again = await client.post(f"/prepaid-accounts/{opened['id']}/settle")
    await _close(session, opened["id"], date(2026, 11, 20))
    await session.execute(
        update(LessonCharge).where(LessonCharge.lesson_id == uuid.UUID(missed)).values(voided_at=datetime.now(UTC))
    )
    closed = await client.post(f"/prepaid-accounts/{opened['id']}/settle")

    assert (opened["charged_lesson_ids"], opened["balance_cents"]) == (lessons[1:], -6000)
    assert (settled.status_code, settled.json()["charged_lesson_ids"], settled.json()["balance_cents"]) == (
        200,
        [missed],
        -9000,
    )
    assert again.json()["charged_lesson_ids"] == closed.json()["charged_lesson_ids"] == []
    assert [len(await _charges(session, lesson_id)) for lesson_id in [*lessons, missed]] == [0, 1, 1, 1]


@pytest.mark.parametrize(
    ("patch", "status_code"),
    [
        pytest.param({"minutes": 90}, 409, id="minutes"),
        pytest.param({"status": "planned"}, 409, id="tick removed"),
        pytest.param({"rate_cents_per_hour": 2000}, 409, id="own rate"),
        pytest.param({"note": "Synthetic note"}, 200, id="note"),
        pytest.param(TICK, 200, id="ticked again"),
    ],
)
async def test_a_charge_on_a_closed_account_is_frozen(
    client: AsyncClient, session: AsyncSession, patch: dict[str, Any], status_code: int
):
    """BIL-42, decision S: an account closes at balance 0, so its charges are frozen like an invoice's - an edit that
    would void, rebook or re-rate one is `prepaid_account_closed`, any other leaves it, and the balance stays 0. A
    quote of the edit answers the same."""
    child = await _student(session, "A")
    account = await _open(client, await _parent(session, "P", child), "2026-11-01")
    body = {"student_id": str(child), "subject": "Mathe", "starts_at": "2026-11-10T15:00:00Z", "minutes": 60}
    lesson = (await client.post("/lessons", json={**body, "status": "held"})).json()
    session.add(
        PrepaidEntry(
            prepaid_account_id=uuid.UUID(account["id"]),
            kind=PrepaidEntryKind.ADJUSTMENT,
            amount_cents=3000,
            effective_on=date(2026, 11, 2),
            note="Synthetic credit",
            **BY,
        )
    )
    await _close(session, account["id"], date(2026, 11, 20))

    quoted = {key: value for key, value in (body | patch).items() if key not in {"status", "note", "subject"}}
    quote = await client.post("/lessons/quote", json={**quoted, "lesson_id": lesson["id"]})
    response = await client.patch(f"/lessons/{lesson['id']}", json=patch)
    charges = await _charges(session, lesson["id"])
    balance = (await client.get(f"/prepaid-accounts/{account['id']}")).json()["balance_cents"]

    refused = "prepaid_account_closed" if status_code == 409 else None
    assert (response.status_code, response.json().get("code")) == (status_code, refused)
    if "status" in patch or refused is None:  # A quote names no status: it shows the frozen price.
        assert (quote.status_code, quote.json()["amount_cents"]) == (200, 3000)
    else:
        assert (quote.status_code, quote.json()["code"]) == (409, refused)
    assert [(charge.amount_cents, charge.voided_at) for charge in charges] == [(3000, None)]
    assert balance == 0


TODAY_RATE, FUTURE_RATE = date(2020, 1, 1), date(2999, 1, 1)


@pytest.mark.parametrize(
    ("balance", "rates", "pending", "closed", "flagged", "hours"),
    [
        (4000, [(3000, TODAY_RATE), (4000, TODAY_RATE)], False, False, True, "1"),
        (4001, [(3000, TODAY_RATE), (4000, TODAY_RATE)], False, False, False, "1"),
        (3999, [(3000, TODAY_RATE), (4000, TODAY_RATE)], False, False, True, "0.75"),
        (3000, [(8000, FUTURE_RATE)], False, False, True, "1"),
        (3001, [], False, False, False, "1"),
        (-500, [(3000, TODAY_RATE)], True, False, False, None),
        (0, [(3000, TODAY_RATE)], False, True, False, "0"),
        (1000, [(0, TODAY_RATE)], False, False, False, None),
    ],
    ids=[
        "one hour at the highest rate",
        "a cent more",
        "a cent less: the quarter hours below",
        "a rate from the future: the default",
        "no student: the default",
        "a top-up pending, a minus",
        "closed",
        "a rate of 0",
    ],
)
async def test_low_credit_and_hours_left_follow_the_highest_rate_today_and_the_filter_agrees(
    client: AsyncClient,
    session: AsyncSession,
    balance: int,
    rates: list[tuple[int, date]],
    pending: bool,
    closed: bool,
    flagged: bool,
    hours: str | None,
):
    """BIL-42 (SFP-2b), M11: the balance against one hour at the highest rate valid today among the account's
    students - the default of 3000 cents without one -, never while a top-up carries no credit yet, never on a closed
    account; the filter returns exactly the flagged accounts. BIL-41 (SFP-2c), M20: `hours_left` is the balance at
    that rate in whole quarter hours rounded down, `null` on a minus."""
    children = [await _student(session, f"Low {n}") for n in range(len(rates))]
    session.add_all(
        Rate(student_party_id=child, cents_per_hour=c, valid_from=d)
        for child, (c, d) in zip(children, rates, strict=True)
    )
    payer = await _parent(session, "Low", *children)
    account = PrepaidAccount(
        payer_party_id=payer, opened_on=date(2026, 1, 1), closed_on=date(2026, 2, 1) if closed else None
    )
    session.add(account)
    await session.flush()
    if balance:
        session.add(
            PrepaidEntry(
                prepaid_account_id=account.id,
                kind=PrepaidEntryKind.ADJUSTMENT,
                amount_cents=balance,
                effective_on=date(2026, 1, 1),
                note="Synthetic balance",
                **BY,
            )
        )
    if pending:
        session.add(
            Invoice(
                payer_party_id=payer,
                state=InvoiceState.CREATED,
                kind=InvoiceKind.TOPUP,
                prepaid_account_id=account.id,
                sevdesk_contact_id="1",
                invoice_date=date(2026, 1, 2),
                delivery_from=date(2026, 1, 2),
                head_text="Synthetic head",
                foot_text="Synthetic foot",
                total_cents=6000,
                **BY,
            )
        )
    await session.flush()

    read = (await client.get(f"/prepaid-accounts/{account.id}")).json()
    filtered = {
        value: [
            item["id"]
            for item in (
                await client.get("/prepaid-accounts", params={"payer_id": str(payer), "low_credit": value})
            ).json()["items"]
        ]
        for value in ("true", "false")
    }

    assert (read["balance_cents"], read["topup_pending"], read["low_credit"]) == (balance, pending, flagged)
    assert read["hours_left"] == hours
    assert filtered == {"true": [str(account.id)] if flagged else [], "false": [] if flagged else [str(account.id)]}
