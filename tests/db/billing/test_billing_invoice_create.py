"""Creating an invoice draft on Postgres (billing spec, SF6-1; BIL-50): the pending row before the call, one call,
the outcome on proof, the read-back, the concurrency and the dry run. Every name is synthetic.

The create opens its own sessions and commits, so it cannot run on the rolled-back ``session`` fixture: these tests
commit their data and remove it afterwards. sevDesk is a synthetic one behind ``httpx.MockTransport``
(``FakeSevdesk``), answering with SP-SD's recorded bodies (never edited; a test changes its copy).
"""

import asyncio
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import delete, select, update

from app.api.v1.billing.params import get_billing_settings, get_part_ids, get_sevdesk
from app.core.auth import AuthSettings, Scope, create_application_access_token
from app.core.auth.dependencies import get_auth_settings
from app.core.config import BillingSettings
from app.core.db import Database
from app.core.db.dependencies import get_database, get_db_session
from app.core.db.models import (
    Invoice,
    InvoiceState,
    Lesson,
    LessonCharge,
    LessonStatus,
    Party,
    PartyRelationType,
    PreferredMeetingTool,
    Rate,
)
from app.integrations.config import IntegrationAccount, IntegrationMode
from app.integrations.errors import IntegrationRefusedError
from app.integrations.sevdesk.client import SevdeskClient
from app.integrations.sevdesk.config import SevdeskSettings
from app.integrations.sevdesk.invoices import InvoiceDraft
from app.integrations.sevdesk.models import SavedInvoice
from app.main import app
from app.services.billing import lessons, payers
from app.services.billing.sevdesk import sevdesk_connect
from app.services.crm import persons, relations
from app.services.crm.inputs import StudentRoleData
from tests.integrations.sevdesk.fake_sevdesk import ACCOUNT_ID, TOKEN, FakeSevdesk, page, recorded

pytestmark = pytest.mark.db

SAVE = "/Invoice/Factory/saveInvoice"
SEVDESK_INVOICE = 139163120
"""The draft's id in the recorded ``saveInvoice`` answer (``invoice-27``) and its read-back (``read-back-28``)."""
PART_IDS = {"Mathe": 58956695}
"""``Mathe-Online`` in the recorded listing (``discovery-07``)."""
_AUTH = AuthSettings(secret_key=SecretStr("test-signing-secret-with-at-least-32-bytes"))
_NOW = datetime.now(UTC).replace(second=0, microsecond=0)


def _settings(**fields: Any) -> SevdeskSettings:
    settings = SevdeskSettings(
        _env_file=None,
        mode=IntegrationMode.LIVE,
        account=IntegrationAccount.TRIAL,
        token=SecretStr(TOKEN),
        expected_account_id=ACCOUNT_ID,
        contact_person_id=11,
        hour_unit_id=12,
    )
    return settings.model_copy(update=fields)


def _saved() -> httpx.Response:
    """sevDesk's answer to ``saveInvoice`` as recorded."""
    answer = recorded("invoice-27")["response"]
    return httpx.Response(answer["status"], json=answer["body"])


def _read_back(fake: FakeSevdesk, *, sum_net: str, positions: list[str]) -> None:
    """The read-back as recorded, with sevDesk's ``sumNet`` and one position per sum given."""
    invoice = recorded("read-back-28")["response"]["body"]
    invoice["objects"][0]["sumNet"] = sum_net
    fake.on("GET", f"/Invoice/{SEVDESK_INVOICE}", httpx.Response(200, json=invoice))
    listing = recorded("read-back-29")["response"]["body"]
    position = listing["objects"][0]
    listing["objects"] = [
        {**position, "id": str(int(position["id"]) + n), "sumNet": s} for n, s in enumerate(positions)
    ]
    fake.on("GET", f"/Invoice/{SEVDESK_INVOICE}/getPositions", httpx.Response(200, json=listing))


@dataclass
class Family:
    payer: uuid.UUID
    student: uuid.UUID
    lesson_ids: list[str]


@pytest.fixture
async def family(db: Database) -> AsyncIterator[Family]:
    """A committed payer linked to a sevDesk contact and a student with two held lessons of an hour at the default
    rate (3000 cents); afterwards everything is removed, charges and invoices first."""
    async with db.session() as setup:
        student = await persons.create_person(
            setup,
            firstname="Student",
            lastname="B",
            student=StudentRoleData(preferred_meeting_tool=PreferredMeetingTool.DISCORD),
        )
        parent = await persons.create_person(setup, firstname="Parent", lastname="A")
        await relations.put_relation(setup, parent.id, PartyRelationType.PAYS_FOR, student.id)
        await payers.link_sevdesk_contact(setup, parent.id, "1234567")
        held = [
            await lessons.create_lesson(
                setup,
                student_id=student.id,
                subject="Mathe",
                starts_at=_NOW - timedelta(days=days),
                minutes=60,
                status=LessonStatus.HELD,
            )
            for days in (9, 2)
        ]
    ids = [parent.id, student.id]
    try:
        yield Family(parent.id, student.id, [str(lesson.id) for lesson in held])
    finally:
        async with db.session() as cleanup:
            await cleanup.execute(delete(LessonCharge).where(LessonCharge.student_party_id.in_(ids)))
            await cleanup.execute(delete(Invoice).where(Invoice.payer_party_id.in_(ids)))
            await cleanup.execute(delete(Lesson).where(Lesson.student_party_id.in_(ids)))
            await cleanup.execute(delete(Rate).where(Rate.student_party_id.in_(ids)))
            await cleanup.execute(delete(Party).where(Party.id.in_(ids)))


@pytest.fixture
def fake() -> FakeSevdesk:
    """sevDesk with its parts and the recorded draft: saved and read back with the two lessons' 60.00 EUR."""
    fake = FakeSevdesk()
    fake.on("GET", "/Part", page(recorded("discovery-07")["response"]["body"]["objects"]))
    fake.on("POST", SAVE, _saved())
    _read_back(fake, sum_net="60", positions=["30", "30"])
    return fake


@pytest.fixture
async def api(db: Database, fake: FakeSevdesk) -> AsyncIterator[AsyncClient]:
    """A client of the app on the test database itself - committing sessions, as in production - with both billing
    scopes and the synthetic sevDesk in ``live`` mode."""

    async def request_session() -> AsyncIterator[Any]:
        async with db.session() as session:
            yield session

    app.dependency_overrides[get_database] = lambda: db
    app.dependency_overrides[get_db_session] = request_session
    app.dependency_overrides[get_auth_settings] = lambda: _AUTH
    app.dependency_overrides[get_billing_settings] = lambda: BillingSettings(
        _env_file=None, default_rate_cents_per_hour=3000
    )
    app.dependency_overrides[get_part_ids] = lambda: PART_IDS
    _use(fake, _settings())
    token = create_application_access_token(
        _AUTH,
        principal_id=uuid.UUID("00000000-0000-0000-0000-000000000001"),
        client_id="operator",
        scopes=[str(Scope.BILLING_READ), str(Scope.BILLING_WRITE)],
    )
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://testserver/api/v1/billing",
            headers={"Authorization": f"Bearer {token.access_token}"},
        ) as client:
            yield client
    finally:
        app.dependency_overrides.clear()


def _use(fake: FakeSevdesk, settings: SevdeskSettings) -> None:
    app.dependency_overrides[get_sevdesk] = lambda: sevdesk_connect(settings, transport=fake.transport)


def _answer_save(fake: FakeSevdesk, save: Callable[[httpx.Request], Awaitable[httpx.Response]]) -> None:
    """``saveInvoice`` answered by a coroutine - one that opens a session of its own - and every other route by the
    fake, which records the request either way."""

    async def handler(request: httpx.Request) -> httpx.Response:
        if (request.method, request.url.path) == ("POST", f"/api/v1{SAVE}"):
            fake.requests.append(request)
            return await save(request)
        return fake(request)

    app.dependency_overrides[get_sevdesk] = lambda: sevdesk_connect(_settings(), transport=httpx.MockTransport(handler))


async def _create(api: AsyncClient, lesson_ids: list[str], fingerprint: str | None = None) -> httpx.Response:
    if fingerprint is None:
        preview = await api.post("/invoices/preview", json={"lesson_ids": lesson_ids})
        fingerprint = preview.json()["fingerprint"]
    return await api.post("/invoices", json={"lesson_ids": lesson_ids, "fingerprint": fingerprint})


async def _stored(db: Database, payer: uuid.UUID) -> list[tuple[InvoiceState, int, int]]:
    """Each invoice of the payer: its state, its charges and its active charges."""
    async with db.session(write=False) as session:
        invoices = list(await session.scalars(select(Invoice).where(Invoice.payer_party_id == payer)))
        charges = list(
            await session.scalars(select(LessonCharge).where(LessonCharge.invoice_id.in_([i.id for i in invoices])))
        )
    return [
        (
            invoice.state,
            sum(charge.invoice_id == invoice.id for charge in charges),
            sum(charge.invoice_id == invoice.id and charge.voided_at is None for charge in charges),
        )
        for invoice in invoices
    ]


async def test_the_pending_row_and_its_charges_are_committed_before_the_transport_sees_the_request(
    api: AsyncClient, db: Database, fake: FakeSevdesk, family: Family
):
    """Money rule 8: a second session reads them inside the mocked call. The answer is the invoice read back, and the
    reads list it as stored."""
    seen = []

    async def save(request: httpx.Request) -> httpx.Response:
        seen.extend(await _stored(db, family.payer))
        return _saved()

    _answer_save(fake, save)

    response = await _create(api, family.lesson_ids)

    assert seen == [(InvoiceState.PENDING, 2, 2)]
    assert response.status_code == 201, response.text
    created = response.json()
    assert (created["state"], created["sevdesk_invoice_id"], created["total_cents"]) == ("created", "139163120", 6000)
    assert (created["sevdesk_total_cents"], created["drift"]) == (6000, False)
    assert response.headers["location"] == f"/api/v1/billing/invoices/{created['id']}"
    assert (await api.get(f"/invoices/{created['id']}")).json() == created
    assert created in (await api.get("/invoices")).json()["items"]
    assert await _stored(db, family.payer) == [(InvoiceState.CREATED, 2, 2)]


async def test_the_outcome_is_stored_only_on_a_row_still_pending(
    api: AsyncClient, db: Database, fake: FakeSevdesk, family: Family
):
    """A reconcile that resolved the row during the call - here to `failed`, its charges voided - keeps its state."""

    async def save(request: httpx.Request) -> httpx.Response:
        async with db.session() as reconcile:
            await reconcile.execute(
                update(Invoice).where(Invoice.payer_party_id == family.payer).values(state=InvoiceState.FAILED)
            )
            await reconcile.execute(
                update(LessonCharge)
                .where(LessonCharge.student_party_id == family.student)
                .values(voided_at=datetime.now(UTC), void_reason="failed")
            )
        return _saved()

    _answer_save(fake, save)

    response = await _create(api, family.lesson_ids)

    assert (response.status_code, response.json()["state"], response.json()["sevdesk_invoice_id"]) == (
        201,
        "failed",
        None,
    )
    assert await _stored(db, family.payer) == [(InvoiceState.FAILED, 2, 0)]


def _error_bodies() -> httpx.Response:
    answer = recorded("error-bodies-142")["response"]
    return httpx.Response(answer["status"], json=answer["body"])


@pytest.mark.parametrize(
    ("answer", "settings", "state", "sent", "active"),
    [
        (_saved(), {}, "created", 1, 2),
        (_error_bodies(), {}, "failed", 1, 0),
        (IntegrationRefusedError("synthetic: refused before sending"), {}, "failed", 0, 0),
        (httpx.ConnectError("synthetic: the connection was cut"), {}, "unknown", 1, 2),
        (httpx.Response(500, json={"error": {"message": "synthetic"}}), {}, "unknown", 1, 2),
        (httpx.Response(201, content=b"<html>synthetic</html>"), {}, "unknown", 1, 2),
    ],
    ids=["2xx", "4xx", "refused before sending", "lost connection", "5xx", "unreadable 2xx"],
)
async def test_save_invoice_is_sent_once_and_only_a_rejection_or_a_refusal_fails_the_invoice(
    api: AsyncClient,
    db: Database,
    fake: FakeSevdesk,
    family: Family,
    answer: httpx.Response | Exception,
    settings: dict[str, Any],
    state: str,
    sent: int,
    active: int,
    monkeypatch: pytest.MonkeyPatch,
):
    """Money rule 8: never repeated; `failed` voids the charges and opens the lessons again, everything unproven is
    `unknown` and keeps them. A refusal before sending is the client's - a guard of the transport, say -, raised
    where the request would leave."""
    if isinstance(answer, IntegrationRefusedError):

        async def refuse(client: SevdeskClient, draft: InvoiceDraft) -> SavedInvoice:
            raise answer

        monkeypatch.setattr(SevdeskClient, "save_invoice", refuse)
    else:
        fake.on("POST", SAVE, answer)
    _use(fake, _settings(**settings))

    response = await _create(api, family.lesson_ids)

    assert (response.status_code, response.json()["state"]) == (201, state)
    assert fake.sent("POST") == [f"POST {SAVE}"] * sent
    assert await _stored(db, family.payer) == [(InvoiceState(state), 2, active)]
    open_ids = {item["id"] for item in (await api.get("/billable-lessons")).json()["items"]}
    assert (open_ids >= set(family.lesson_ids)) == (active == 0)


async def test_two_creates_for_one_lesson_charge_it_once_and_the_other_is_lesson_charged_before_any_call(
    api: AsyncClient, db: Database, fake: FakeSevdesk, family: Family
):
    lesson_ids = family.lesson_ids[:1]
    fingerprint = (await api.post("/invoices/preview", json={"lesson_ids": lesson_ids})).json()["fingerprint"]
    _read_back(fake, sum_net="30", positions=["30"])

    async with db.session() as holder:
        # Both creates pass the identity check and wait for the lesson the holder keeps locked ...
        await holder.execute(select(Lesson.id).where(Lesson.id == uuid.UUID(lesson_ids[0])).with_for_update())
        creates = [asyncio.create_task(_create(api, lesson_ids, fingerprint)) for _ in range(2)]
        await asyncio.sleep(0.5)
        assert not any(create.done() for create in creates), "both creates wait for the lesson"
        assert fake.sent("POST") == []
    # ... and, once it is free, one charges it while the other finds the charge.
    answers = await asyncio.wait_for(asyncio.gather(*creates), timeout=10)

    assert sorted((answer.status_code, answer.json().get("code")) for answer in answers) == [
        (201, None),
        (409, "lesson_charged"),
    ]
    assert fake.sent("POST") == [f"POST {SAVE}"]
    assert await _stored(db, family.payer) == [(InvoiceState.CREATED, 1, 1)]


async def test_a_create_waiting_for_a_lesson_changed_meanwhile_is_preview_outdated_and_sends_nothing(
    api: AsyncClient, db: Database, fake: FakeSevdesk, family: Family
):
    """The preview is repeated under the lessons' locks: a change committed while the create waits is seen."""
    lesson_ids = family.lesson_ids[:1]
    fingerprint = (await api.post("/invoices/preview", json={"lesson_ids": lesson_ids})).json()["fingerprint"]

    async with db.session() as holder:
        lesson = Lesson.id == uuid.UUID(lesson_ids[0])
        await holder.execute(select(Lesson.id).where(lesson).with_for_update())
        create = asyncio.create_task(_create(api, lesson_ids, fingerprint))
        await asyncio.sleep(0.5)
        assert not create.done(), "the create waits for the lesson"
        await holder.execute(update(Lesson).where(lesson).values(minutes=90))
    answer = await asyncio.wait_for(create, timeout=10)

    assert (answer.status_code, answer.json()["code"]) == (409, "preview_outdated")
    assert fake.sent("POST") == []
    assert await _stored(db, family.payer) == []


async def _outdated(api: AsyncClient, family: Family) -> str:
    """A rate set after the preview: the fingerprint the request carries is the old one."""
    fingerprint = (await api.post("/invoices/preview", json={"lesson_ids": family.lesson_ids})).json()["fingerprint"]
    response = await api.put(f"/students/{family.student}/rates/2000-01-01", json={"cents_per_hour": 3200})
    assert response.status_code == 200, response.text
    return fingerprint


async def _blocked(api: AsyncClient, family: Family) -> str:
    """Goodwill on a lesson after the preview."""
    fingerprint = (await api.post("/invoices/preview", json={"lesson_ids": family.lesson_ids})).json()["fingerprint"]
    assert (await api.patch(f"/lessons/{family.lesson_ids[0]}", json={"billable": False})).status_code == 200
    return fingerprint


@pytest.mark.parametrize(
    ("change", "status", "code"),
    [(_outdated, 409, "preview_outdated"), (_blocked, 422, "invoice_blocked")],
    ids=["outdated", "blocked"],
)
async def test_an_outdated_or_blocked_preview_stores_nothing_and_sends_nothing(
    api: AsyncClient,
    db: Database,
    fake: FakeSevdesk,
    family: Family,
    change: Callable[[AsyncClient, Family], Awaitable[str]],
    status: int,
    code: str,
):
    fingerprint = await change(api, family)

    response = await _create(api, family.lesson_ids, fingerprint)

    assert (response.status_code, response.json()["code"]) == (status, code)
    assert fake.sent("POST") == []
    assert await _stored(db, family.payer) == []


@pytest.mark.parametrize(
    ("sum_net", "positions", "drift"),
    [
        ("60", ["30", "30"], False),
        ("60.01", ["30", "30.01"], True),
        ("60", ["30", "29.99"], True),
        ("60.01", ["30", "30"], True),
        ("60", ["60"], True),
        ("60", ["30", "30", "0"], True),
        (None, [], True),
    ],
    ids=[
        "equal",
        "sumNet and positions differ from the total",
        "positions differ from the total and sumNet",
        "sumNet differs from the positions and the total",
        "a position fewer, the sums equal",
        "a position of 0 more, the sums equal",
        "read fails",
    ],
)
async def test_the_read_back_sum_equals_the_local_total_to_the_cent_or_sets_drift(
    api: AsyncClient,
    fake: FakeSevdesk,
    family: Family,
    sum_net: str | None,
    positions: list[str],
    drift: bool,
):
    """Money rule 10 (S19): a difference of one cent, another number of positions than the two submitted, or a
    read-back that fails flags the draft; it stays `created`. The number alone shows a position of 0 cents lost."""
    if sum_net is None:
        fake.on("GET", f"/Invoice/{SEVDESK_INVOICE}", httpx.ConnectError("synthetic: the read failed"))
    else:
        _read_back(fake, sum_net=sum_net, positions=positions)

    created = (await _create(api, family.lesson_ids)).json()

    assert (created["state"], created["drift"]) == ("created", drift)


async def test_a_dry_run_answers_the_planned_draft_and_stores_and_sends_nothing(
    api: AsyncClient, db: Database, fake: FakeSevdesk, family: Family
):
    """PD10: `200` with the planned invoice and the `saveInvoice` request, without a `customerInternalNote`
    (decision R); sevDesk is only read."""
    _use(fake, _settings(mode=IntegrationMode.DRY_RUN))

    response = await _create(api, family.lesson_ids)

    assert response.status_code == 200, response.text
    planned = response.json()
    assert (planned["lesson_ids"], planned["payer_id"]) == (family.lesson_ids, str(family.payer))
    assert planned["request"]["method"] == "POST" and planned["request"]["url"].endswith(SAVE)
    body = planned["request"]["body"]
    assert "customerInternalNote" not in body["invoice"]
    assert [(item["name"], item["price"]) for item in body["invoicePosSave"]] == [("Mathe-Online", "30.00")] * 2
    assert fake.sent("POST") == []
    assert await _stored(db, family.payer) == []


def _remote() -> Database:
    """A database whose host is not local; the refusal comes before it would connect."""
    return Database.from_url("postgresql+asyncpg://synthetic@db.invalid/knotum")


@pytest.mark.parametrize(
    ("settings", "database"),
    [
        (_settings(hour_unit_id=None), None),
        (_settings(contact_person_id=None), None),
        (SevdeskSettings(_env_file=None, mode=IntegrationMode.FAKE), _remote),
    ],
    ids=["no hour unit", "no contact person", "the fake on a database not local"],
)
async def test_a_create_that_could_not_send_its_draft_or_must_not_store_it_is_refused_before_storing(
    api: AsyncClient,
    db: Database,
    fake: FakeSevdesk,
    family: Family,
    settings: SevdeskSettings,
    database: Callable[[], Database] | None,
):
    """`sevdesk_refused`, no row and no request: a missing setting would leave a `failed` row on every click, and the
    fake's drafts exist only in memory - on a database not local its charges would bill real lessons."""
    _use(fake, settings)
    if settings.mode is IntegrationMode.FAKE:
        app.dependency_overrides[get_part_ids] = lambda: {"Mathe": 9001}
    fingerprint = (await api.post("/invoices/preview", json={"lesson_ids": family.lesson_ids})).json()["fingerprint"]
    remote = database() if database is not None else None
    if remote is not None:
        app.dependency_overrides[get_database] = lambda: remote

    try:
        response = await _create(api, family.lesson_ids, fingerprint)
    finally:
        if remote is not None:
            await remote.dispose()

    assert (response.status_code, response.json()["code"]) == (502, "sevdesk_refused")
    assert fake.sent("POST") == []
    assert await _stored(db, family.payer) == []


async def test_the_fake_mode_creates_against_the_fake_client_and_sends_nothing(
    api: AsyncClient, db: Database, fake: FakeSevdesk, family: Family
):
    """`SEVDESK__MODE=fake`: the draft is saved and read back in-process; not one request reaches a transport."""
    _use(fake, SevdeskSettings(_env_file=None, mode=IntegrationMode.FAKE))
    app.dependency_overrides[get_part_ids] = lambda: {"Mathe": 9001}

    created = (await _create(api, family.lesson_ids)).json()

    assert (created["state"], created["sevdesk_total_cents"], created["drift"]) == ("created", 6000, False)
    assert fake.sent() == []
