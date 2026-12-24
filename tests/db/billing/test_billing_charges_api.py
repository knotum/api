"""Charges and open lessons on Postgres (billing spec, SF5-3; BIL-47): which lessons are open and how each is
billed, and what an active charge on an invoice forbids. Every name is synthetic.

A charge is written directly (``charge_support``): the invoice create that stores charges is SF6-1's.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db.models import PartyRelationType, PrepaidAccount
from app.services.crm import persons, relations
from tests.db.billing.charge_support import charge

pytestmark = pytest.mark.db

# Lessons that ended days ago, and one that starts tomorrow: the list compares with the request's own time.
_TODAY = datetime.now(UTC).replace(second=0, microsecond=0)


def _days_ago(days: int) -> str:
    return (_TODAY - timedelta(days=days)).isoformat()


async def _lesson(client: AsyncClient, student: uuid.UUID, starts_at: str, **fields: Any) -> dict[str, Any]:
    body = {"student_id": str(student), "subject": "Mathe", "starts_at": starts_at, "minutes": 60, **fields}
    response = await client.post("/lessons", json=body)
    assert response.status_code == 201, response.text
    return response.json()


async def _row(session: AsyncSession, table: str, column: str, value: str) -> tuple[str, str]:
    """A row byte for byte: its JSON and its ``ctid``, which every write moves."""
    row = (
        await session.execute(
            text(f"SELECT ctid::text, to_jsonb(t)::text FROM billing.{table} t WHERE {column} = :value"),
            {"value": uuid.UUID(value)},
        )
    ).one()
    return tuple(row)


async def _void(session: AsyncSession, lesson_id: str) -> None:
    await session.execute(
        text("UPDATE billing.lesson_charge SET voided_at = now(), void_reason = 'discarded' WHERE lesson_id = :id"),
        {"id": uuid.UUID(lesson_id)},
    )


async def test_every_open_lesson_is_listed_once_with_its_route(
    client: AsyncClient, session: AsyncSession, student: uuid.UUID, new_student
):
    """Open: billable, ended and without an active charge - a voided charge frees the lesson. A payer billed by hand
    routes `manual` - a student paying for itself or a parent paying for one -, a payer's lesson in the window of its
    open credit account `prepaid` while the account has not charged it, every other payer `invoice`. Each open
    lesson appears once, across pages too, as its lesson read with its route."""
    by_hand = await new_student()
    prepaid = await new_student()
    child = await new_student()
    parent = (await persons.create_person(session, firstname="Parent", lastname="A")).id
    await relations.put_relation(session, parent, PartyRelationType.PAYS_FOR, child)
    for payer in (by_hand, parent):
        assert (await client.put(f"/parties/{payer}/manual-billing", json={})).status_code == 200
    parents = await _lesson(client, child, _days_ago(8), status="held")
    held = await _lesson(client, student, _days_ago(6), status="held")
    manual = await _lesson(client, by_hand, _days_ago(5), status="held")
    in_credit = await _lesson(client, prepaid, (_TODAY - timedelta(days=4, hours=12)).isoformat(), status="held")
    # An account the tick missed, written directly: opening one through the route charges the lesson (SFP-1b).
    session.add(PrepaidAccount(payer_party_id=prepaid, opened_on=(_TODAY - timedelta(days=5)).date()))
    late = await _lesson(client, student, _days_ago(4))
    await client.put(
        f"/lessons/{late['id']}/cancellation", json={"kind": "no_show", "status": "cancelled", "billable": True}
    )
    voided = await _lesson(client, student, _days_ago(3), status="held")
    await charge(session, uuid.UUID(voided["id"]), voided=True)
    charged = await _lesson(client, student, _days_ago(2), status="held")
    await charge(session, uuid.UUID(charged["id"]))
    goodwill = await _lesson(client, student, _days_ago(1), status="held")
    await client.patch(f"/lessons/{goodwill['id']}", json={"billable": False})
    await _lesson(client, student, _days_ago(7))  # planned
    ticked_ahead = datetime.now(UTC).replace(second=0, microsecond=0) + timedelta(minutes=30)
    await _lesson(client, student, ticked_ahead.isoformat(), status="held")  # not started (SF2-8: at most 30 min)
    running = datetime.now(UTC).replace(second=0, microsecond=0) - timedelta(minutes=30)
    await _lesson(client, student, running.isoformat(), status="held")  # started, not ended

    response = await client.get("/billable-lessons")
    pages = [
        (await client.get("/billable-lessons", params={"limit": 2, "offset": offset})).json() for offset in (0, 2, 4)
    ]

    assert response.status_code == 200
    listed = response.json()
    assert [(item["id"], item["route"]) for item in listed["items"]] == [
        (parents["id"], "manual"),
        (held["id"], "invoice"),
        (manual["id"], "manual"),
        (in_credit["id"], "prepaid"),
        (late["id"], "invoice"),
        (voided["id"], "invoice"),
    ]
    assert listed["total"] == 6
    assert [item["id"] for page in pages for item in page["items"]] == [item["id"] for item in listed["items"]]
    for item in listed["items"]:
        assert {**item, "route": None} == {**(await client.get(f"/lessons/{item['id']}")).json(), "route": None}


@pytest.mark.parametrize(
    ("method", "suffix", "body"),
    [
        ("PATCH", "", {"note": "Synthetic note"}),
        ("PUT", "/cancellation", {"kind": "no_show", "status": "cancelled", "billable": True}),
        ("POST", "/resolve-payer", None),
    ],
    ids=["patch", "cancellation", "resolve-payer"],
)
async def test_a_lesson_charged_on_an_invoice_cannot_be_edited_until_its_charge_is_voided(
    client: AsyncClient, session: AsyncSession, student: uuid.UUID, method: str, suffix: str, body: Any
):
    """`lesson_charged`, and the lesson stays as it is; once the invoice is discarded - its charge voided - the same
    edit passes. A quote of an edit is refused alike, the quote of the lesson as it stands is not."""
    lesson = await _lesson(client, student, _days_ago(2), status="held")
    await charge(session, uuid.UUID(lesson["id"]))
    before = await _row(session, "lesson", "id", lesson["id"])

    refused = await client.request(method, f"/lessons/{lesson['id']}{suffix}", json=body)
    form = {key: lesson[key] for key in ("student_id", "starts_at", "minutes")} | {"lesson_id": lesson["id"]}
    quotes = [await client.post("/lessons/quote", json=form | edit) for edit in ({}, {"minutes": 90})]
    unchanged = await _row(session, "lesson", "id", lesson["id"])
    await _void(session, lesson["id"])
    passed = await client.request(method, f"/lessons/{lesson['id']}{suffix}", json=body)

    assert (refused.status_code, refused.json()["code"]) == (409, "lesson_charged")
    assert [quote.status_code for quote in quotes] == [200, 409]
    assert quotes[1].json()["code"] == "lesson_charged"
    assert unchanged == before
    assert passed.status_code == 200, passed.text


async def test_a_rate_set_again_or_deleted_changes_no_charge_and_the_lesson_read_keeps_the_charges_price(
    client: AsyncClient, session: AsyncSession, student: uuid.UUID
):
    """Money rule 2: the rate is frozen on the charge; a later rate change touches none (SF2-3), and the lesson's read
    shows the charge's rate, source, amount and invoice, not the price the rate would give now (SF5-5)."""
    day = (_TODAY - timedelta(days=30)).date().isoformat()
    assert (await client.put(f"/students/{student}/rates/{day}", json={"cents_per_hour": 3000})).status_code == 200
    lesson = await _lesson(client, student, _days_ago(2), status="held")
    charged = await charge(session, uuid.UUID(lesson["id"]), rate_cents_per_hour=3000)
    before = await _row(session, "lesson_charge", "lesson_id", lesson["id"])

    assert (await client.put(f"/students/{student}/rates/{day}", json={"cents_per_hour": 4000})).status_code == 200
    read = (await client.get(f"/lessons/{lesson['id']}")).json()
    assert (await client.delete(f"/students/{student}/rates/{day}")).status_code == 204

    assert await _row(session, "lesson_charge", "lesson_id", lesson["id"]) == before
    assert (read["rate_cents_per_hour"], read["rate_source"], read["amount_cents"], read["invoice_id"]) == (
        3000,
        "student",
        3000,
        str(charged.invoice_id),
    )
