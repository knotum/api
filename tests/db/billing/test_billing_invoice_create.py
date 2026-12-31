"""Creating an invoice draft on Postgres (billing spec, SF6-1; BIL-50): the pending row before the call, one call,
the outcome on proof, the read-back, the concurrency and the dry run; and the actions on a stored invoice (SF6-2;
BIL-51): reconcile, refresh, discard and mark-cancelled, each voiding only on proof; a top-up's create, reconcile and
drift on the same path (SFP-2a); a top-up's credit at issue, `accept-sevdesk-amount` and its void (SFP-2b; BIL-43).
Every name is synthetic.

The create opens its own sessions and commits, so it cannot run on the rolled-back ``session`` fixture: these tests
commit their data and remove it afterwards. sevDesk is a synthetic one behind ``httpx.MockTransport``
(``FakeSevdesk``), answering with SP-SD's recorded bodies (never edited; a test changes its copy).
"""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import delete, func, select, update

from app.api.v1.billing.params import get_billing_settings, get_sevdesk, get_sevdesk_account_id
from app.core.auth import AuthSettings, Scope, create_application_access_token
from app.core.auth.dependencies import get_auth_settings
from app.core.config import BillingSettings
from app.core.db import Database
from app.core.db.dependencies import get_database, get_db_session
from app.core.db.models import (
    Invoice,
    InvoiceKind,
    InvoiceState,
    Lesson,
    LessonCharge,
    LessonStatus,
    Party,
    PartyRelationType,
    PreferredMeetingTool,
    PrepaidAccount,
    PrepaidEntry,
    Rate,
    Subject,
    TopupPosition,
)
from app.core.logging import LogFormat, LoggingSettings, configure_logging
from app.integrations.config import IntegrationAccount, IntegrationMode
from app.integrations.errors import IntegrationRefusedError
from app.integrations.sevdesk.client import SevdeskClient
from app.integrations.sevdesk.config import SevdeskSettings
from app.integrations.sevdesk.fake import FAKE_ACCOUNT_ID, FAKE_PARTS
from app.integrations.sevdesk.invoices import InvoiceDraft, euros, hours
from app.integrations.sevdesk.models import SavedInvoice
from app.integrations.transport import DEFAULT_TIMEOUT_SECONDS
from app.main import app
from app.services.billing import invoice_actions, invoices, lessons, payers, prepaid
from app.services.billing.berlin import berlin_midnight
from app.services.billing.errors import InvoiceStateError
from app.services.billing.sevdesk import sevdesk_account_id, sevdesk_connect
from app.services.crm import persons, relations
from app.services.crm.inputs import StudentRoleData
from tests.db.billing.charge_support import CHARGING
from tests.db.billing.subject_support import link_parts
from tests.integrations.sevdesk.fake_sevdesk import ACCOUNT_ID, TOKEN, FakeSevdesk, page, recorded, recorded_object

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


type Sum = str | tuple[str, str]
"""A sum as sevDesk reports it: gross and net alike, as without VAT - or the gross sum and the net one below it."""


def _sums(amount: Sum) -> dict[str, str]:
    gross, net = (amount, amount) if isinstance(amount, str) else amount
    return {"sumNet": net, "sumGross": gross}


def _read_back(fake: FakeSevdesk, *, total: Sum, positions: Sequence[Sum]) -> None:
    """The read-back as recorded, with the invoice's sums and one position per sum given."""
    invoice = recorded("read-back-28")["response"]["body"]
    invoice["objects"][0] |= _sums(total)
    fake.on("GET", f"/Invoice/{SEVDESK_INVOICE}", httpx.Response(200, json=invoice))
    listing = recorded("read-back-29")["response"]["body"]
    position = listing["objects"][0]
    listing["objects"] = [
        {**position, "id": str(int(position["id"]) + n)} | _sums(amount) for n, amount in enumerate(positions)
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
    rate (3000 cents), their subject linked to its part in the trial and in the fake's account; afterwards everything
    is removed, charges and invoices first."""
    async with db.session() as setup:
        [subject_id] = await link_parts(setup, PART_IDS)
        await link_parts(setup, {"Mathe": FAKE_PARTS[0].id}, account_id=FAKE_ACCOUNT_ID)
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
                charging=CHARGING,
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
            await cleanup.execute(delete(Subject).where(Subject.id == subject_id))


@pytest.fixture
def fake() -> FakeSevdesk:
    """sevDesk with its parts and the recorded draft: saved and read back with the two lessons' 60.00 EUR."""
    fake = FakeSevdesk()
    fake.on("GET", "/Part", page(recorded("discovery-07")["response"]["body"]["objects"]))
    fake.on("POST", SAVE, _saved())
    _read_back(fake, total="60", positions=["30", "30"])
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
    app.dependency_overrides[get_sevdesk_account_id] = lambda: sevdesk_account_id(settings)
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
    assert (await api.get(f"/invoices/{created['id']}")).json().items() >= created.items()
    assert created in (await api.get("/invoices")).json()["items"]
    assert await _stored(db, family.payer) == [(InvoiceState.CREATED, 2, 2)]


@pytest.mark.parametrize(
    ("state", "sevdesk_id", "active", "logged"),
    [
        (InvoiceState.FAILED, None, 0, ("invoice_create_draft_unbound", "error")),
        (InvoiceState.CREATED, str(SEVDESK_INVOICE), 2, ("invoice_create_outcome_kept", "warning")),
    ],
    ids=["failed: the saved draft is bound to no row", "created with the saved draft"],
)
async def test_the_outcome_is_stored_only_on_a_row_still_pending(
    api: AsyncClient,
    db: Database,
    fake: FakeSevdesk,
    family: Family,
    state: InvoiceState,
    sevdesk_id: str | None,
    active: int,
    logged: tuple[str, str],
    restore_logging,
    capsys,
):
    """A reconcile that resolved the row during the call keeps its state; a draft sevDesk saved that the row does not
    hold is logged as an error, as nothing else names it."""
    configure_logging(LoggingSettings(format=LogFormat.JSON))

    async def save(request: httpx.Request) -> httpx.Response:
        async with db.session() as reconcile:
            await reconcile.execute(
                update(Invoice)
                .where(Invoice.payer_party_id == family.payer)
                .values(state=state, sevdesk_invoice_id=sevdesk_id)
            )
            if not active:
                await reconcile.execute(
                    update(LessonCharge)
                    .where(LessonCharge.student_party_id == family.student)
                    .values(voided_at=datetime.now(UTC), void_reason="failed")
                )
        return _saved()

    _answer_save(fake, save)
    capsys.readouterr()

    response = await _create(api, family.lesson_ids)

    assert (response.status_code, response.json()["state"], response.json()["sevdesk_invoice_id"]) == (
        201,
        state.value,
        sevdesk_id,
    )
    assert await _stored(db, family.payer) == [(state, 2, active)]
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    assert [(line["event"], line["level"]) for line in lines if line["event"] in OUTCOME_LOGS] == [logged]


OUTCOME_LOGS = {"invoice_create_draft_unbound", "invoice_create_outcome_kept"}


@pytest.fixture
def restore_logging() -> Iterator[None]:
    yield
    configure_logging(LoggingSettings())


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
    _read_back(fake, total="30", positions=["30"])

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


async def _outdated(api: AsyncClient, family: Family, _: FakeSevdesk) -> str:
    """A rate set after the preview: the fingerprint the request carries is the old one."""
    fingerprint = (await api.post("/invoices/preview", json={"lesson_ids": family.lesson_ids})).json()["fingerprint"]
    response = await api.put(f"/students/{family.student}/rates/2000-01-01", json={"cents_per_hour": 3200})
    assert response.status_code == 200, response.text
    return fingerprint


async def _blocked(api: AsyncClient, family: Family, _: FakeSevdesk) -> str:
    """Goodwill on a lesson after the preview."""
    fingerprint = (await api.post("/invoices/preview", json={"lesson_ids": family.lesson_ids})).json()["fingerprint"]
    assert (await api.patch(f"/lessons/{family.lesson_ids[0]}", json={"billable": False})).status_code == 200
    return fingerprint


async def _relinked(api: AsyncClient, family: Family, fake: FakeSevdesk) -> str:
    """The subject linked to another part after the preview, one of the same name: the id alone tells them apart."""
    fingerprint = (await api.post("/invoices/preview", json={"lesson_ids": family.lesson_ids})).json()["fingerprint"]
    [subject] = (await api.get("/subject-parts")).json()["items"]
    parts = recorded("discovery-07")["response"]["body"]["objects"]
    [name] = [part["name"] for part in parts if part["id"] == subject["part_id"]]
    fake.on("GET", "/Part", page([{**part, "name": name} if part["id"] == "58956697" else part for part in parts]))
    body = {"part_id": "58956697", "expected_part_id": subject["part_id"]}
    response = await api.put(f"/subject-parts/{subject['subject_id']}", json=body)
    assert response.status_code == 200, response.text
    return fingerprint


@pytest.mark.parametrize(
    ("change", "status", "code"),
    [
        (_outdated, 409, "preview_outdated"),
        (_relinked, 409, "preview_outdated"),
        (_blocked, 422, "invoice_blocked"),
    ],
    ids=["outdated", "relinked", "blocked"],
)
async def test_an_outdated_or_blocked_preview_stores_nothing_and_sends_nothing(
    api: AsyncClient,
    db: Database,
    fake: FakeSevdesk,
    family: Family,
    change: Callable[[AsyncClient, Family, FakeSevdesk], Awaitable[str]],
    status: int,
    code: str,
):
    fingerprint = await change(api, family, fake)

    response = await _create(api, family.lesson_ids, fingerprint)

    assert (response.status_code, response.json()["code"]) == (status, code)
    assert fake.sent("POST") == []
    assert await _stored(db, family.payer) == []


@pytest.mark.parametrize(
    ("total", "positions", "drift"),
    [
        ("60", ["30", "30"], False),
        ("60.01", ["30", "30.01"], True),
        ("60", ["30", "29.99"], True),
        ("60.01", ["30", "30"], True),
        (("71.40", "60"), ["30", "30"], True),
        (("60", "50.42"), ["30", "30"], True),
        ("60", [("35.70", "30"), ("35.70", "30")], True),
        ("60", ["60"], True),
        ("60", ["30", "30", "0"], True),
        (None, [], True),
    ],
    ids=[
        "equal",
        "sumGross and positions differ from the total",
        "positions differ from the total and sumGross",
        "sumGross differs from the positions and the total",
        "VAT on the invoice: its net sum alone is the total",
        "the tax changed: its gross sum alone is the total",
        "VAT on the positions: their net sum alone is the total",
        "a position fewer, the sums equal",
        "a position of 0 more, the sums equal",
        "read fails",
    ],
)
async def test_the_read_back_sum_equals_the_local_total_to_the_cent_or_sets_drift(
    api: AsyncClient,
    fake: FakeSevdesk,
    family: Family,
    total: Sum | None,
    positions: list[Sum],
    drift: bool,
):
    """Money rule 10 (S19): a difference of one cent, another number of positions than the two submitted, or a
    read-back that fails flags the draft; it stays `created`. The number alone shows a position of 0 cents lost. The
    gross sums and the invoice's net one must equal the total, and the draft keeps the gross one read (#493)."""
    if total is None:
        fake.on("GET", f"/Invoice/{SEVDESK_INVOICE}", httpx.ConnectError("synthetic: the read failed"))
    else:
        _read_back(fake, total=total, positions=positions)

    created = (await _create(api, family.lesson_ids)).json()

    gross = None if total is None else int(Decimal(_sums(total)["sumGross"]) * 100)
    assert (created["state"], created["drift"], created["sevdesk_total_cents"]) == ("created", drift, gross)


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

    created = (await _create(api, family.lesson_ids)).json()

    assert (created["state"], created["sevdesk_total_cents"], created["drift"]) == ("created", 6000, False)
    assert fake.sent() == []


# --- SF6-2: reconcile, refresh, discard, mark-cancelled (BIL-51) ---

CONTACT = "1234567"
"""The family's sevDesk contact, frozen on its invoices; `_relink` links the payer to another one."""
type Sent = list[tuple[str, str, str]]
"""An invoice's positions as sent: quantity, price and description of each active charge."""
type Setup = Callable[[FakeSevdesk, Sent], None]
CREATE_WINDOW = timedelta(seconds=4 * DEFAULT_TIMEOUT_SECONDS + 60)
"""A create's four sevDesk calls - the parts read, `saveInvoice`, the read-back's invoice and positions - each at the
transport's timeout, plus one minute."""
UNKNOWN_WINDOW = timedelta(minutes=15)
"""How long an `unknown` invoice waits for a draft sevDesk may still be saving."""
AGED = UNKNOWN_WINDOW + timedelta(minutes=1)
"""How long before a reconcile `_unknown` stores its invoice: past both windows."""


def _draft(sevdesk_id: int, total: Sum = "60", minutes_before: int = 0, **fields: Any) -> dict[str, Any]:
    """An invoice of the frozen contact as sevDesk lists it (`deleted-read-187`), created ``minutes_before`` the
    invoice row `_unknown` stores."""
    created = (datetime.now(UTC) - AGED - timedelta(minutes=minutes_before)).isoformat()
    contact = {"id": CONTACT, "objectName": "Contact"}
    listed = recorded_object("deleted-read-187", 139163762)
    return {**listed, "id": str(sevdesk_id), "contact": contact, "create": created} | _sums(total) | fields


def _cancellation(sevdesk_id: int, origin: int, total: Sum) -> dict[str, Any]:
    return _draft(sevdesk_id, total, invoiceType="SR", status="1000", origin={"id": origin, "objectName": "Invoice"})


def _listed(fake: FakeSevdesk, *invoices: dict[str, Any], total: int | None = None) -> None:
    fake.on("GET", "/Invoice", page(invoices, total))


def _positions(fake: FakeSevdesk, sevdesk_id: int, positions: Sent, vat: str = "0") -> None:
    """The draft's positions as `read-back-29` shows one, each with its quantity, price, sums and description; ``vat``
    is the rate its gross sum adds to its net one."""
    position = recorded("read-back-29")["response"]["body"]["objects"][0]
    reference = {"id": str(sevdesk_id), "objectName": "Invoice"}
    listing = [
        {**position, "id": str(sevdesk_id * 10 + n), "invoice": reference, "quantity": q, "price": p, "text": text}
        | _sums((str(Decimal(q) * Decimal(p) * (1 + Decimal(vat))), str(Decimal(q) * Decimal(p))))
        for n, (q, p, text) in enumerate(positions)
    ]
    fake.on("GET", f"/Invoice/{sevdesk_id}/getPositions", httpx.Response(200, json={"objects": listing}))


async def _sent(db: Database, invoice_id: str) -> Sent:
    async with db.session(write=False) as session:
        charges = await session.execute(
            select(LessonCharge.minutes, LessonCharge.rate_cents_per_hour, LessonCharge.description).where(
                LessonCharge.invoice_id == uuid.UUID(invoice_id)
            )
        )
        return [(str(hours(minutes)), euros(rate), description) for minutes, rate, description in charges]


async def _unknown(api: AsyncClient, db: Database, fake: FakeSevdesk, lesson_ids: list[str]) -> str:
    """An `unknown` invoice, stored `AGED` ago."""
    fake.on("POST", SAVE, httpx.Response(500, json={"error": {"message": "synthetic"}}))
    created = (await _create(api, lesson_ids)).json()
    assert created["state"] == "unknown"
    await _set(db, created["id"], created_at=func.now() - AGED)
    return created["id"]


async def _set(db: Database, invoice_id: str, **values: Any) -> None:
    async with db.session() as session:
        await session.execute(update(Invoice).where(Invoice.id == uuid.UUID(invoice_id)).values(**values))


async def _relink(db: Database, family: Family) -> None:
    """The payer's contact changes after the create: reconcile and mark-cancelled still read the frozen one."""
    async with db.session() as session:
        await payers.unlink_sevdesk_contact(session, family.payer)
        await payers.link_sevdesk_contact(session, family.payer, "7654321")


def _listing_contact(fake: FakeSevdesk) -> str:
    [*_, listing] = [request for request in fake.requests if request.url.path.endswith("/Invoice")]
    return listing.url.params["contact[id]"]


def _edited(sent: Sent) -> Sent:
    """The first position's description changed: another lesson day."""
    return [(sent[0][0], sent[0][1], "Montag, 3. November 2025 / 14:00 – 15:00"), *sent[1:]]


def _drafts(*drafts: tuple[int, Sum, int], total: int | None = None, **positions: Callable[[Sent], Sent]) -> Setup:
    """A listing of drafts - id, sums, minutes before the invoice row sevDesk created it - built when the test runs, and
    the positions of the ones named (``d901=list``: as sent)."""

    def setup(fake: FakeSevdesk, sent: Sent) -> None:
        _listed(fake, *(_draft(*draft) for draft in drafts), _cancellation(909, 900, "-60"), total=total)
        for name, edit in positions.items():
            _positions(fake, int(name[1:]), edit(sent))

    return setup


def _unreadable(fake: FakeSevdesk, sent: Sent) -> None:
    fake.on("GET", "/Invoice", httpx.ConnectError("synthetic: the read failed"))


@pytest.mark.parametrize(
    ("setup", "status", "state", "active", "sevdesk_id", "candidates"),
    [
        (_drafts((901, "60", 0), d901=list), 200, "created", 2, "901", []),
        (_drafts((901, ("60", "50.42"), 0), d901=list), 200, "unknown", 2, None, [("901", 6000)]),
        (_drafts((901, ("71.40", "60"), 0), d901=list), 200, "unknown", 2, None, [("901", 7140)]),
        (
            _drafts((901, "60", 0), (902, "60", 0), (903, "45", 0), d901=list, d902=_edited),
            200,
            "created",
            2,
            "901",
            [],
        ),
        (_drafts((901, "60", 4), d901=list), 200, "created", 2, "901", []),
        (_drafts((901, "60", 6), d901=list), 200, "failed", 0, None, []),
        (
            _drafts((901, "60", 0), (902, "60", 0), d901=list, d902=list),
            200,
            "unknown",
            2,
            None,
            [("901", 6000), ("902", 6000)],
        ),
        (_drafts((901, "60", 0), d901=_edited), 200, "unknown", 2, None, [("901", 6000)]),
        (_drafts((901, "60", 0), total=3, d901=list), 502, "unknown", 2, None, None),
        (_unreadable, 502, "unknown", 2, None, None),
    ],
    ids=[
        "one match",
        "a candidate whose gross sum alone is the total",
        "a candidate whose net sum alone is the total",
        "one match among candidates that differ",
        "one match sevDesk created four minutes before the row",
        "no candidate: a draft six minutes older and a cancellation",
        "several matches",
        "a candidate that differs",
        "an incomplete listing",
        "a failed read",
    ],
)
async def test_a_reconcile_binds_exactly_one_matching_draft_and_fails_only_on_a_complete_listing_without_one(
    api: AsyncClient,
    db: Database,
    fake: FakeSevdesk,
    family: Family,
    setup: Setup,
    status: int,
    state: str,
    active: int,
    sevdesk_id: str | None,
    candidates: list[tuple[str, int]] | None,
):
    """S20, money rule 8: a draft matches by its gross and net sums (#493) and its positions' quantity, price and
    description; only a whole listing of the contact frozen on the invoice - not the payer's contact now - proves that
    none exists. An invoice left undecided answers every candidate with its gross sum (SF6-4)."""
    invoice = await _unknown(api, db, fake, family.lesson_ids)
    setup(fake, await _sent(db, invoice))
    await _relink(db, family)

    response = await api.post(f"/invoices/{invoice}/reconcile")

    assert response.status_code == status, response.text
    assert _listing_contact(fake) == CONTACT
    assert await _stored(db, family.payer) == [(InvoiceState(state), 2, active)]
    stored = (await api.get(f"/invoices/{invoice}")).json()
    assert (stored["sevdesk_invoice_id"], stored["sevdesk_total_cents"]) == (sevdesk_id, 6000 if sevdesk_id else None)
    answered = response.json().get("candidates")
    seen = (
        None if answered is None else [(item["sevdesk_invoice_id"], item["sevdesk_total_cents"]) for item in answered]
    )
    assert seen == candidates


async def test_two_unknown_invoices_of_one_contact_each_bind_their_own_draft_by_its_descriptions(
    api: AsyncClient, db: Database, fake: FakeSevdesk, family: Family
):
    """Equal quantities and prices, different lesson days: a draft one invoice holds is no candidate for the other."""
    first, second = [await _unknown(api, db, fake, [lesson]) for lesson in family.lesson_ids]
    _listed(fake, _draft(901, "30"), _draft(902, "30"))
    _positions(fake, 901, await _sent(db, second))
    _positions(fake, 902, await _sent(db, first))

    bound = [(await api.post(f"/invoices/{invoice}/reconcile")).json() for invoice in (first, second)]

    assert [(item["invoice"]["state"], item["invoice"]["sevdesk_invoice_id"]) for item in bound] == [
        ("created", "902"),
        ("created", "901"),
    ]


async def test_a_draft_another_invoice_holds_is_no_candidate(
    api: AsyncClient, db: Database, fake: FakeSevdesk, family: Family
):
    """The only draft that matches is named by another invoice row: none is left, and the invoice fails."""
    held, invoice = [await _unknown(api, db, fake, [lesson]) for lesson in family.lesson_ids]
    await _set(db, held, state=InvoiceState.CREATED, sevdesk_invoice_id="901")
    _listed(fake, _draft(901, "30"))
    _positions(fake, 901, await _sent(db, invoice))

    response = await api.post(f"/invoices/{invoice}/reconcile")

    assert (response.status_code, response.json()["invoice"]["state"]) == (200, "failed")


@pytest.mark.parametrize(
    ("stored", "age", "status", "state"),
    [
        (InvoiceState.PENDING, timedelta(0), 409, InvoiceState.PENDING),
        (InvoiceState.PENDING, CREATE_WINDOW - timedelta(seconds=10), 409, InvoiceState.PENDING),
        (InvoiceState.PENDING, CREATE_WINDOW + timedelta(seconds=10), 200, InvoiceState.FAILED),
        (InvoiceState.UNKNOWN, UNKNOWN_WINDOW - timedelta(seconds=10), 409, InvoiceState.UNKNOWN),
        (InvoiceState.UNKNOWN, UNKNOWN_WINDOW + timedelta(seconds=10), 200, InvoiceState.FAILED),
    ],
    ids=[
        "pending just stored",
        "pending inside the create's calls",
        "pending after them",
        "unknown inside 15 minutes",
        "unknown after them",
    ],
)
async def test_an_invoice_is_reconciled_only_once_its_create_can_no_longer_wait_for_sevdesk(
    api: AsyncClient,
    db: Database,
    fake: FakeSevdesk,
    family: Family,
    stored: InvoiceState,
    age: timedelta,
    status: int,
    state: InvoiceState,
):
    """Inside its window a reconcile that finds no draft could fail an invoice whose draft sevDesk is still saving:
    `CREATE_WINDOW` for a `pending` one, `UNKNOWN_WINDOW` for one whose create gave up. A refusal reads nothing."""
    invoice = await _unknown(api, db, fake, family.lesson_ids)
    await _set(db, invoice, state=stored, created_at=func.now() - age)
    _listed(fake)
    asked = len(fake.requests)

    response = await api.post(f"/invoices/{invoice}/reconcile")

    code = "invoice_reconcile_too_early" if status == 409 else None
    assert (response.status_code, response.json().get("code")) == (status, code)
    assert await _stored(db, family.payer) == [(state, 2, 0 if state is InvoiceState.FAILED else 2)]
    assert ("GET /Invoice" in fake.sent()[asked:]) == (status == 200)


def _reads(
    status: str = "100", total: Sum = "60", edit: Callable[[Sent], Sent] = list, vat: str = "0", **fields: Any
) -> Setup:
    """sevDesk's draft read (`read-back-28`) and its positions, as sent unless ``edit`` changes them, at the rate
    ``vat``."""

    def setup(fake: FakeSevdesk, sent: Sent) -> None:
        invoice = recorded("read-back-28")["response"]["body"]
        invoice["objects"][0] |= {"status": status} | _sums(total) | fields
        fake.on("GET", f"/Invoice/{SEVDESK_INVOICE}", httpx.Response(200, json=invoice))
        _positions(fake, SEVDESK_INVOICE, edit(sent), vat)

    return setup


def _answer(answer: httpx.Response | Exception) -> Setup:
    return lambda fake, sent: fake.on("GET", f"/Invoice/{SEVDESK_INVOICE}", answer)


@pytest.mark.parametrize(
    ("setup", "status", "state", "differences"),
    [
        (_reads(), 200, "created", []),
        (_reads(status="200"), 200, "issued", []),
        (_reads(total="60.01"), 200, "created", ["sum"]),
        (_reads(total=("71.40", "60")), 200, "created", ["sum"]),
        (_reads(total=("60", "50.42")), 200, "created", ["sum"]),
        (_reads(sumNet=None), 200, "created", ["sum"]),
        (_reads(vat="0.19"), 200, "created", ["sum"]),
        (
            _reads(total="60.25", edit=lambda sent: [*sent, ("0.25", "1.00", "added")]),
            200,
            "created",
            ["sum", "positions"],
        ),
        (_reads(edit=_edited), 200, "created", ["positions"]),
        (_answer(httpx.Response(404, json={"error": {"message": "synthetic"}})), 200, "created", None),
        (_answer(httpx.Response(401, json={"message": "synthetic"})), 502, "created", None),
        (_answer(httpx.Response(500, json={"error": {"message": "synthetic"}})), 502, "created", None),
        (_reads(status="200", sumGross=None), 502, "created", None),
        (_reads(status="200", timeToPay="vierzehn"), 502, "created", None),
    ],
    ids=[
        "as sent",
        "issued",
        "the sum differs",
        "VAT on the invoice: its net sum alone is the total",
        "the tax changed: its gross sum alone is the total",
        "no net sum",
        "VAT on the positions: their net sum alone is the total",
        "a position added",
        "a description edited",
        "404",
        "401",
        "5xx",
        "no gross sum",
        "a payment term that is no number",
    ],
)
async def test_a_refresh_stores_what_sevdesk_reports_names_each_difference_and_never_changes_a_charge(
    api: AsyncClient,
    db: Database,
    fake: FakeSevdesk,
    family: Family,
    setup: Setup,
    status: int,
    state: str,
    differences: list[str] | None,
):
    """S16, PD7: `drift` is set exactly when a sum, gross or net, or the positions differ from what was sent; a read
    that fails or does not parse - its payment state included - stores nothing; a `404` stores only `sevdesk_missing`
    (SF6-5)."""
    invoice = (await _create(api, family.lesson_ids)).json()["id"]
    setup(fake, await _sent(db, invoice))

    response = await api.post(f"/invoices/{invoice}/refresh")

    assert response.status_code == status, response.text
    if differences is not None:
        assert (response.json()["differences"], response.json()["invoice"]["drift"]) == (differences, bool(differences))
    assert await _stored(db, family.payer) == [(InvoiceState(state), 2, 2)]
    read = (await _read(db, invoice, date(2026, 11, 20))).invoice
    stored = status == 200 and differences is not None
    paid = (0, date(2026, 11, 25)) if stored else (None, None)
    if stored:
        assert read.sevdesk_total_cents == read.sevdesk_gross_cents
    assert (read.sevdesk_paid_cents, read.due_on, read.sevdesk_missing) == (*paid, status == 200 and not stored)


async def _read(db: Database, invoice_id: str, day: date) -> invoices.InvoiceRead:
    """The invoice as its responses show it at noon of the Berlin ``day``."""
    async with db.session(write=False) as session:
        return await invoices.get_invoice(
            session, uuid.UUID(invoice_id), now=berlin_midnight(day) + timedelta(hours=12)
        )


def _recorded(name: str, **fields: Any) -> dict[str, Any]:
    """An invoice SP-SD recorded, as a copy under the created draft's id; ``fields`` derive another case from it."""
    return recorded_object(name) | {"id": str(SEVDESK_INVOICE), **fields}


_DUE = date(2026, 11, 25)
"""The due day of ``read-back-158`` and ``-195``: 11 November plus 14 days."""
_158_IN_UTC = "2026-11-10T23:00:00+00:00"
"""``read-back-158``'s invoice date, the Berlin midnight of 11 November, written in UTC: still the 11th in Berlin."""


@pytest.mark.parametrize(
    ("read", "state", "day", "shown", "paid", "open_cents", "due"),
    [
        (_recorded("read-back-28"), None, date(2026, 11, 20), "draft", 0, None, date(2026, 11, 25)),
        (_recorded("read-back-28", paidAmount=None), None, date(2026, 11, 20), "draft", None, None, None),
        (_recorded("read-back-158"), None, date(2026, 11, 25), "open", 0, 4500, date(2026, 11, 25)),
        (_recorded("read-back-158"), None, date(2026, 11, 26), "overdue", 0, 4500, date(2026, 11, 25)),
        (_recorded("read-back-158", timeToPay="7"), None, date(2026, 11, 20), "overdue", 0, 4500, date(2026, 11, 18)),
        (
            _recorded("read-back-158", invoiceDate=_158_IN_UTC),
            None,
            date(2026, 11, 25),
            "open",
            0,
            4500,
            date(2026, 11, 25),
        ),
        (_recorded("read-back-195"), None, date(2026, 11, 25), "partly_paid", 2000, 2500, date(2026, 11, 25)),
        (_recorded("read-back-195"), None, date(2026, 11, 26), "overdue", 2000, 2500, date(2026, 11, 25)),
        (_recorded("read-back-158", paidAmount=45), None, date(2026, 11, 26), "open", 4500, 0, date(2026, 11, 25)),
        (_recorded("read-back-195", paidAmount=45), None, date(2026, 11, 26), "partly_paid", 4500, 0, _DUE),
        (_recorded("read-back-158", paidAmount="45.01"), None, _DUE, "needs_check", 4501, None, _DUE),
        (_recorded("read-back-195", paidAmount=46), None, date(2026, 11, 26), "needs_check", 4600, None, _DUE),
        (_recorded("read-back-163"), None, date(2026, 11, 26), "paid", 9750, 0, date(2026, 11, 25)),
        (_recorded("read-back-163", paidAmount=90), None, date(2026, 11, 26), "paid", 9000, 0, date(2026, 11, 25)),
        (_recorded("read-back-168"), None, date(2026, 11, 26), "needs_check", 0, None, date(2026, 11, 25)),
        (
            _recorded("read-back-158", status="500"),
            None,
            date(2026, 11, 20),
            "needs_check",
            0,
            None,
            date(2026, 11, 25),
        ),
        *(
            (_recorded("read-back-158"), stored, date(2026, 11, 26), stored.value, 0, None, date(2026, 11, 25))
            for stored in (
                InvoiceState.PENDING,
                InvoiceState.UNKNOWN,
                InvoiceState.FAILED,
                InvoiceState.CANCELLED,
                InvoiceState.DISCARDED,
            )
        ),
    ],
    ids=[
        "draft",
        "a draft without a paid amount",
        "open on its due day",
        "overdue the day after",
        "a payment term of 7 days",
        "an invoice date in UTC",
        "partly paid",
        "overdue wins over partly paid",
        "past its due day with nothing owed",
        "partly paid with nothing owed",
        "overpaid by a cent",
        "overpaid, status 750, past its due day",
        "paid",
        "paid with less than the gross sum",
        "a cancelled original: 1000 with nothing paid",
        "a status the table does not name",
        "pending",
        "unknown",
        "failed",
        "cancelled",
        "discarded",
    ],
)
async def test_a_refresh_stores_the_payment_state_and_the_display_state_follows_its_table(
    api: AsyncClient,
    db: Database,
    fake: FakeSevdesk,
    family: Family,
    read: dict[str, Any],
    state: InvoiceState | None,
    day: date,
    shown: str,
    paid: int | None,
    open_cents: int | None,
    due: date | None,
):
    """BIL-31, "Payment state": SP-SD's recorded invoices, each a row of the table; `due_on` is the Berlin invoice day
    plus `timeToPay`, plus 14 days while it reads `null` (every recorded issued invoice); overdue means a due day before
    the Berlin day and something owed; more paid than the gross sum needs a check and has no open amount; a draft
    without a paid amount stores no payment state."""
    invoice = (await _create(api, family.lesson_ids)).json()["id"]
    fake.on("GET", f"/Invoice/{SEVDESK_INVOICE}", httpx.Response(200, json={"objects": [read]}))
    _positions(fake, SEVDESK_INVOICE, await _sent(db, invoice))

    response = await api.post(f"/invoices/{invoice}/refresh")
    if state is not None:
        await _set(db, invoice, state=state)

    assert (response.status_code, response.json()["invoice"]["paid_cents"]) == (200, paid), response.text
    stored = await _read(db, invoice, day)
    assert (stored.display_state, stored.open_cents, stored.invoice.due_on) == (shown, open_cents, due)
    assert await _stored(db, family.payer) == [(state or InvoiceState(response.json()["invoice"]["state"]), 2, 2)]


@pytest.mark.parametrize(
    ("answer", "status", "state", "active"),
    [
        (httpx.Response(404, json={"error": {"message": "synthetic"}}), 200, "discarded", 0),
        (None, 409, "created", 2),
        (httpx.Response(200, json={"objects": []}), 502, "created", 2),
        (httpx.ConnectError("synthetic: the read failed"), 502, "created", 2),
    ],
    ids=["404", "the draft still exists", "an empty answer", "a failed read"],
)
async def test_a_discard_voids_the_charges_only_after_sevdesk_answered_404(
    api: AsyncClient,
    db: Database,
    fake: FakeSevdesk,
    family: Family,
    answer: httpx.Response | Exception | None,
    status: int,
    state: str,
    active: int,
):
    """S25, Q17, money rule 13: sevDesk is read first, and only its own "not found" proves the draft gone."""
    invoice = (await _create(api, family.lesson_ids)).json()["id"]
    if answer is not None:
        fake.on("GET", f"/Invoice/{SEVDESK_INVOICE}", answer)

    response = await api.post(f"/invoices/{invoice}/discard")

    assert response.status_code == status, response.text
    assert await _stored(db, family.payer) == [(InvoiceState(state), 2, active)]


async def _issued(api: AsyncClient, db: Database, family: Family) -> str:
    invoice = (await _create(api, family.lesson_ids)).json()["id"]
    await _set(db, invoice, state=InvoiceState.ISSUED)
    return invoice


async def test_no_action_but_mark_cancelled_changes_an_issued_invoices_charges_or_snapshot(
    api: AsyncClient, db: Database, fake: FakeSevdesk, family: Family
):
    """Money rule 4: a discard is `invoice_state` whatever sevDesk says, a reconcile too; a refresh only flags."""
    invoice = await _issued(api, db, family)
    before = (await api.get(f"/invoices/{invoice}")).json()
    fake.on("GET", f"/Invoice/{SEVDESK_INVOICE}", httpx.Response(404, json={"error": {"message": "synthetic"}}))
    answers = [(await api.post(f"/invoices/{invoice}/{action}")).status_code for action in ("discard", "reconcile")]
    _reads(status="1000", total="45", edit=lambda sent: sent[:1])(fake, await _sent(db, invoice))

    refreshed = (await api.post(f"/invoices/{invoice}/refresh")).json()["invoice"]

    assert answers == [409, 409]
    snapshot = ["state", "total_cents", "invoice_date", "delivery_from", "delivery_until", "payer_id"]
    assert [refreshed[key] for key in snapshot] == [before[key] for key in snapshot]
    assert (refreshed["drift"], refreshed["sevdesk_total_cents"]) == (True, 4500)
    assert await _stored(db, family.payer) == [(InvoiceState.ISSUED, 2, 2)]


@pytest.mark.parametrize(
    ("cancellations", "total", "status", "state", "active"),
    [
        ([_cancellation(902, SEVDESK_INVOICE, "-60")], None, 200, "cancelled", 0),
        ([_cancellation(902, SEVDESK_INVOICE, "-50.42")], None, 409, "issued", 2),
        ([_cancellation(902, SEVDESK_INVOICE, "-30")], None, 409, "issued", 2),
        ([], None, 409, "issued", 2),
        (
            [_cancellation(902, SEVDESK_INVOICE, "-60"), _cancellation(903, SEVDESK_INVOICE, "-30")],
            None,
            409,
            "issued",
            2,
        ),
        ([_cancellation(902, 999, "-60")], None, 409, "issued", 2),
        ([_cancellation(902, SEVDESK_INVOICE, "-60")], 3, 502, "issued", 2),
    ],
    ids=[
        "one exact SR",
        "an SR that negates the net sum alone",
        "a partial SR",
        "no SR",
        "an exact SR beside a partial one",
        "another's SR",
        "incomplete",
    ],
)
async def test_mark_cancelled_voids_only_on_one_cancellation_that_negates_the_invoice_exactly(
    api: AsyncClient,
    db: Database,
    fake: FakeSevdesk,
    family: Family,
    cancellations: list[dict[str, Any]],
    total: int | None,
    status: int,
    state: str,
    active: int,
):
    """S17, Q12: the frozen contact's whole list, read after relinking the payer; the original's status 1000 proves
    nothing. The gross sums alone decide (#493): the original's net sum is below its gross one, and the exact SR's net
    sum does not negate it."""
    invoice = await _issued(api, db, family)
    _listed(fake, _draft(SEVDESK_INVOICE, ("60", "50.42"), status="1000"), *cancellations, total=total)
    await _relink(db, family)

    response = await api.post(f"/invoices/{invoice}/mark-cancelled")

    assert response.status_code == status, response.text
    assert _listing_contact(fake) == CONTACT
    assert await _stored(db, family.payer) == [(InvoiceState(state), 2, active)]


# --- SFP-2a: a top-up's create, reconcile and drift (BIL-50, BIL-51) ---


@pytest.fixture
async def account(db: Database, family: Family, fake: FakeSevdesk) -> AsyncIterator[uuid.UUID]:
    """The family's payer's committed credit account, and sevDesk's read-back of a top-up: 60.00 EUR on the one position
    `_topup` sends. Afterwards the account's top-ups and the account are removed."""
    _read_back(fake, total="60", positions=["60"])
    async with db.session() as setup:
        opened = PrepaidAccount(payer_party_id=family.payer, opened_on=date(2026, 1, 1))
        setup.add(opened)
        await setup.flush()
        account_id = opened.id
    try:
        yield account_id
    finally:
        async with db.session() as cleanup:
            topups = select(Invoice.id).where(Invoice.prepaid_account_id == account_id)
            await cleanup.execute(delete(PrepaidEntry).where(PrepaidEntry.prepaid_account_id == account_id))
            await cleanup.execute(delete(TopupPosition).where(TopupPosition.invoice_id.in_(topups)))
            await cleanup.execute(delete(Invoice).where(Invoice.prepaid_account_id == account_id))
            await cleanup.execute(delete(PrepaidAccount).where(PrepaidAccount.id == account_id))


async def _topup(api: AsyncClient, account: uuid.UUID, student: uuid.UUID) -> httpx.Response:
    """Two hours of Mathe for ``student`` at the default rate: one position of 6000 cents, as ``account`` has the fake
    read back."""
    body = {"positions": [{"student_id": str(student), "subject": "Mathe", "minutes": 120}]}
    preview = (await api.post(f"/prepaid-accounts/{account}/topups/preview", json=body)).json()
    return await api.post(f"/prepaid-accounts/{account}/topups", json={**body, "fingerprint": preview["fingerprint"]})


async def _topups(db: Database, account: uuid.UUID) -> list[tuple[InvoiceState, int]]:
    """Each top-up of the account: its state and its positions."""
    async with db.session(write=False) as session:
        rows = await session.execute(
            select(Invoice.state, func.count(TopupPosition.id))
            .outerjoin(TopupPosition, TopupPosition.invoice_id == Invoice.id)
            .where(Invoice.prepaid_account_id == account)
            .group_by(Invoice.id)
        )
        return [(state, count) for state, count in rows]


async def _sent_topup(db: Database, invoice_id: str) -> Sent:
    async with db.session(write=False) as session:
        rows = await session.execute(
            select(TopupPosition.minutes, TopupPosition.rate_cents_per_hour, TopupPosition.description).where(
                TopupPosition.invoice_id == uuid.UUID(invoice_id)
            )
        )
        return [(str(hours(minutes)), euros(rate), description) for minutes, rate, description in rows]


async def test_a_topup_draft_commits_its_positions_before_the_call_and_changes_no_balance(
    api: AsyncClient, db: Database, fake: FakeSevdesk, family: Family, account: uuid.UUID
):
    """Money rule 8 on SFP-2a's path: a second session reads the pending top-up with its position inside the mocked
    call. A draft carries no credit (SFP-2b), so the balance stays. The answer, the detail and the list's `kind` show
    a top-up: its account, its minutes, no lesson."""
    seen = []

    async def save(request: httpx.Request) -> httpx.Response:
        seen.extend(await _topups(db, account))
        return _saved()

    _answer_save(fake, save)
    before = (await api.get(f"/prepaid-accounts/{account}")).json()["balance_cents"]

    response = await _topup(api, account, family.student)

    assert seen == [(InvoiceState.PENDING, 1)]
    assert response.status_code == 201, response.text
    created = response.json()
    assert (created["kind"], created["prepaid_account_id"], created["topup_minutes"], created["lesson_count"]) == (
        "topup",
        str(account),
        120,
        0,
    )
    assert created["hours_total"] == "2"
    assert (created["state"], created["total_cents"], created["sevdesk_total_cents"]) == ("created", 6000, 6000)
    assert created["drift"] is False
    assert response.headers["location"] == f"/api/v1/billing/invoices/{created['id']}"
    positions = (await api.get(f"/invoices/{created['id']}")).json()["positions"]
    assert [(p["lesson_id"], p["student_id"], p["starts_at"], p["minutes"], p["amount_cents"]) for p in positions] == [
        (None, str(family.student), None, 120, 6000)
    ]
    listed = {
        kind: [
            item["id"]
            for item in (await api.get("/invoices", params={"kind": kind, "payer_id": str(family.payer)})).json()[
                "items"
            ]
        ]
        for kind in ("topup", "lessons")
    }
    assert listed == {"topup": [created["id"]], "lessons": []}
    assert (await api.get(f"/prepaid-accounts/{account}")).json()["balance_cents"] == before
    assert await _topups(db, account) == [(InvoiceState.CREATED, 1)]


async def _earlier_topups(
    db: Database, family: Family, account: uuid.UUID, *, ahead: bool
) -> list[tuple[InvoiceState, int]]:
    """A created top-up of the account and a discarded one after it - ``ahead`` of the database's clock, as after a
    clock step back -; return them as `_topups` reads them."""
    async with db.session() as setup:
        for state, day in [(InvoiceState.CREATED, 1), (InvoiceState.DISCARDED, 2)]:
            created_at = datetime(2026, 10, day, tzinfo=UTC)
            if ahead and state is InvoiceState.DISCARDED:
                created_at = datetime.now(UTC) + timedelta(days=1)
            invoice = Invoice(
                payer_party_id=family.payer,
                kind=InvoiceKind.TOPUP,
                prepaid_account_id=account,
                state=state,
                sevdesk_contact_id="21",
                invoice_date=date(2026, 10, day),
                delivery_from=date(2026, 10, day),
                head_text="Synthetic head",
                foot_text="Synthetic foot",
                total_cents=6000,
                principal_type="application",
                principal_id="operator",
                created_at=created_at,
            )
            setup.add(invoice)
            await setup.flush()
            setup.add(
                TopupPosition(
                    invoice_id=invoice.id,
                    student_party_id=family.student,
                    subject="Mathe",
                    part_name="Synthetic part",
                    minutes=120,
                    rate_cents_per_hour=3000,
                    amount_cents=6000,
                    description="Synthetic",
                )
            )
    return [(InvoiceState.CREATED, 1), (InvoiceState.DISCARDED, 1)]


@pytest.mark.parametrize(
    ("at_once", "earlier"),
    [(False, None), (True, None), (False, "past"), (False, "ahead"), (False, "rejected")],
    ids=[
        "one after the other",
        "at once",
        "after a created and a discarded top-up",
        "after a top-up dated ahead of the clock",
        "after sevDesk rejected the first create",
    ],
)
async def test_one_topup_preview_creates_one_draft_and_a_second_create_is_preview_outdated_before_any_call(
    api: AsyncClient,
    db: Database,
    fake: FakeSevdesk,
    family: Family,
    account: uuid.UUID,
    at_once: bool,
    earlier: str | None,
):
    """Money rule 8, as `uq_lesson_charge_active` keeps it for lessons (BIL-50): a double click or a retry with one
    fingerprint bills once - the account's first top-up or a later one, whatever the earlier ones' state. At once,
    both creates wait for the account a holder keeps locked; once it is free, one stores its top-up first and the
    other reads it. A top-up dated ahead stays the newest by `created_at`; the number of top-ups still grows. A failed
    top-up counts as any other: the preview it came from is spent."""
    before = (
        await _earlier_topups(db, family, account, ahead=earlier == "ahead") if earlier in {"past", "ahead"} else []
    )
    if earlier == "rejected":
        fake.on("POST", SAVE, _error_bodies())
    body = {"positions": [{"student_id": str(family.student), "subject": "Mathe", "minutes": 120}]}
    preview = (await api.post(f"/prepaid-accounts/{account}/topups/preview", json=body)).json()

    async def create() -> httpx.Response:
        return await api.post(
            f"/prepaid-accounts/{account}/topups", json={**body, "fingerprint": preview["fingerprint"]}
        )

    if at_once:
        async with db.session() as holder:
            await holder.execute(select(PrepaidAccount.id).where(PrepaidAccount.id == account).with_for_update())
            creates = [asyncio.create_task(create()) for _ in range(2)]
            await asyncio.sleep(0.5)
            assert not any(task.done() for task in creates), "both creates wait for the account"
        answers = await asyncio.wait_for(asyncio.gather(*creates), timeout=10)
    else:
        answers = [await create(), await create()]

    assert sorted((answer.status_code, answer.json().get("code")) for answer in answers) == [
        (201, None),
        (409, "preview_outdated"),
    ]
    assert fake.sent("POST") == [f"POST {SAVE}"]
    first = InvoiceState.FAILED if earlier == "rejected" else InvoiceState.CREATED
    assert sorted(await _topups(db, account)) == sorted([*before, (first, 1)])


@pytest.mark.parametrize("first", ["create", "close"])
async def test_a_topup_create_that_races_a_close_refuses_it_or_finds_the_account_closed(
    api: AsyncClient, db: Database, fake: FakeSevdesk, family: Family, account: uuid.UUID, first: str
):
    """Decided 2026-12-21, in both orders at balance 0: the create holds the account while it reads the parts from
    sevDesk; a close that meets it waits and reads the pending top-up it left. A create that meets a close under way
    waits, finds the account closed, stores no top-up and sends none."""
    body = {"positions": [{"student_id": str(family.student), "subject": "Mathe", "minutes": 120}]}
    preview = (await api.post(f"/prepaid-accounts/{account}/topups/preview", json=body)).json()
    reads_parts, answer_parts = asyncio.Event(), asyncio.Event()

    async def handler(request: httpx.Request) -> httpx.Response:
        if first == "create" and request.url.path == "/api/v1/Part":
            reads_parts.set()
            await answer_parts.wait()
        return fake(request)

    app.dependency_overrides[get_sevdesk] = lambda: sevdesk_connect(_settings(), transport=httpx.MockTransport(handler))

    async def create() -> httpx.Response:
        return await api.post(
            f"/prepaid-accounts/{account}/topups", json={**body, "fingerprint": preview["fingerprint"]}
        )

    if first == "create":
        creating = asyncio.create_task(create())
        await asyncio.wait_for(reads_parts.wait(), timeout=10)
        closing = asyncio.create_task(api.post(f"/prepaid-accounts/{account}/close"))
        await asyncio.sleep(0.5)
        assert not closing.done(), "the close waits for the create"
        answer_parts.set()
        created, closed = await asyncio.wait_for(asyncio.gather(creating, closing), timeout=10)
        assert (closed.status_code, closed.json()["code"]) == (409, "prepaid_account_topup_outstanding")
        assert created.status_code == 201, created.text
        assert await _topups(db, account) == [(InvoiceState.CREATED, 1)]
        return

    async with db.session() as holder:
        await prepaid.close_prepaid_account(holder, account, today=date(2026, 12, 1))
        creating = asyncio.create_task(create())
        await asyncio.sleep(0.5)
        assert not creating.done(), "the create waits for the close"
    created = await asyncio.wait_for(creating, timeout=10)
    assert (created.status_code, created.json()["code"]) == (409, "prepaid_account_closed")
    assert (await _topups(db, account), fake.sent("POST")) == ([], [])


async def test_a_topup_dry_run_answers_the_planned_draft_and_stores_and_sends_nothing(
    api: AsyncClient, db: Database, fake: FakeSevdesk, family: Family, account: uuid.UUID
):
    """PD10 on SFP-2a's path."""
    _use(fake, _settings(mode=IntegrationMode.DRY_RUN))

    response = await _topup(api, account, family.student)

    assert response.status_code == 200, response.text
    planned = response.json()
    assert (planned["account_id"], planned["invoice"]["total_cents"]) == (str(account), 6000)
    assert planned["request"]["url"].endswith(SAVE)
    assert fake.sent("POST") == []
    assert await _topups(db, account) == []


async def test_a_reconcile_binds_a_topups_draft_by_its_positions(
    api: AsyncClient, db: Database, fake: FakeSevdesk, family: Family, account: uuid.UUID
):
    """Decision O on SFP-2a's path: a top-up's draft matches by its `topup_position` rows, as a lessons invoice's by
    its charges."""
    fake.on("POST", SAVE, httpx.Response(500, json={"error": {"message": "synthetic"}}))
    invoice = (await _topup(api, account, family.student)).json()["id"]
    await _set(db, invoice, created_at=func.now() - AGED)
    _listed(fake, _draft(901, "60"))
    _positions(fake, 901, await _sent_topup(db, invoice))

    response = await api.post(f"/invoices/{invoice}/reconcile")

    assert response.status_code == 200, response.text
    assert (response.json()["invoice"]["state"], response.json()["invoice"]["sevdesk_invoice_id"]) == ("created", "901")


@pytest.mark.parametrize(("edit", "differences"), [(list, []), (_edited, ["positions"])], ids=["as sent", "edited"])
async def test_a_refresh_compares_a_topup_with_its_positions_as_sent(
    api: AsyncClient,
    db: Database,
    fake: FakeSevdesk,
    family: Family,
    account: uuid.UUID,
    edit: Callable[[Sent], Sent],
    differences: list[str],
):
    invoice = (await _topup(api, account, family.student)).json()["id"]
    _reads(edit=edit)(fake, await _sent_topup(db, invoice))

    response = await api.post(f"/invoices/{invoice}/refresh")

    assert response.status_code == 200, response.text
    assert (response.json()["differences"], response.json()["invoice"]["drift"]) == (differences, bool(differences))


# --- SFP-2b: a top-up's credit at issue, accept-sevdesk-amount and mark-cancelled (BIL-43) ---

ISSUED_ON = date(2026, 11, 11)
"""``read-back-28``'s invoice date in Berlin: the day a credit counts from."""
NOT_FOUND = httpx.Response(404, json={"error": {"message": "synthetic"}})
FAILING = httpx.Response(500, json={"error": {"message": "synthetic"}})


def _issued_topup(gross: str = "60", **fields: Any) -> Setup:
    """The top-up issued in sevDesk with the gross sum ``gross``, its positions as sent."""
    return _reads(status="200", sumGross=gross, **fields)


async def _credits(db: Database, account: uuid.UUID) -> list[tuple[int, date, bool]]:
    """Each credit entry of the account, oldest first: its amount, its day and whether it was voided."""
    async with db.session(write=False) as session:
        entries = await session.scalars(
            select(PrepaidEntry).where(PrepaidEntry.prepaid_account_id == account).order_by(PrepaidEntry.created_at)
        )
        return [(entry.amount_cents, entry.effective_on, entry.voided_at is not None) for entry in entries]


async def _close_account(db: Database, account: uuid.UUID) -> None:
    async with db.session() as session:
        await session.execute(
            update(PrepaidAccount).where(PrepaidAccount.id == account).values(closed_on=date(2026, 12, 1))
        )


async def _attention(api: AsyncClient, family: Family) -> list[str]:
    listed = await api.get("/invoices", params={"view": "attention", "payer_id": str(family.payer)})
    return [item["id"] for item in listed.json()["items"]]


EDITED_DRAFT = _reads(edit=_edited)
CANCELLED_TOPUP = _reads(status="1000", sumGross="60", paidAmount="0")
"""A cancelled original as sevDesk reports it: status 1000 with nothing paid (Q12)."""


@pytest.mark.parametrize(
    ("before", "setup", "closed", "status", "credits", "drift", "differs"),
    [
        (EDITED_DRAFT, _issued_topup(gross="58"), False, 200, [5800], False, False),
        (EDITED_DRAFT, _issued_topup(edit=_edited), False, 200, [6000], False, False),
        (EDITED_DRAFT, _reads(), False, 200, [], False, False),
        (EDITED_DRAFT, _issued_topup(gross="60.001"), False, 502, [], True, False),
        (EDITED_DRAFT, _issued_topup(gross="0"), False, 200, [], False, True),
        (_issued_topup(gross="0"), _reads(sumGross="60"), False, 200, [], False, True),
        (_issued_topup(gross="0"), _issued_topup(), False, 200, [], False, True),
        (EDITED_DRAFT, CANCELLED_TOPUP, False, 200, [], False, True),
        (EDITED_DRAFT, _issued_topup(), True, 200, [], False, True),
        (EDITED_DRAFT, _answer(NOT_FOUND), False, 200, [], True, False),
        (EDITED_DRAFT, _answer(httpx.Response(401, json={"message": "synthetic"})), False, 502, [], True, False),
        (EDITED_DRAFT, _answer(FAILING), False, 502, [], True, False),
    ],
    ids=[
        "issued",
        "issued with its positions edited",
        "still a draft",
        "a sum below a cent",
        "a sum of 0",
        "issued, then a draft again",
        "issued at 0, then with a sum",
        "cancelled before its first refresh",
        "issued on a closed account",
        "404",
        "401",
        "5xx",
    ],
)
async def test_a_topups_refresh_posts_its_credit_once_at_issue_with_sevdesks_gross_sum_and_invoice_date(
    api: AsyncClient,
    db: Database,
    fake: FakeSevdesk,
    family: Family,
    account: uuid.UUID,
    before: Setup,
    setup: Setup,
    closed: bool,
    status: int,
    credits: list[int],
    drift: bool,
    differs: bool,
):
    """Decision T, M23's refresh, money rule 13: a refresh that sees status >= 200 posts one `topup` entry, a second
    posts nothing, with sevDesk's sum, not the one sent; a read that shows a draft again, a sum that does not parse, a
    failed read and a `404` post nothing. Nor do a cancelled original and a sum that follows a first issued read without
    a credit: only a person's `accept-sevdesk-amount` books that one. An issued top-up's refresh clears
    the `drift` of its draft, whatever its positions; a top-up without its credit - its account closed before the
    issue, a sum that is no credit - shows `sevdesk_amount_differs` and waits in `attention`."""
    invoice = (await _topup(api, account, family.student)).json()["id"]
    sent = await _sent_topup(db, invoice)
    before(fake, sent)
    assert (await api.post(f"/invoices/{invoice}/refresh")).json()["invoice"]["drift"] is (before is EDITED_DRAFT)
    if closed:
        await _close_account(db, account)
    setup(fake, sent)

    answers = [(await api.post(f"/invoices/{invoice}/refresh")).status_code for _ in range(2)]

    assert answers == [status, status]
    assert await _credits(db, account) == [(amount, ISSUED_ON, False) for amount in credits]
    item = (await api.get(f"/invoices/{invoice}")).json()
    assert (item["drift"], item["sevdesk_amount_differs"]) == (drift, differs)
    assert (invoice in await _attention(api, family)) == (drift or differs)


@pytest.mark.parametrize(
    ("seen", "answer", "calls", "closed", "status", "credits"),
    [
        (("60", "55"), _issued_topup(gross="58"), 1, False, (200, None), [(6000, True), (5800, False)]),
        (("60", "55"), _issued_topup(gross="58"), 2, False, (200, None), [(6000, True), (5800, False)]),
        (("60", "55"), _issued_topup(gross="60"), 1, False, (200, None), [(6000, False)]),
        (("60", "55"), _answer(FAILING), 1, False, (502, "sevdesk_unavailable"), [(6000, False)]),
        (("60", "55"), _issued_topup(gross="58.001"), 1, False, (502, "sevdesk_unavailable"), [(6000, False)]),
        (("60", "55"), _issued_topup(gross="58"), 1, True, (409, "prepaid_account_closed"), [(6000, False)]),
        ((), _issued_topup(gross="58"), 1, False, (409, "invoice_state"), []),
        (("60", "55"), CANCELLED_TOPUP, 1, False, (409, "invoice_state"), [(6000, False)]),
        (("0", "60"), _issued_topup(gross="60"), 1, False, (200, None), [(6000, False)]),
    ],
    ids=[
        "another sum",
        "two calls at once",
        "the credit's sum",
        "5xx",
        "unparsable",
        "closed account",
        "a draft",
        "cancelled in sevDesk",
        "no credit yet",
    ],
)
async def test_accept_sevdesk_amount_rebooks_the_credit_only_with_the_sum_its_own_read_shows(
    api: AsyncClient,
    db: Database,
    fake: FakeSevdesk,
    family: Family,
    account: uuid.UUID,
    seen: tuple[str, ...],
    answer: Setup,
    calls: int,
    closed: bool,
    status: tuple[int, str | None],
    credits: list[tuple[int, bool]],
):
    """A-B23, money rules 5 and 13: the refresh only flags a changed sum; `accept-sevdesk-amount` reads sevDesk itself
    - here a sum the refresh never stored - and voids and rebooks with it, so the top-up leaves `attention`; the same
    sum, a failed or unparsable read, a cancelled original and a closed account change nothing; two calls at once leave
    one active credit; a top-up issued at 0 gets its first credit here."""
    invoice = (await _topup(api, account, family.student)).json()["id"]
    sent = await _sent_topup(db, invoice)
    for gross in seen:
        _issued_topup(gross=gross)(fake, sent)
        assert (await api.post(f"/invoices/{invoice}/refresh")).status_code == 200
    if seen:
        assert (await api.get(f"/invoices/{invoice}")).json()["sevdesk_amount_differs"] is True
    if closed:
        await _close_account(db, account)
    answer(fake, sent)

    answers = await asyncio.gather(*(api.post(f"/invoices/{invoice}/accept-sevdesk-amount") for _ in range(calls)))

    assert {(response.status_code, response.json().get("code")) for response in answers} == {status}
    assert await _credits(db, account) == [(amount, ISSUED_ON, voided) for amount, voided in credits]
    item = (await api.get(f"/invoices/{invoice}")).json()
    assert (item["drift"], item["sevdesk_amount_differs"]) == (False, bool(seen) and status[0] != 200)
    assert (invoice in await _attention(api, family)) == (bool(seen) and status[0] != 200)


@pytest.mark.parametrize(
    ("closed", "status", "state", "voided"),
    [(False, (200, None), "cancelled", True), (True, (409, "prepaid_account_closed"), "issued", False)],
    ids=["open account", "closed account"],
)
async def test_mark_cancelled_on_a_topup_voids_its_credit_unless_its_account_is_closed(
    api: AsyncClient,
    db: Database,
    fake: FakeSevdesk,
    family: Family,
    account: uuid.UUID,
    closed: bool,
    status: tuple[int, str | None],
    state: str,
    voided: bool,
):
    """Q12 on a top-up: its exact cancellation voids its credit - the row stays; a closed account stays at 0."""
    invoice = (await _topup(api, account, family.student)).json()["id"]
    _issued_topup()(fake, await _sent_topup(db, invoice))
    await api.post(f"/invoices/{invoice}/refresh")
    if closed:
        await _close_account(db, account)
    _listed(fake, _draft(SEVDESK_INVOICE, status="1000"), _cancellation(902, SEVDESK_INVOICE, "-60"))

    response = await api.post(f"/invoices/{invoice}/mark-cancelled")

    assert (response.status_code, response.json().get("code")) == status
    assert (await api.get(f"/invoices/{invoice}")).json()["state"] == state
    assert await _credits(db, account) == [(6000, ISSUED_ON, voided)]


async def test_an_accept_that_waits_for_mark_cancelled_finds_the_topup_cancelled_and_posts_nothing(
    api: AsyncClient, db: Database, fake: FakeSevdesk, family: Family, account: uuid.UUID
):
    """Money rule 13 under a race: `accept-sevdesk-amount` reads sevDesk before it locks the invoice; one that waits
    for a `mark-cancelled` reads the row again after the wait, finds the top-up cancelled - `invoice_state` - and
    posts no credit beside the voided one."""
    invoice = (await _topup(api, account, family.student)).json()["id"]
    sent = await _sent_topup(db, invoice)
    _issued_topup()(fake, sent)
    assert (await api.post(f"/invoices/{invoice}/refresh")).status_code == 200
    _issued_topup(gross="58")(fake, sent)
    _listed(fake, _draft(SEVDESK_INVOICE, status="1000"), _cancellation(902, SEVDESK_INVOICE, "-60"))
    connect = sevdesk_connect(_settings(), transport=fake.transport)
    cancelling, accepting = db.session_factory(), db.session_factory()
    try:
        await invoice_actions.mark_invoice_cancelled(cancelling, connect, uuid.UUID(invoice))
        waiting = asyncio.create_task(
            invoice_actions.accept_sevdesk_amount(
                accepting,
                connect,
                uuid.UUID(invoice),
                now=datetime.now(UTC),
                principal_type="application",
                principal_id="operator",
            )
        )
        await asyncio.sleep(0.5)
        assert not waiting.done(), "the accept waits for the cancellation"

        await cancelling.commit()
        with pytest.raises(InvoiceStateError):
            await asyncio.wait_for(waiting, timeout=10)
    finally:
        await cancelling.close()
        await accepting.close()

    assert await _credits(db, account) == [(6000, ISSUED_ON, True)]


@pytest.mark.parametrize(
    ("earlier", "newer", "action", "credits", "differs"),
    [
        (_issued_topup(), _issued_topup(gross="65"), "accept-sevdesk-amount", [(6000, True), (6500, False)], False),
        (
            _issued_topup(),
            _reads(status="1000", sumGross="58", paidAmount="0"),
            "refresh",
            [(6000, False)],
            True,
        ),
        (_issued_topup(), _answer(NOT_FOUND), "refresh", [(6000, False)], False),
        (_answer(NOT_FOUND), _answer(NOT_FOUND), "refresh", [(6000, False)], False),
    ],
    ids=["another sum accepted", "cancelled", "404", "404 again"],
)
async def test_an_accept_whose_read_is_older_than_the_stored_one_never_replaces_the_newer_state(
    api: AsyncClient,
    db: Database,
    fake: FakeSevdesk,
    family: Family,
    account: uuid.UUID,
    earlier: Setup,
    newer: Setup,
    action: str,
    credits: list[tuple[int, bool]],
    differs: bool,
):
    """Money rule 13 under a race: an accept that read 58.00 and stalls while a newer read is stored - another sum,
    the top-up cancelled or gone - is `invoice_state` once it holds the lock; the credit stays the newer one."""
    invoice = (await _topup(api, account, family.student)).json()["id"]
    sent = await _sent_topup(db, invoice)
    for setup in (_issued_topup(), earlier):
        setup(fake, sent)
        assert (await api.post(f"/invoices/{invoice}/refresh")).status_code == 200
    _issued_topup(gross="58")(fake, sent)
    has_read, may_go_on = asyncio.Event(), asyncio.Event()

    async def stalling(request: httpx.Request) -> httpx.Response:
        answer = fake(request)
        if request.url.path.endswith("/getPositions"):
            has_read.set()
            await may_go_on.wait()
        return answer

    connect = sevdesk_connect(_settings(), transport=httpx.MockTransport(stalling))
    async with db.session_factory() as session:
        late = asyncio.create_task(
            invoice_actions.accept_sevdesk_amount(
                session,
                connect,
                uuid.UUID(invoice),
                now=datetime.now(UTC),
                principal_type="application",
                principal_id="operator",
            )
        )
        await asyncio.wait_for(has_read.wait(), timeout=10)
        newer(fake, sent)
        assert (await api.post(f"/invoices/{invoice}/{action}")).status_code == 200
        may_go_on.set()
        with pytest.raises(InvoiceStateError):
            await asyncio.wait_for(late, timeout=10)
        await session.rollback()

    assert await _credits(db, account) == [(amount, ISSUED_ON, voided) for amount, voided in credits]
    assert (await api.get(f"/invoices/{invoice}")).json()["sevdesk_amount_differs"] is differs


@pytest.mark.parametrize(
    ("reads", "waits"),
    [
        ([_issued_topup(gross="0"), _issued_topup()], True),
        ([_issued_topup(gross="0")], False),
        ([CANCELLED_TOPUP], False),
        ([_issued_topup(gross="0"), _issued_topup(), _answer(NOT_FOUND)], False),
        ([_issued_topup(gross="0"), _reads(sumGross="60")], True),
    ],
    ids=["a sum after 0", "a sum of 0", "cancelled", "gone", "a draft again"],
)
async def test_a_close_is_refused_while_a_topups_credit_waits_for_accept_sevdesk_amount(
    api: AsyncClient,
    db: Database,
    fake: FakeSevdesk,
    family: Family,
    account: uuid.UUID,
    reads: list[Setup],
    waits: bool,
):
    """Decided 2026-12-23: a closed account takes no credit, so one that `accept-sevdesk-amount` may still book refuses
    the close - a top-up reset to a draft, which sevDesk may issue again, too; once booked and spent, the account
    closes. A top-up without a sum, cancelled or gone never holds the account open."""
    invoice = (await _topup(api, account, family.student)).json()["id"]
    sent = await _sent_topup(db, invoice)
    for read in reads:
        read(fake, sent)
        assert (await api.post(f"/invoices/{invoice}/refresh")).status_code == 200

    closed = await api.post(f"/prepaid-accounts/{account}/close")

    if waits:
        assert (closed.status_code, closed.json()["code"]) == (409, "prepaid_account_topup_outstanding")
        _issued_topup()(fake, sent)
        assert (await api.post(f"/invoices/{invoice}/accept-sevdesk-amount")).status_code == 200
        assert await _credits(db, account) == [(6000, ISSUED_ON, False)]
        spent = {"amount_cents": -6000, "note": "synthetic"}
        assert (await api.post(f"/prepaid-accounts/{account}/entries", json=spent)).status_code == 201
        closed = await api.post(f"/prepaid-accounts/{account}/close")
    assert closed.status_code == 200, closed.text
