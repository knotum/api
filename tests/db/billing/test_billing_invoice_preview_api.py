"""The invoice preview on Postgres (billing spec, SF5-4; BIL-48): blockers, warnings, the fingerprint, sevDesk's
errors and the fake mode - and the prices of the lesson reads, the open lessons and the quote, which equal it
(SF5-5; BIL-29). Every name is synthetic.

sevDesk is a synthetic one behind ``httpx.MockTransport`` (``FakeSevdesk``): its parts are SP-SD's recorded listing
(``discovery-07``, never edited). A charge is written directly (``charge_support``): the create is SF6-1's.
"""

import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from httpx import AsyncClient
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.billing.params import get_billing_settings, get_sevdesk, get_sevdesk_account_id
from app.core.config import BillingSettings
from app.core.db.models import PartyRelationType, PreferredMeetingTool, PrepaidAccount
from app.core.db.models.base import Base
from app.integrations.config import IntegrationAccount, IntegrationMode
from app.integrations.sevdesk.config import SevdeskSettings
from app.integrations.sevdesk.fake import FAKE_ACCOUNT_ID, FAKE_CONTACTS, FAKE_PARTS
from app.main import app
from app.services.billing.sevdesk import sevdesk_account_id, sevdesk_connect
from app.services.crm import persons, relations
from app.services.crm.inputs import StudentRoleData
from tests.billing.scenarios.schema import Scenario
from tests.billing.scenarios.test_billing_scenarios import SCENARIOS
from tests.db.billing.charge_support import charge
from tests.db.billing.subject_support import link_parts
from tests.integrations.sevdesk.fake_sevdesk import ACCOUNT_ID, TOKEN, FakeSevdesk, page, recorded

pytestmark = pytest.mark.db

MATHE_PART = 58956695
"""``Mathe-Online`` in the recorded listing."""
PART_IDS = {"Mathe": MATHE_PART, "Informatik": 58956697}
CONTACT = "1234567"
UNAVAILABLE = {"detail": "sevDesk could not be read", "code": "sevdesk_unavailable"}
REFUSED = {
    "detail": "The knotum API refused to use sevDesk: the configuration or the account could not be confirmed",
    "code": "sevdesk_refused",
}

_NOW = datetime.now(UTC).replace(second=0, microsecond=0)
"""The anchor of lessons days in the past; a running lesson starts from ``_started_half_an_hour_ago`` instead."""


def _started_half_an_hour_ago() -> datetime:
    """A start that leaves an hour's lesson running at the request, however long after collection the test runs."""
    return datetime.now(UTC).replace(second=0, microsecond=0) - timedelta(minutes=30)


def _recorded_parts() -> list[dict[str, Any]]:
    return recorded("discovery-07")["response"]["body"]["objects"]


def _settings(**fields: Any) -> SevdeskSettings:
    settings = SevdeskSettings(
        _env_file=None,
        mode=IntegrationMode.DRY_RUN,
        account=IntegrationAccount.TRIAL,
        token=SecretStr(TOKEN),
        expected_account_id=ACCOUNT_ID,
    )
    return settings.model_copy(update=fields)


@pytest.fixture
async def fake(client: AsyncClient, session: AsyncSession) -> FakeSevdesk:
    """sevDesk for the routes of ``client``, whose teardown clears the overrides, and the subjects linked to its parts -
    in the account next to it too, which a refused configuration expects."""
    for account_id in (ACCOUNT_ID, ACCOUNT_ID + 1):
        await link_parts(session, PART_IDS, account_id=account_id)
    fake = FakeSevdesk()
    fake.on("GET", "/Part", page(_recorded_parts()))
    _use(fake, _settings())
    return fake


def _use(fake: FakeSevdesk, settings: SevdeskSettings) -> None:
    app.dependency_overrides[get_sevdesk] = lambda: sevdesk_connect(settings, transport=fake.transport)
    app.dependency_overrides[get_sevdesk_account_id] = lambda: sevdesk_account_id(settings)
    app.dependency_overrides[get_billing_settings] = lambda: BillingSettings(
        _env_file=None, default_rate_cents_per_hour=3000
    )


async def _snapshot(session: AsyncSession) -> dict[str, list[tuple[Any, ...]]]:
    """Every row of every table with its physical place, which every write moves."""
    snapshot = {}
    for table in Base.metadata.sorted_tables:
        rows = await session.execute(text(f"SELECT ctid::text AS ctid, * FROM {table.fullname} ORDER BY ctid"))
        snapshot[table.fullname] = [tuple(row) for row in rows]
    return snapshot


async def _person(session: AsyncSession, lastname: str) -> uuid.UUID:
    return (await persons.create_person(session, firstname="Parent", lastname=lastname)).id


async def _payer(client: AsyncClient, session: AsyncSession, child: uuid.UUID, *, contact: str | None = CONTACT):
    """A parent who pays for ``child``, linked to a sevDesk contact unless ``contact`` is ``None``."""
    parent = await _person(session, "A")
    await relations.put_relation(session, parent, PartyRelationType.PAYS_FOR, child)
    if contact is not None:
        response = await client.put(f"/parties/{parent}/sevdesk-contact", json={"sevdesk_contact_id": contact})
        assert response.status_code == 200, response.text
    return parent


async def _held(client: AsyncClient, student: uuid.UUID, starts_at: datetime, **fields: Any) -> str:
    body = {"student_id": str(student), "subject": "Mathe", "starts_at": starts_at.isoformat(), "minutes": 60}
    response = await client.post("/lessons", json={**body, "status": "held", **fields})
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _preview(client: AsyncClient, *lesson_ids: str) -> httpx.Response:
    return await client.post("/invoices/preview", json={"lesson_ids": list(lesson_ids)})


async def test_a_ready_selection_is_planned_once_read_and_changes_no_row(
    client: AsyncClient, session: AsyncSession, fake: FakeSevdesk, student: uuid.UUID
):
    """The planned invoice with the part's name read from sevDesk, the rates frozen on the positions and a
    fingerprint; the same state previewed again gives the same fingerprint. Nothing is written - not a row moves -
    and sevDesk is only read: the identity, then the parts."""
    payer = await _payer(client, session, student)
    second = await _held(client, student, _NOW - timedelta(days=2), minutes=45)
    first = await _held(client, student, _NOW - timedelta(days=9), rate_cents_per_hour=2000)
    before = await _snapshot(session)

    response = await _preview(client, second, first)
    again = await _preview(client, first, second)

    assert response.status_code == 200, response.text
    preview = response.json()
    assert (preview["lesson_ids"], preview["payer_id"], preview["payer_name"]) == (
        [first, second],
        str(payer),
        "Parent A",
    )
    assert (preview["blockers"], preview["warnings"]) == ([], [])
    positions = preview["invoice"]["positions"]
    assert [
        (item["lesson_id"], item["part_name"], item["quantity"], item["rate_cents_per_hour"], item["rate_source"])
        for item in positions
    ] == [(first, "Mathe-Online", "1", 2000, "lesson"), (second, "Mathe-Online", "0.75", 3000, "default")]
    assert [item["amount_cents"] for item in positions] == [2000, 2250]
    assert preview["invoice"]["total_cents"] == 4250
    assert len(preview["fingerprint"]) == 64
    assert again.json() == preview
    assert await _snapshot(session) == before
    assert fake.sent() == ["GET /SevClient", "GET /Part"] * 2


async def _change_rate(client: AsyncClient, fake: FakeSevdesk, student: uuid.UUID, lesson_id: str) -> None:
    response = await client.put(f"/students/{student}/rates/2000-01-01", json={"cents_per_hour": 3200})
    assert response.status_code == 200, response.text


async def _change_minutes(client: AsyncClient, fake: FakeSevdesk, student: uuid.UUID, lesson_id: str) -> None:
    assert (await client.patch(f"/lessons/{lesson_id}", json={"minutes": 90})).status_code == 200


async def _rename_part(client: AsyncClient, fake: FakeSevdesk, student: uuid.UUID, lesson_id: str) -> None:
    parts = [
        {**part, "name": "Mathematik-Online"} if part["id"] == str(MATHE_PART) else part for part in _recorded_parts()
    ]
    fake.on("GET", "/Part", page(parts))


async def _relink_contact(client: AsyncClient, fake: FakeSevdesk, student: uuid.UUID, lesson_id: str) -> None:
    payer = (await client.get(f"/lessons/{lesson_id}")).json()["payer_id"]
    assert (await client.delete(f"/parties/{payer}/sevdesk-contact")).status_code == 204
    response = await client.put(f"/parties/{payer}/sevdesk-contact", json={"sevdesk_contact_id": "7654321"})
    assert response.status_code == 200, response.text


@pytest.mark.parametrize(
    "change",
    [_change_rate, _change_minutes, _rename_part, _relink_contact],
    ids=["rate", "duration", "part name", "contact"],
)
async def test_a_changed_rate_duration_part_name_or_contact_gives_another_fingerprint(
    client: AsyncClient,
    session: AsyncSession,
    fake: FakeSevdesk,
    student: uuid.UUID,
    change: Callable[[AsyncClient, FakeSevdesk, uuid.UUID, str], Awaitable[None]],
):
    """Money rule 2: what the create would freeze is what the fingerprint covers (PD2)."""
    await _payer(client, session, student)
    lesson_id = await _held(client, student, _NOW - timedelta(days=3))
    before = (await _preview(client, lesson_id)).json()

    await change(client, fake, student, lesson_id)
    after = (await _preview(client, lesson_id)).json()

    assert after["blockers"] == [] and after["fingerprint"] is not None
    assert after["fingerprint"] != before["fingerprint"]


async def test_a_deferral_changes_neither_the_preview_nor_its_fingerprint(
    client: AsyncClient, session: AsyncSession, fake: FakeSevdesk, student: uuid.UUID
):
    """BIL-30, decision AB: a deferral groups and never blocks - the preview, and the create that compares its
    fingerprint, ignore it."""
    payer = await _payer(client, session, student)
    lesson_id = await _held(client, student, _NOW - timedelta(days=3))
    before = (await _preview(client, lesson_id)).json()

    until = (_NOW + timedelta(days=30)).date().isoformat()
    assert (await client.put(f"/parties/{payer}/deferral", json={"until": until})).status_code == 200
    deferred = (await _preview(client, lesson_id)).json()

    assert before["fingerprint"] is not None
    assert deferred == before


async def test_a_changed_payer_warns_blocks_nothing_and_a_kept_payer_fingerprints_apart_from_a_resolved_one(
    client: AsyncClient, session: AsyncSession, fake: FakeSevdesk, student: uuid.UUID
):
    """PD1: the CRM's payer changed after the tick - `payer_changed`, nothing blocked, the stored payer planned.
    Once `resolve-payer` stores the new one, the warning is gone and the fingerprint differs."""
    kept = await _payer(client, session, student)
    lesson_id = await _held(client, student, _NOW - timedelta(days=3))
    await relations.remove_relation(session, kept, PartyRelationType.PAYS_FOR, student)
    other = await _payer(client, session, student, contact="7654321")

    warned = (await _preview(client, lesson_id)).json()
    assert (await client.post(f"/lessons/{lesson_id}/resolve-payer")).status_code == 200
    resolved = (await _preview(client, lesson_id)).json()

    assert warned["warnings"] == [{"code": "payer_changed", "lesson_ids": [lesson_id]}]
    assert (warned["blockers"], warned["payer_id"]) == ([], str(kept))
    assert warned["fingerprint"] is not None
    assert (resolved["warnings"], resolved["blockers"], resolved["payer_id"]) == ([], [], str(other))
    assert resolved["fingerprint"] != warned["fingerprint"]


async def _goodwill(client: AsyncClient, session: AsyncSession, student: uuid.UUID) -> str:
    await _payer(client, session, student)
    lesson_id = await _held(client, student, _NOW - timedelta(days=3))
    assert (await client.patch(f"/lessons/{lesson_id}", json={"billable": False})).status_code == 200
    return lesson_id


async def _charged(client: AsyncClient, session: AsyncSession, student: uuid.UUID) -> str:
    await _payer(client, session, student)
    lesson_id = await _held(client, student, _NOW - timedelta(days=3))
    await charge(session, uuid.UUID(lesson_id))
    return lesson_id


async def _running(client: AsyncClient, session: AsyncSession, student: uuid.UUID) -> str:
    await _payer(client, session, student)
    return await _held(client, student, _started_half_an_hour_ago())


async def _two_payers_now(client: AsyncClient, session: AsyncSession, student: uuid.UUID) -> str:
    await _payer(client, session, student)
    lesson_id = await _held(client, student, _NOW - timedelta(days=3))
    await _payer(client, session, student, contact=None)
    return lesson_id


async def _two_payers_at_the_tick(client: AsyncClient, session: AsyncSession, student: uuid.UUID) -> str:
    first = await _payer(client, session, student)
    await _payer(client, session, student, contact=None)
    lesson_id = await _held(client, student, _NOW - timedelta(days=3))
    await relations.remove_relation(session, first, PartyRelationType.PAYS_FOR, student)
    return lesson_id


async def _unlinked(client: AsyncClient, session: AsyncSession, student: uuid.UUID) -> str:
    await _payer(client, session, student, contact=None)
    return await _held(client, student, _NOW - timedelta(days=3))


async def _by_hand(client: AsyncClient, session: AsyncSession, student: uuid.UUID) -> str:
    payer = await _payer(client, session, student)
    assert (await client.put(f"/parties/{payer}/manual-billing", json={})).status_code == 200
    return await _held(client, student, _NOW - timedelta(days=3))


async def _prepaid(client: AsyncClient, session: AsyncSession, student: uuid.UUID) -> str:
    """A lesson in the window of an account that has not charged it: one written after the tick, directly - opening
    one through the route charges the lesson, which is then `lesson_not_open` too (SFP-1b)."""
    payer = await _payer(client, session, student)
    lesson_id = await _held(client, student, _NOW - timedelta(days=3))
    session.add(PrepaidAccount(payer_party_id=payer, opened_on=(_NOW - timedelta(days=30)).date()))
    return lesson_id


async def _unmapped(client: AsyncClient, session: AsyncSession, student: uuid.UUID) -> str:
    await _payer(client, session, student)
    return await _held(client, student, _NOW - timedelta(days=3), subject="Physik")


async def _another_spelling(client: AsyncClient, session: AsyncSession, student: uuid.UUID) -> str:
    await _payer(client, session, student)
    return await _held(client, student, _NOW - timedelta(days=3), subject="mathe")


async def _linked_in_another_account(client: AsyncClient, session: AsyncSession, student: uuid.UUID) -> str:
    """The links of the account the settings expected before, and the fake's, stay out of this one's preview."""
    await link_parts(session, PART_IDS, account_id=FAKE_ACCOUNT_ID)
    app.dependency_overrides[get_sevdesk_account_id] = lambda: ACCOUNT_ID + 2
    await _payer(client, session, student)
    return await _held(client, student, _NOW - timedelta(days=3))


async def _no_account_configured(client: AsyncClient, session: AsyncSession, student: uuid.UUID) -> str:
    app.dependency_overrides[get_sevdesk_account_id] = lambda: None
    await _payer(client, session, student)
    return await _held(client, student, _NOW - timedelta(days=3))


@pytest.mark.parametrize(
    ("setup", "code"),
    [
        (_goodwill, "lesson_not_open"),
        (_charged, "lesson_not_open"),
        (_running, "lesson_not_ended"),
        (_two_payers_now, "payer_ambiguous"),
        (_two_payers_at_the_tick, "payer_missing"),
        (_unlinked, "no_sevdesk_contact"),
        (_by_hand, "manual_payer"),
        (_prepaid, "prepaid_payer"),
        (_unmapped, "subject_without_part"),
        (_another_spelling, "subject_without_part"),
        (_linked_in_another_account, "subject_without_part"),
        (_no_account_configured, "subject_without_part"),
    ],
    ids=[
        "not billable",
        "charged",
        "not ended",
        "payer ambiguous",
        "payer missing",
        "no contact",
        "manual payer",
        "prepaid payer",
        "subject without part",
        "another spelling",
        "linked in another account",
        "no account configured",
    ],
)
async def test_each_blocker_is_reported_with_its_lesson_and_plans_nothing(
    client: AsyncClient,
    session: AsyncSession,
    fake: FakeSevdesk,
    student: uuid.UUID,
    setup: Callable[[AsyncClient, AsyncSession, uuid.UUID], Awaitable[str]],
    code: str,
):
    """A blocked selection answers its blockers and no invoice and no fingerprint, and reads no sevDesk. No row
    warns: a stored payer while the CRM resolves several is `payer_ambiguous` alone (PD1)."""
    lesson_id = await setup(client, session, student)

    response = await _preview(client, lesson_id)

    assert response.status_code == 200, response.text
    preview = response.json()
    assert preview["blockers"] == [{"code": code, "lesson_ids": [lesson_id]}]
    assert preview["warnings"] == []
    assert (preview["invoice"], preview["fingerprint"]) == (None, None)
    assert fake.sent() == []


async def test_every_blocker_is_reported_at_once_in_the_order_of_the_closed_list(
    client: AsyncClient, session: AsyncSession, fake: FakeSevdesk, student: uuid.UUID
):
    await _payer(client, session, student, contact=None)
    charged = await _held(client, student, _NOW - timedelta(days=4))
    await charge(session, uuid.UUID(charged))
    running = await _held(client, student, _started_half_an_hour_ago(), subject="Physik")

    preview = (await _preview(client, running, charged)).json()

    assert preview["blockers"] == [
        {"code": "lesson_not_open", "lesson_ids": [charged]},
        {"code": "lesson_not_ended", "lesson_ids": [running]},
        {"code": "no_sevdesk_contact", "lesson_ids": [charged, running]},
        {"code": "subject_without_part", "lesson_ids": [running]},
    ]
    assert preview["invoice"] is None


async def test_lessons_of_two_payers_are_mixed_payers_and_an_unknown_lesson_is_not_found(
    client: AsyncClient, session: AsyncSession, fake: FakeSevdesk, new_student
):
    first, second = await new_student(), await new_student()
    await _payer(client, session, first)
    await _payer(client, session, second, contact="7654321")
    lessons = [await _held(client, child, _NOW - timedelta(days=3)) for child in (first, second)]

    mixed = await _preview(client, *lessons)
    unknown = await _preview(client, lessons[0], str(uuid.uuid4()))

    assert (mixed.status_code, mixed.json()) == (
        422,
        {"detail": "The lessons or positions do not all belong to the payer billed", "code": "mixed_payers"},
    )
    assert (unknown.status_code, unknown.json()["code"]) == (404, "lesson_not_found")
    assert fake.sent() == []


def _read_fails(fake: FakeSevdesk) -> None:
    fake.on("GET", "/Part", httpx.ConnectError("synthetic: the read failed"))


def _part_unknown(fake: FakeSevdesk) -> None:
    fake.on("GET", "/Part", page([part for part in _recorded_parts() if part["id"] != str(MATHE_PART)]))


def _no_token(fake: FakeSevdesk) -> None:
    _use(fake, _settings(token=None))


def _another_account(fake: FakeSevdesk) -> None:
    _use(fake, _settings(expected_account_id=ACCOUNT_ID + 1))


@pytest.mark.parametrize(
    ("break_sevdesk", "answer"),
    [(_read_fails, UNAVAILABLE), (_part_unknown, UNAVAILABLE), (_no_token, REFUSED), (_another_account, REFUSED)],
    ids=["read fails", "configured part unknown", "no token", "another account"],
)
async def test_a_failed_sevdesk_read_is_unavailable_a_refusal_refused_and_neither_stores_anything(
    client: AsyncClient,
    session: AsyncSession,
    fake: FakeSevdesk,
    student: uuid.UUID,
    break_sevdesk: Callable[[FakeSevdesk], None],
    answer: dict[str, str],
):
    await _payer(client, session, student)
    lesson_id = await _held(client, student, _NOW - timedelta(days=3))
    break_sevdesk(fake)
    before = await _snapshot(session)

    response = await _preview(client, lesson_id)

    assert (response.status_code, response.json()) == (502, answer)
    assert await _snapshot(session) == before


async def test_the_fake_mode_plans_against_the_fake_client_and_sends_nothing(
    client: AsyncClient, session: AsyncSession, fake: FakeSevdesk, student: uuid.UUID
):
    """`SEVDESK__MODE=fake` without a token: the fake's parts and contacts, through the production choice of client
    and parts - and not one request on the transport the real client would use."""
    settings = SevdeskSettings(_env_file=None, mode=IntegrationMode.FAKE)
    _use(fake, settings)
    await link_parts(session, {"Mathe": FAKE_PARTS[0].id}, account_id=FAKE_ACCOUNT_ID)
    await _payer(client, session, student, contact=str(FAKE_CONTACTS[0].id))
    lesson_id = await _held(client, student, _NOW - timedelta(days=3))

    preview = (await _preview(client, lesson_id)).json()

    assert preview["blockers"] == [] and preview["fingerprint"] is not None
    assert [item["part_name"] for item in preview["invoice"]["positions"]] == ["Mathe-Online"]
    assert fake.sent() == []


# --- the prices on the reads, the open lessons and the quote (SF5-5) ---


async def _scenario_lessons(client: AsyncClient, session: AsyncSession, scenario: Scenario) -> dict[str, str]:
    """The scenario's students, payer, rates and lessons through the API - each lesson ticked with its payer stored;
    the lesson ids by key."""
    given = scenario.input
    payer = await _person(session, "A")
    students = {}
    for student in given.students:
        role = StudentRoleData(preferred_meeting_tool=PreferredMeetingTool.DISCORD)
        party = await persons.create_person(
            session, firstname=student.firstname, lastname=student.lastname, student=role
        )
        await relations.put_relation(session, payer, PartyRelationType.PAYS_FOR, party.id)
        students[student.key] = party.id
    response = await client.put(f"/parties/{payer}/sevdesk-contact", json={"sevdesk_contact_id": CONTACT})
    assert response.status_code == 200, response.text
    for rate in given.rates:
        path = f"/students/{students[rate.student]}/rates/{rate.valid_from}"
        assert (await client.put(path, json={"cents_per_hour": rate.cents_per_hour})).status_code == 200

    lessons = {}
    for lesson in given.lessons:
        own = {} if lesson.rate_cents_per_hour is None else {"rate_cents_per_hour": lesson.rate_cents_per_hour}
        lesson_id = await _held(
            client,
            students[lesson.student],
            lesson.starts_at,
            subject=lesson.subject,
            minutes=lesson.minutes,
            **own,
        )
        if lesson.status == "cancelled":
            cancellation = {"kind": lesson.cancellation_kind, "status": "cancelled", "billable": True}
            response = await client.put(f"/lessons/{lesson_id}/cancellation", json=cancellation)
            assert response.status_code == 200, response.text
        lessons[lesson.key] = lesson_id
    return lessons


def _prices(items: list[dict[str, Any]], key: str = "id") -> dict[str, tuple[int, str, int]]:
    return {item[key]: (item["rate_cents_per_hour"], item["rate_source"], item["amount_cents"]) for item in items}


@pytest.mark.parametrize("path", SCENARIOS, ids=[path.stem for path in SCENARIOS])
async def test_a_golden_scenarios_prices_on_the_read_the_open_lessons_and_the_quote_equal_the_previews(
    client: AsyncClient, session: AsyncSession, fake: FakeSevdesk, path: Path
):
    """BIL-29, decision AL: rate, source and amount of every lesson of SF5-1's scenario are the preview's to the
    cent, on the lesson read, on `GET /billable-lessons` by its ids and on the quote. None of them changes a row or
    calls sevDesk: only the preview reads the identity and the parts."""
    scenario = Scenario.model_validate_json(path.read_bytes())
    default = BillingSettings(_env_file=None, default_rate_cents_per_hour=scenario.input.default_rate_cents_per_hour)
    app.dependency_overrides[get_billing_settings] = lambda: default
    lessons = await _scenario_lessons(client, session, scenario)
    ids = list(lessons.values())

    preview = (await _preview(client, *ids)).json()
    before = await _snapshot(session)
    reads = [(await client.get(f"/lessons/{lesson_id}")).json() for lesson_id in ids]
    listed = (await client.get("/billable-lessons", params={"lesson_id": ids, "limit": len(ids)})).json()
    quotes = {}
    for read in reads:
        body = {key: read[key] for key in ("student_id", "starts_at", "minutes")}
        if read["rate_source"] == "lesson":
            body["rate_cents_per_hour"] = read["rate_cents_per_hour"]
        quotes[read["id"]] = (await client.post("/lessons/quote", json=body)).json()

    assert preview["blockers"] == [], preview["blockers"]
    expected = _prices(preview["invoice"]["positions"], key="lesson_id")
    assert len(expected) == len(ids)
    assert _prices(reads) == expected
    assert (_prices(listed["items"]), listed["total"]) == (expected, len(ids))
    assert _prices([{**quote, "id": lesson_id} for lesson_id, quote in quotes.items()]) == expected
    assert {(quote["payer_id"], quote["payer_name"], quote["route"]) for quote in quotes.values()} == {
        (preview["payer_id"], "Parent A", "invoice")
    }
    assert await _snapshot(session) == before
    assert fake.sent() == ["GET /SevClient", "GET /Part"]


async def test_the_open_lessons_filter_by_ids_also_without_a_payer_and_by_payer_and_101_ids_are_refused(
    client: AsyncClient, session: AsyncSession, student: uuid.UUID, new_student: Callable[[], Awaitable[uuid.UUID]]
):
    """Knotum Site's ask A-B19: a block's rows by its `lesson_ids` - a block without a payer included - read with
    their payer's name; an id of a lesson that is not open, or of none, answers nothing."""
    payer = await _payer(client, session, student)
    paid = await _held(client, student, _NOW - timedelta(days=5))
    not_asked = await _held(client, student, _NOW - timedelta(days=4))
    goodwill = await _held(client, student, _NOW - timedelta(days=3))
    assert (await client.patch(f"/lessons/{goodwill}", json={"billable": False})).status_code == 200
    charged = await _held(client, student, _NOW - timedelta(days=2))
    await charge(session, uuid.UUID(charged))
    unpaid_student = await new_student()
    for _ in range(2):
        await _payer(client, session, unpaid_student, contact=None)
    unpaid = await _held(client, unpaid_student, _NOW - timedelta(days=6))
    asked = [goodwill, paid, unpaid, charged, str(uuid.uuid4())]

    listed = (await client.get("/billable-lessons", params={"lesson_id": asked, "limit": len(asked)})).json()
    of_payer = (await client.get("/billable-lessons", params={"payer_id": str(payer)})).json()
    refused = await client.get("/billable-lessons", params={"lesson_id": [str(uuid.uuid4()) for _ in range(101)]})

    assert [(item["id"], item["payer_id"], item["payer_name"]) for item in listed["items"]] == [
        (unpaid, None, None),
        (paid, str(payer), "Parent A"),
    ]
    assert listed["total"] == 2
    assert [item["id"] for item in of_payer["items"]] == [paid, not_asked]
    assert (refused.status_code, refused.json()["code"]) == (422, "validation_error")
