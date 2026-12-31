"""The top-up preview on Postgres (billing spec, SFP-2a; BIL-46, BIL-52): each golden top-up planned exactly - the
proposal read from the last top-up included - and sent as its ``saveInvoice`` request; and the refusals and blockers
of the route. The create, reconcile and drift of a top-up run with the invoice create's
(``test_billing_invoice_create``). Every name is synthetic.

sevDesk is a synthetic one behind ``httpx.MockTransport`` (``FakeSevdesk``) listing the golden's parts.
"""

import json
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.billing.params import get_sevdesk, get_sevdesk_account_id
from app.core.db.models import (
    Invoice,
    InvoiceKind,
    InvoiceState,
    PartyRelationType,
    PreferredMeetingTool,
    PrepaidAccount,
    PrepaidEntry,
    PrepaidEntryKind,
    Rate,
    TopupPosition,
)
from app.integrations.config import IntegrationAccount, IntegrationMode
from app.integrations.sevdesk.client import BASE_URL, SevdeskClient
from app.integrations.sevdesk.config import SevdeskSettings
from app.main import app
from app.services.billing import payers
from app.services.billing.builder import TopupRequest
from app.services.billing.invoice_create import invoice_draft
from app.services.billing.sevdesk import sevdesk_connect
from app.services.billing.topups import preview_topup
from app.services.crm import persons, relations
from app.services.crm.inputs import StudentRoleData
from tests.billing.scenarios.test_billing_scenarios import TOPUPS
from tests.billing.scenarios.topup_schema import TopupScenario
from tests.db.billing.subject_support import link_parts
from tests.integrations.sevdesk.fake_sevdesk import ACCOUNT_ID, TOKEN, FakeSevdesk, objects, page, recorded

pytestmark = pytest.mark.db


def _settings(mode: IntegrationMode = IntegrationMode.DRY_RUN, **fields: Any) -> SevdeskSettings:
    return SevdeskSettings(
        _env_file=None,
        mode=mode,
        account=IntegrationAccount.TRIAL,
        token=SecretStr(TOKEN),
        expected_account_id=ACCOUNT_ID,
        **fields,
    )


def _parts(parts: dict[str, tuple[int, str]]) -> FakeSevdesk:
    """sevDesk listing ``parts`` - subject to id and name - each shaped as the recorded listing's first part."""
    [template, *_] = recorded("discovery-07")["response"]["body"]["objects"]
    fake = FakeSevdesk()
    fake.on("GET", "/Part", page([{**template, "id": str(id_), "name": name} for id_, name in parts.values()]))
    return fake


async def _student(session: AsyncSession, firstname: str) -> uuid.UUID:
    student = StudentRoleData(preferred_meeting_tool=PreferredMeetingTool.DISCORD)
    return (await persons.create_person(session, firstname=firstname, lastname="Example", student=student)).id


async def _family(session: AsyncSession, children: list[str], contact: str | None = "21") -> tuple[uuid.UUID, ...]:
    """A payer, linked to ``contact``, who pays for a student of each first name; return the payer and the children."""
    payer = (await persons.create_person(session, firstname="Parent", lastname="A Example")).id
    kids = [await _student(session, firstname) for firstname in children]
    for kid in kids:
        await relations.put_relation(session, payer, PartyRelationType.PAYS_FOR, kid)
    if contact is not None:
        await payers.link_sevdesk_contact(session, payer, contact)
    return payer, *kids


async def _account(session: AsyncSession, payer: uuid.UUID, *, balance_cents: int = 0, **fields: Any) -> uuid.UUID:
    account = PrepaidAccount(payer_party_id=payer, opened_on=date(2026, 9, 1), **fields)
    session.add(account)
    await session.flush()
    if balance_cents:
        session.add(
            PrepaidEntry(
                prepaid_account_id=account.id,
                kind=PrepaidEntryKind.ADJUSTMENT,
                amount_cents=balance_cents,
                effective_on=date(2026, 9, 1),
                note="Synthetic balance",
                principal_type="application",
                principal_id="operator",
            )
        )
        await session.flush()
    return account.id


@pytest.mark.parametrize(
    ("path", "last_state"),
    [
        *(pytest.param(path, InvoiceState.CREATED, id=path.stem) for path in TOPUPS),
        pytest.param(
            TOPUPS[0].with_name("topup-proposal.json"), InvoiceState.CANCELLED, id="topup-proposal of a cancelled one"
        ),
    ],
)
async def test_the_preview_plans_a_golden_topup_exactly_and_the_create_sends_its_request(
    session: AsyncSession, path: Path, last_state: InvoiceState
):
    """BIL-46 from SFP-2a: every field of ``expected`` but the notes - the positions, their order, descriptions,
    quantities, rates and amounts, the total, the default top-up, the texts and the date - and the ``saveInvoice``
    request the planned top-up's draft sends. Without positions the preview proposes the last top-up's stored rows;
    a cancelled one counts, a remainder top-up in quarter hours, a failed and a discarded one after it never do."""
    scenario = TopupScenario.model_validate_json(path.read_bytes())
    given = scenario.input
    payer, *kids = await _family(session, [student.firstname for student in given.students])
    students = {student.key: kid for student, kid in zip(given.students, kids, strict=True)}
    session.add_all(
        Rate(student_party_id=students[r.student], cents_per_hour=r.cents_per_hour, valid_from=r.valid_from)
        for r in given.rates
    )
    account = await _account(
        session, payer, balance_cents=given.account.balance_cents, default_topup_cents=given.account.default_topup_cents
    )
    if given.last_topup is not None:
        last = [(students[p.student], p.subject, p.minutes, p.rate_cents_per_hour) for p in given.last_topup]
        await _stored_topup(session, payer, account, last, day=1, state=last_state)
    # Newer than the last top-up, and the only ones where the scenario has none: none is proposed.
    await _stored_topup(session, payer, account, [(kids[0], "Mathe", 60, 3000), (kids[0], "Physik", 75, 3000)], day=2)
    for day, state in ((3, InvoiceState.FAILED), (4, InvoiceState.DISCARDED)):
        await _stored_topup(session, payer, account, [(kids[0], "Mathe", 60, 3000)], day=day, state=state)
    parts = {subject: (part.id, part.name) for subject, part in given.sevdesk.parts.items()}
    fake = _parts(parts)
    await link_parts(session, {subject: part_id for subject, (part_id, _) in parts.items()})

    preview = await preview_topup(
        session,
        sevdesk_connect(_settings(), transport=fake.transport),
        account,
        None
        if given.positions is None
        else [TopupRequest(students[p.student], p.subject, p.minutes) for p in given.positions],
        sevdesk_account_id=ACCOUNT_ID,
        default_cents_per_hour=given.default_rate_cents_per_hour,
        now=given.now,
    )

    keys = {kid: key for key, kid in students.items()}
    expected = json.loads(path.read_bytes())["expected"]
    for position in expected["positions"]:
        del position["notes"]
    planned = preview.invoice
    assert {
        "positions": [
            {"student": keys[p.student_id], **{name: getattr(p, name) for name in _POSITION_FIELDS}}
            for p in (planned.positions if planned is not None else ())
        ],
        "total_cents": preview.total_cents,
        "default_topup_cents": preview.default_topup_cents,
    } == {name: expected[name] for name in ("positions", "total_cents", "default_topup_cents")}
    assert (preview.proposed, preview.blockers) == (given.positions is None, ())
    if expected["invoice"] is None:
        assert (planned, preview.positions, preview.fingerprint) == (None, (), None)
        return
    assert planned is not None
    request = expected["invoice"].pop("save_invoice")
    assert {
        name: str(value) if isinstance(value, date) else value for name, value in _invoice_fields(planned).items()
    } == expected["invoice"]
    assert await _sent(
        planned, given.payer.sevdesk_contact_id, given.sevdesk.contact_person_id, given.sevdesk.hour_unit_id
    ) == (request["method"], f"{BASE_URL}{request['path']}", request["body"])


_POSITION_FIELDS = (
    "subject",
    "part_name",
    "description",
    "minutes",
    "quantity",
    "rate_cents_per_hour",
    "rate_source",
    "amount_cents",
)


def _invoice_fields(planned: Any) -> dict[str, Any]:
    names = ("invoice_date", "delivery_from", "delivery_until", "header", "head_text", "foot_text", "tax_text")
    return {name: getattr(planned, name) for name in (*names, "time_to_pay_days")}


async def _stored_topup(
    session: AsyncSession,
    payer: uuid.UUID,
    account: uuid.UUID,
    rows: list[tuple[uuid.UUID, str, int, int]],
    *,
    day: int,
    state: InvoiceState = InvoiceState.CREATED,
) -> None:
    """A top-up of the account from the October ``day`` with ``rows`` - child, subject, minutes, rate - as stored."""
    invoice = Invoice(
        payer_party_id=payer,
        kind=InvoiceKind.TOPUP,
        prepaid_account_id=account,
        state=state,
        sevdesk_contact_id="21",
        invoice_date=date(2026, 10, day),
        delivery_from=date(2026, 10, day),
        head_text="Synthetic head",
        foot_text="Synthetic foot",
        total_cents=sum(minutes // 15 * (rate // 4) for _, _, minutes, rate in rows),
        principal_type="application",
        principal_id="operator",
        created_at=datetime(2026, 10, day, tzinfo=UTC),
    )
    session.add(invoice)
    await session.flush()
    session.add_all(
        TopupPosition(
            invoice_id=invoice.id,
            student_party_id=kid,
            subject=subject,
            part_name="Synthetic part",
            minutes=minutes,
            rate_cents_per_hour=rate,
            amount_cents=minutes // 15 * (rate // 4),
            description="Synthetic",
        )
        for kid, subject, minutes, rate in rows
    )
    await session.flush()


async def _sent(planned: Any, contact: int, contact_person: int, hour_unit: int) -> tuple[str, str, Any]:
    """The ``saveInvoice`` request the create's draft of ``planned`` sends, on a mocked transport."""
    sevdesk = FakeSevdesk()
    sevdesk.on(
        "POST",
        "/Invoice/Factory/saveInvoice",
        objects({"invoice": {"id": "1", "status": "100", "contact": {"id": str(contact), "objectName": "Contact"}}}),
    )
    settings = _settings(IntegrationMode.LIVE, contact_person_id=contact_person)
    async with SevdeskClient.connect(settings, transport=sevdesk.transport) as client:
        await client.save_invoice(invoice_draft(planned, contact_id=contact, hour_unit_id=hour_unit))
    [sent] = [request for request in sevdesk.requests if request.method == "POST"]
    return sent.method, str(sent.url), json.loads(sent.content)


# --- the route's refusals and blockers (BIL-52) ---

PART_IDS = {"Mathe": 31}


@pytest.fixture
async def fake(client: AsyncClient, session: AsyncSession) -> FakeSevdesk:
    """sevDesk for the routes of ``client``, whose teardown clears the overrides, and the subject linked to its part."""
    await link_parts(session, PART_IDS)
    fake = _parts({"Mathe": (31, "Mathe-Online")})
    app.dependency_overrides[get_sevdesk] = lambda: sevdesk_connect(_settings(), transport=fake.transport)
    app.dependency_overrides[get_sevdesk_account_id] = lambda: ACCOUNT_ID
    return fake


type Arrange = Callable[[AsyncSession, uuid.UUID, uuid.UUID], Awaitable[Any]]


async def _nothing(session: AsyncSession, account: uuid.UUID, kid: uuid.UUID) -> None:
    return None


async def _free_rate(session: AsyncSession, account: uuid.UUID, kid: uuid.UUID) -> None:
    session.add(Rate(student_party_id=kid, cents_per_hour=0, valid_from=date(2026, 1, 1)))
    await session.flush()


async def _in_minus(session: AsyncSession, account: uuid.UUID, kid: uuid.UUID) -> None:
    """A minus of 40.00 EUR: at the default 3000 cents, 75 minutes are 3750 and 90 minutes 4500 - neither the minus."""
    session.add(
        PrepaidEntry(
            prepaid_account_id=account,
            kind=PrepaidEntryKind.ADJUSTMENT,
            amount_cents=-4000,
            effective_on=date(2026, 9, 1),
            note="Synthetic minus",
            principal_type="application",
            principal_id="operator",
        )
    )
    await session.flush()


async def _closed(session: AsyncSession, account: uuid.UUID, kid: uuid.UUID) -> None:
    (await session.get_one(PrepaidAccount, account)).closed_on = date(2026, 12, 1)
    await session.flush()


async def _second_payer(session: AsyncSession, account: uuid.UUID, kid: uuid.UUID) -> None:
    other = (await persons.create_person(session, firstname="Parent", lastname="Z Example")).id
    await relations.put_relation(session, other, PartyRelationType.PAYS_FOR, kid)


async def _other_family(session: AsyncSession, account: uuid.UUID, kid: uuid.UUID) -> uuid.UUID:
    _, other = await _family(session, ["Student Z"], contact=None)
    return other


async def _no_student(session: AsyncSession, account: uuid.UUID, kid: uuid.UUID) -> uuid.UUID:
    """A person the account's payer pays for, without the student role."""
    person = (await persons.create_person(session, firstname="Person", lastname="Y Example")).id
    payer = (await session.get_one(PrepaidAccount, account)).payer_party_id
    await relations.put_relation(session, payer, PartyRelationType.PAYS_FOR, person)
    return person


@pytest.mark.parametrize(
    ("arrange", "position", "status", "code"),
    [
        (_nothing, {"minutes": 75}, 422, "topup_amount_out_of_range"),
        (_in_minus, {"minutes": 75}, 422, "topup_amount_out_of_range"),
        (_in_minus, {"minutes": 90}, 422, "topup_amount_out_of_range"),
        (_free_rate, {}, 422, "topup_amount_out_of_range"),
        (_closed, {}, 409, "prepaid_account_closed"),
        (_second_payer, {}, 422, "mixed_payers"),
        (_other_family, {}, 422, "mixed_payers"),
        (_no_student, {}, 422, "mixed_payers"),
    ],
    ids=[
        "a quarter hour outside a remainder",
        "a quarter hour below the minus",
        "a quarter hour above the minus",
        "a total below 1 cent",
        "a closed account",
        "a child with a second payer",
        "another payer's child",
        "a person without the student role",
    ],
)
async def test_a_topup_out_of_range_on_a_closed_account_or_for_another_payers_child_is_refused(
    client: AsyncClient,
    session: AsyncSession,
    fake: FakeSevdesk,
    arrange: Arrange,
    position: dict[str, Any],
    status: int,
    code: str,
):
    """M6, M28, decision C: whole hours unless the total pays the minus exactly, at least 1 cent, only the children the
    account's payer pays for now; a closed account takes none. Refused before sevDesk is read; the create repeats this
    preview before it stores anything."""
    payer, kid = await _family(session, ["Student B"])
    account = await _account(session, payer)
    named = await arrange(session, account, kid)
    body = {"student_id": str(named or kid), "subject": "Mathe", "minutes": 60, **position}

    response = await client.post(f"/prepaid-accounts/{account}/topups/preview", json={"positions": [body]})

    assert (response.status_code, response.json()["code"]) == (status, code)
    assert fake.sent() == []


@pytest.mark.parametrize(
    ("contact", "subject", "blockers"),
    [(None, "Mathe", ["no_sevdesk_contact"]), ("21", "Physik", ["subject_without_part"])],
    ids=["no sevDesk contact", "a subject without a part"],
)
async def test_a_blocked_topup_is_previewed_without_an_invoice_and_reads_no_sevdesk(
    client: AsyncClient,
    session: AsyncSession,
    fake: FakeSevdesk,
    contact: str | None,
    subject: str,
    blockers: list[str],
):
    payer, kid = await _family(session, ["Student B"], contact=contact)
    account = await _account(session, payer)

    response = await client.post(
        f"/prepaid-accounts/{account}/topups/preview",
        json={"positions": [{"student_id": str(kid), "subject": subject, "minutes": 60}]},
    )

    assert response.status_code == 200, response.text
    preview = response.json()
    assert (preview["blockers"], preview["invoice"], preview["fingerprint"], preview["total_cents"]) == (
        blockers,
        None,
        None,
        3000,
    )
    assert fake.sent() == []
