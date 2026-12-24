"""A credit account's statement, adjustments and close on Postgres (billing spec, SFP-1c; BIL-42, BIL-46). Every name
and amount is synthetic.

The golden statements are seeded row by row as stored - entries and charges with their ``created_at`` - and read
through the route; they are worked out by hand and signed off in their own PR (``tests/billing/scenarios/``).
"""

import random
import uuid
from datetime import UTC, date, datetime
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import func, inspect, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db.models import (
    Invoice,
    InvoiceKind,
    InvoiceState,
    Lesson,
    LessonCharge,
    LessonStatus,
    PartyRelationType,
    PreferredMeetingTool,
    PrepaidAccount,
    PrepaidEntry,
    PrepaidEntryKind,
    RateSource,
)
from app.core.db.models.billing.base import BillingBase
from app.services.billing import lessons, prepaid
from app.services.billing.berlin import berlin_day, berlin_midnight
from app.services.billing.errors import PrepaidAccountChargedAheadError
from app.services.crm import persons, relations
from app.services.crm.inputs import StudentRoleData
from tests.billing.scenarios.statement_schema import Input, Statement, StatementScenario
from tests.db.billing.charge_support import CHARGING

pytestmark = pytest.mark.db

BY = {"principal_type": "application", "principal_id": "operator"}
STATEMENTS = sorted((Path(__file__).resolve().parents[2] / "billing/scenarios/statements").glob("*.json"))


async def _person(session: AsyncSession, firstname: str, lastname: str, *, student: bool = True) -> uuid.UUID:
    role = StudentRoleData(preferred_meeting_tool=PreferredMeetingTool.DISCORD) if student else None
    return (await persons.create_person(session, firstname=firstname, lastname=lastname, student=role)).id


async def _family(session: AsyncSession, *children: tuple[str, str]) -> tuple[uuid.UUID, list[uuid.UUID]]:
    payer = await _person(session, "Parent", "Example", student=False)
    students = [await _person(session, *child) for child in children]
    for student in students:
        await relations.put_relation(session, payer, PartyRelationType.PAYS_FOR, student)
    return payer, students


def _invoice(payer: uuid.UUID, number: str | None, day: date) -> Invoice:
    return Invoice(
        payer_party_id=payer,
        state=InvoiceState.ISSUED,
        sevdesk_contact_id="1",
        sevdesk_number=number,
        invoice_date=day,
        delivery_from=day,
        head_text="Synthetic head",
        foot_text="Synthetic foot",
        total_cents=0,
        **BY,
    )


async def _seed(session: AsyncSession, given: Input) -> tuple[uuid.UUID, dict[uuid.UUID, str]]:
    """Store the scenario's account, entries, lessons and charges as they are; return the account and the key of
    every stored id."""
    payer, students = await _family(session, *((student.firstname, student.lastname) for student in given.students))
    student_ids = dict(zip((student.key for student in given.students), students, strict=True))
    account = PrepaidAccount(payer_party_id=payer, opened_on=given.account.opened_on)
    lessons = {
        lesson.key: Lesson(
            student_party_id=student_ids[lesson.student],
            subject=lesson.subject,
            starts_at=lesson.starts_at,
            minutes=lesson.minutes,
            status=LessonStatus.HELD,
            billable=True,
            payer_party_id=payer,
        )
        for lesson in given.lessons
    }
    invoices = {
        entry.key: _invoice(payer, entry.invoice_number, entry.effective_on)
        for entry in given.entries
        if entry.invoice_number
    }
    session.add_all([account, *lessons.values(), *invoices.values()])
    await session.flush()
    rows: dict[str, PrepaidEntry | LessonCharge] = {}
    for entry in given.entries:
        rows[entry.key] = PrepaidEntry(
            prepaid_account_id=account.id,
            kind=PrepaidEntryKind(entry.kind),
            amount_cents=entry.amount_cents,
            effective_on=entry.effective_on,
            invoice_id=invoices[entry.key].id if entry.key in invoices else None,
            note=entry.note,
            created_at=entry.created_at,
            voided_at=entry.voided and entry.voided.voided_at,
            void_reason=entry.voided and entry.voided.void_reason,
            **BY,
        )
    for charge in given.charges:
        rows[charge.key] = LessonCharge(
            lesson_id=lessons[charge.lesson].id,
            prepaid_account_id=account.id,
            student_party_id=student_ids[charge.student],
            minutes=charge.minutes,
            rate_cents_per_hour=charge.rate_cents_per_hour,
            rate_source=RateSource.STUDENT,
            amount_cents=charge.amount_cents,
            description="",
            part_name="",
            created_at=charge.created_at,
            voided_at=charge.voided and charge.voided.voided_at,
            void_reason=charge.voided and charge.voided.void_reason,
            **BY,
        )
    session.add_all(rows.values())
    await session.flush()
    keys = {row.id: key for key, row in rows.items()} | {id_: key for key, id_ in student_ids.items()}
    return account.id, keys


def _as_scenario(statement: dict[str, Any], keys: dict[uuid.UUID, str]) -> dict[str, Any]:
    """The statement in the scenario's terms: its keys instead of ids, and only the fields the scenario names."""

    def row(answered: dict[str, Any]) -> dict[str, Any]:
        return {
            "row": keys[uuid.UUID(answered["id"])],
            "day": answered["day"],
            "amount_cents": answered["amount_cents"],
            "balance_cents": answered["balance_cents"],
            "voided": answered["voided_at"] is not None,
        }

    return {
        "balance_cents": statement["balance_cents"],
        "sections": [
            {
                "carry_over_cents": section["carry_over_cents"],
                "topup": None if section["topup"] is None else row(section["topup"]),
                "rows": [row(answered) for answered in section["rows"]],
                "children": [
                    {
                        "student": keys[uuid.UUID(child["student_id"])],
                        "lesson_count": child["lesson_count"],
                        "minutes": child["minutes"],
                        "amount_cents": child["amount_cents"],
                    }
                    for child in section["children"]
                ],
                "remainder_cents": section["remainder_cents"],
            }
            for section in statement["sections"]
        ],
    }


def _expected(statement: Statement) -> dict[str, Any]:
    return statement.model_dump(mode="json", exclude={"sections": {"__all__": {"notes"}}})


@pytest.mark.parametrize("include_voided", [False, True], ids=["default", "with voided rows"])
@pytest.mark.parametrize("path", STATEMENTS, ids=[path.stem for path in STATEMENTS])
async def test_the_statement_equals_the_golden_statement(
    client: AsyncClient, session: AsyncSession, path: Path, include_voided: bool
):
    """BIL-46 (SFP-1c): order, sections, carry-over, lessons per child and remainders equal the statement worked out
    by hand - a negative carry-over included -, and voided rows show only on request. A ``pending`` field holds its
    question's proposal, so this checks the statement against the proposals too."""
    scenario = StatementScenario.model_validate_json(path.read_bytes())
    account_id, keys = await _seed(session, scenario.input)

    response = await client.get(
        f"/prepaid-accounts/{account_id}/statement", params={"include_voided": str(include_voided).lower()}
    )
    read = await client.get(f"/prepaid-accounts/{account_id}")

    assert response.status_code == 200, response.text
    expected = scenario.expected_with_voided if include_voided else scenario.expected
    assert _as_scenario(response.json(), keys) == _expected(expected)
    assert response.json()["balance_cents"] == read.json()["balance_cents"]


async def test_the_balance_is_a_sum_of_the_rows_that_count_and_no_column_stores_it(
    client: AsyncClient, session: AsyncSession
):
    """Money rule 6: the account read's balance and the statement's equal a recomputation here, over synthetic
    entries and charges of both signs, some voided - the active entries minus the active charges -, and no column of
    billing holds a balance."""
    rng = random.Random(1)
    payer, (student,) = await _family(session, ("Student", "A"))
    account = PrepaidAccount(payer_party_id=payer, opened_on=date(2026, 11, 1))
    session.add(account)
    await session.flush()
    entries = [
        PrepaidEntry(
            prepaid_account_id=account.id,
            kind=PrepaidEntryKind.ADJUSTMENT,
            amount_cents=rng.choice([-1, 1]) * rng.randrange(1, 20000),
            effective_on=date(2026, 11, rng.randrange(1, 29)),
            note="Synthetic",
            voided_at=datetime(2026, 12, 1, tzinfo=UTC) if rng.random() < 0.3 else None,
            **BY,
        )
        for _ in range(12)
    ]
    charges = []
    for day in rng.sample(range(1, 29), 10):
        lesson = Lesson(
            student_party_id=student,
            subject="Mathe",
            starts_at=datetime(2026, 11, day, 15, tzinfo=UTC),
            minutes=rng.choice([45, 60, 90]),
            status=LessonStatus.HELD,
            billable=True,
            payer_party_id=payer,
        )
        session.add(lesson)
        await session.flush()
        rate = rng.randrange(500, 1500) * 4
        charges.append(
            LessonCharge(
                lesson_id=lesson.id,
                prepaid_account_id=account.id,
                student_party_id=student,
                minutes=lesson.minutes,
                rate_cents_per_hour=rate,
                rate_source=RateSource.STUDENT,
                amount_cents=lesson.minutes // 15 * (rate // 4),
                description="",
                part_name="",
                voided_at=datetime(2026, 12, 1, tzinfo=UTC) if rng.random() < 0.3 else None,
                **BY,
            )
        )
    session.add_all([*entries, *charges])
    await session.flush()

    read = (await client.get(f"/prepaid-accounts/{account.id}")).json()
    statement = (await client.get(f"/prepaid-accounts/{account.id}/statement")).json()

    recomputed = sum(entry.amount_cents for entry in entries if entry.voided_at is None) - sum(
        charge.amount_cents for charge in charges if charge.voided_at is None
    )
    assert read["balance_cents"] == statement["balance_cents"] == recomputed
    columns = {column.key for mapper in BillingBase.registry.mappers for column in inspect(mapper).columns}
    assert not {column for column in columns if "balance" in column}


@pytest.mark.parametrize(
    ("today", "lesson_day", "closed_on"),
    [
        pytest.param(date(2026, 12, 1), date(2026, 11, 10), date(2026, 12, 1), id="today"),
        pytest.param(date(2026, 11, 10), date(2026, 11, 10), date(2026, 11, 11), id="after a lesson of today"),
        pytest.param(date(2026, 11, 9), date(2026, 11, 10), None, id="charged ahead"),
        pytest.param(date(2026, 10, 20), None, date(2026, 11, 1), id="the day it opened"),
    ],
)
async def test_the_close_ends_the_window_today_or_after_a_lesson_of_today(
    session: AsyncSession, today: date, lesson_day: date | None, closed_on: date | None
):
    """`closed_on` is today, or later when the account opens later or a lesson of today is charged to it: the window
    holds every charged lesson, and `ck_prepaid_account_window` holds. A lesson charged on a later Berlin day refuses
    the close, whatever the balance; unticked - here its charge voided with the adjustment -, it no longer does."""
    payer, (student,) = await _family(session, ("Student", "A"))
    account = PrepaidAccount(payer_party_id=payer, opened_on=date(2026, 11, 1))
    session.add(account)
    await session.flush()
    if lesson_day is not None:
        lesson = Lesson(
            student_party_id=student,
            subject="Mathe",
            starts_at=berlin_midnight(lesson_day).astimezone(UTC),
            minutes=60,
            status=LessonStatus.HELD,
            billable=True,
            payer_party_id=payer,
        )
        session.add(lesson)
        await session.flush()
        await prepaid.settle_prepaid(session, lesson, charging=prepaid.Charging(3000, *BY.values()))
        if closed_on is None:  # at a minus, too: unticking comes before settling it
            with pytest.raises(PrepaidAccountChargedAheadError):
                await prepaid.close_prepaid_account(session, account.id, today=today)
        await prepaid.add_adjustment(
            session, account.id, amount_cents=3000, note="Synthetic", effective_on=date(2026, 11, 2), **BY
        )

    if closed_on is None:
        with pytest.raises(PrepaidAccountChargedAheadError):
            await prepaid.close_prepaid_account(session, account.id, today=today)
        assert account.closed_on is None
        await session.execute(update(LessonCharge).values(voided_at=func.now(), void_reason="unticked"))
        await session.execute(update(PrepaidEntry).values(voided_at=func.now(), void_reason="Synthetic"))
        closed_on = today
    closed = await prepaid.close_prepaid_account(session, account.id, today=today)

    assert closed.closed_on == closed_on


@pytest.mark.parametrize(
    ("state", "balance"),
    [
        *(pytest.param(state, 0, id=state.value) for state in InvoiceState),
        pytest.param(InvoiceState.CREATED, 500, id="created, and a balance"),
    ],
)
async def test_a_close_is_refused_while_a_topup_is_pending_created_or_unknown_and_by_no_other_state(
    client: AsyncClient, session: AsyncSession, state: InvoiceState, balance: int
):
    """Decided 2026-12-21: at balance 0 an outstanding top-up refuses the close and nothing changes; one that is
    issued, cancelled, failed or discarded does not. It is asked before the balance, which its credit changes."""
    payer, _ = await _family(session, ("Student", "A"))
    account = PrepaidAccount(payer_party_id=payer, opened_on=date(2026, 11, 1))
    session.add(account)
    await session.flush()
    topup = _invoice(payer, None, date(2026, 11, 2))
    topup.kind, topup.prepaid_account_id, topup.state = InvoiceKind.TOPUP, account.id, state
    session.add(topup)
    if balance:
        session.add(
            PrepaidEntry(
                prepaid_account_id=account.id,
                kind=PrepaidEntryKind.ADJUSTMENT,
                amount_cents=balance,
                effective_on=date(2026, 11, 1),
                note="Synthetic",
                **BY,
            )
        )
    await session.flush()

    response = await client.post(f"/prepaid-accounts/{account.id}/close")

    outstanding = state.value in {"pending", "created", "unknown"}
    assert (response.status_code, response.json().get("code")) == (
        (409, "prepaid_account_topup_outstanding") if outstanding else (200, None)
    )
    assert ((await client.get(f"/prepaid-accounts/{account.id}")).json()["closed_on"] is None) is outstanding


async def test_close_needs_balance_0_and_lessons_after_it_go_to_the_invoice(client: AsyncClient, session: AsyncSession):
    """Decision S: a close at a balance other than 0 is `prepaid_account_not_settled` and changes nothing; at 0 it
    closes, a second close answers the account as it is, and the closed account stays at 0 - an adjustment or its void
    is `prepaid_account_closed`. Afterwards a lesson found inside the closed window and one after it go to the
    invoice: nothing charges them to the account."""
    payer, (student,) = await _family(session, ("Student", "A"))
    account = (await client.post("/prepaid-accounts", json={"payer_id": str(payer), "opened_on": "2026-11-01"})).json()
    base = f"/prepaid-accounts/{account['id']}"

    async def held(starts_at: str) -> dict[str, Any]:
        body = {"student_id": str(student), "subject": "Mathe", "starts_at": starts_at, "minutes": 60, "status": "held"}
        response = await client.post("/lessons", json=body)
        assert response.status_code == 201, response.text
        return response.json()

    await held("2026-11-10T15:00:00Z")
    in_debt = await client.post(f"{base}/close")
    credit = await client.post(f"{base}/entries", json={"amount_cents": 3000, "note": "Synthetic settlement"})
    closed = await client.post(f"{base}/close")
    today = berlin_day(datetime.now(UTC))
    again = await client.post(f"{base}/close")
    refused = [
        await client.post(f"{base}/entries", json={"amount_cents": -100, "note": "Synthetic"}),
        await client.post(f"{base}/entries/{credit.json()['id']}/void", json={"reason": "Synthetic"}),
    ]
    found_later = await held("2026-11-12T15:00:00Z")
    # Ticked as the route would once it ran: the route refuses the tick ahead (SF2-8).
    at = datetime.fromisoformat(f"{today.isoformat()}T23:30:00Z")
    tick = partial(lessons.create_lesson, session, student_id=student, subject="Mathe", minutes=60, charging=CHARGING)
    after = (await client.get(f"/lessons/{(await tick(starts_at=at, status=LessonStatus.HELD)).id}")).json()

    assert (in_debt.status_code, in_debt.json()["code"]) == (409, "prepaid_account_not_settled")
    assert (credit.status_code, credit.json()["effective_on"]) == (201, today.isoformat()), credit.text
    assert (closed.status_code, closed.json()["closed_on"], closed.json()["balance_cents"]) == (
        200,
        today.isoformat(),
        0,
    )
    assert again.json() == closed.json()
    assert [(response.status_code, response.json()["code"]) for response in refused] == [
        (409, "prepaid_account_closed")
    ] * 2
    assert [(lesson["route"], lesson["prepaid_account_id"]) for lesson in (found_later, after)] == [
        ("invoice", None)
    ] * 2
    assert (await client.get(f"{base}/statement")).json()["balance_cents"] == 0


async def test_only_an_adjustment_is_voided_through_the_entry_routes(client: AsyncClient, session: AsyncSession):
    """PD12: an adjustment is posted with its sign and note and voided once - the row stays with its reason; a
    top-up's credit and a lesson's charge, by the id the statement shows, are `prepaid_entry_not_voidable`, an id of
    neither `prepaid_entry_not_found`, and nothing of theirs changes."""
    payer, (student,) = await _family(session, ("Student", "A"))
    account = (await client.post("/prepaid-accounts", json={"payer_id": str(payer), "opened_on": "2026-11-01"})).json()
    base = f"/prepaid-accounts/{account['id']}"
    invoice = _invoice(payer, "RE-9031", date(2026, 11, 2))
    session.add(invoice)
    await session.flush()
    session.add(
        PrepaidEntry(
            prepaid_account_id=uuid.UUID(account["id"]),
            kind=PrepaidEntryKind.TOPUP,
            amount_cents=10000,
            effective_on=date(2026, 11, 2),
            invoice_id=invoice.id,
            **BY,
        )
    )
    body = {"student_id": str(student), "subject": "Mathe", "starts_at": "2026-11-10T15:00:00Z", "minutes": 60}
    assert (await client.post("/lessons", json={**body, "status": "held"})).status_code == 201
    adjustment = await client.post(
        f"{base}/entries", json={"amount_cents": -500, "note": "Synthetic", "effective_on": "2026-11-11"}
    )
    rows = (await client.get(f"{base}/statement")).json()["sections"][0]
    topup_id, charge_id = rows["topup"]["id"], rows["rows"][0]["id"]

    refused = [
        await client.post(f"{base}/entries/{entry_id}/void", json={"reason": "Synthetic"})
        for entry_id in (topup_id, charge_id, uuid.uuid4())
    ]
    voided = await client.post(f"{base}/entries/{adjustment.json()['id']}/void", json={"reason": "Synthetic: twice"})
    again = await client.post(f"{base}/entries/{adjustment.json()['id']}/void", json={"reason": "Synthetic"})
    statement = (await client.get(f"{base}/statement", params={"include_voided": "true"})).json()

    assert adjustment.status_code == 201, adjustment.text
    assert {key: adjustment.json()[key] for key in ("kind", "amount_cents", "effective_on", "note", "voided_at")} == {
        "kind": "adjustment",
        "amount_cents": -500,
        "effective_on": "2026-11-11",
        "note": "Synthetic",
        "voided_at": None,
    }
    assert [(response.status_code, response.json()["code"]) for response in refused] == [
        (422, "prepaid_entry_not_voidable"),
        (422, "prepaid_entry_not_voidable"),
        (404, "prepaid_entry_not_found"),
    ]
    assert (voided.status_code, voided.json()["void_reason"]) == (200, "Synthetic: twice")
    assert voided.json()["voided_at"] is not None
    assert (again.status_code, again.json()["code"]) == (409, "prepaid_entry_already_voided")
    shown = [(row["kind"], row["voided_at"] is None) for row in statement["sections"][0]["rows"]]
    assert shown == [("lesson", True), ("adjustment", False)]
    assert statement["balance_cents"] == 10000 - 3000
