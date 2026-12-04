"""The mailbox routes (calendar-categories spec, P0-5), on Postgres. Every address is synthetic."""

import json
import traceback
import uuid
from collections.abc import Iterator
from typing import Any
from unittest.mock import ANY

import pytest
from httpx import AsyncClient
from pydantic import ValidationError
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import CalendarSettings
from app.core.db.models import Job, JobStatus, Mailbox
from app.core.errors import DomainError
from app.core.logging import LogFormat, LoggingSettings, LogLevel, configure_logging
from app.services.calendar import jobs, mailboxes

pytestmark = pytest.mark.db

MAILBOXES = "/mailboxes"
ADDRESS = "Lessons.A@example.org"
# The eight fields a mailbox shows - never `client_state_digest`, `subscription_id` or `delta_link`.
SHOWN = {"id", "address", "active", "rules", "subscription_expires_at", "synced_at", "created_at", "updated_at"}
TEAMS_RULE = {"title": "* mit *", "teams": True, "category": "Teams"}
DISCORD_RULE = {"title": "* mit *", "location": "*discord.gg/*", "category": "Discord"}
EMPTY_LOCATION_RULE = {"title": "* mit *", "location": "", "category": "Telefon"}
"""An empty location is a condition, not an omitted one: it is stored."""


async def _create(client: AsyncClient, address: str = ADDRESS, **body: Any) -> dict[str, Any]:
    response = await client.post(MAILBOXES, json={"address": address, **body})
    assert response.status_code == 201, response.text
    return response.json()


async def _count(session: AsyncSession) -> int:
    return await session.scalar(select(func.count()).select_from(Mailbox)) or 0


async def _pending(session: AsyncSession) -> list[tuple[str, str | None, dict[str, Any]]]:
    """The pending jobs of the calendar arc: kind, key and payload."""
    rows = await session.execute(
        select(Job.kind, Job.dedupe_key, Job.payload)
        .where(Job.status == JobStatus.PENDING, Job.kind.startswith("calendar."))
        .order_by(Job.kind, Job.dedupe_key)
    )
    return [tuple(row) for row in rows]


def _ensure(mailbox_id: str) -> tuple[str, str, dict[str, Any]]:
    return jobs.ENSURE_MAILBOX, mailbox_id, {"mailbox_id": mailbox_id}


async def test_a_mailbox_is_added_active_stripped_and_brought_in_line(client: AsyncClient, session: AsyncSession):
    created = await _create(client, f"  {ADDRESS}\t")

    assert created == {
        "id": ANY,
        "address": ADDRESS,
        "active": True,
        "rules": None,
        "subscription_expires_at": None,
        "synced_at": None,
        "created_at": ANY,
        "updated_at": ANY,
    }
    assert await _pending(session) == [_ensure(created["id"])]
    listed = (await client.get(MAILBOXES)).json()
    assert (listed["items"], listed["total"]) == ([created], 1)


async def test_the_list_is_a_page_by_address_ignoring_case(client: AsyncClient):
    for address in ("c@example.org", "A@example.org", "b@example.org"):
        await _create(client, address)

    page = (await client.get(MAILBOXES, params={"limit": 2, "offset": 1})).json()

    assert [mailbox["address"] for mailbox in page["items"]] == ["b@example.org", "c@example.org"]
    assert (page["total"], page["limit"], page["offset"]) == (3, 2, 1)


@pytest.mark.parametrize("spelling", [ADDRESS, ADDRESS.upper(), ADDRESS.lower(), f" {ADDRESS.swapcase()} "])
async def test_another_spelling_of_an_address_is_mailbox_already_exists(
    client: AsyncClient, session: AsyncSession, spelling: str
):
    created = await _create(client)

    response = await client.post(MAILBOXES, json={"address": spelling})

    assert response.status_code == 409
    assert response.json() == {"detail": "A mailbox with this address already exists", "code": "mailbox_already_exists"}
    assert await _count(session) == 1
    assert await _pending(session) == [_ensure(created["id"])]


@pytest.mark.parametrize(
    "address",
    [
        "quokka",
        "quokka@",
        "@quokka.example.org",
        "quokka@a@example.org",
        "quokka zoo@example.org",
        "quokka/zoo@example.org",
        "quokka@example.org?zoo",
        "quokka@example.org#zoo",
        "quokka%40@example.org",
        "quokka\x00@example.org",
        "quokka\x01@example.org",
        "quokka\ud800@example.org",
        f"quokka{'x' * 240}@example.org",
        # ASCII only: each of these is another spelling of an ASCII address, or none Postgres' `lower()` compares
        # reliably.
        "quokka@stra\u00dfe.example.org",
        "quokka@e\u0301cole.example.org",
        "\uff51uokka@example.org",
        "quokka@\u0130stanbul.example.org",
        # The dot-atom shape.
        "quokka@example.org.",
        'quo"kka@example.org',
        "quo\\kka@example.org",
        "quokka..zoo@example.org",
        ".quokka@example.org",
        "quokka.@example.org",
        "quokka@example..org",
        "quokka@-example.org",
        "quokka@example",
    ],
)
async def test_a_malformed_address_is_refused_without_repeating_it(
    client: AsyncClient, session: AsyncSession, address: str
):
    # Sent as ASCII JSON: a lone surrogate is valid JSON as an escape, but no UTF-8.
    response = await client.post(
        MAILBOXES, content=json.dumps({"address": address}), headers={"Content-Type": "application/json"}
    )

    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"
    assert "quokka" not in response.text
    assert await _count(session) == 0
    assert await _pending(session) == []


# Each of these would keep `CalendarSettings` from loading; the title carries the synthetic marker.
REFUSED_RULES = [
    [{"title": "quokka mit *", "category": "Abgesagt"}],
    [{"title": "quokka mit *", "category": "Unknown"}],
    [{"title": "quokka mit *", "category": "teams"}],
    [{"title": "quokka" + "*" * 9, "category": "Teams"}],
    [{"title": "quokka" + "x" * 200, "category": "Teams"}],
    [{"title": "   ", "category": "Teams"}],
    [{"title": "", "category": "Teams"}],
    [{"title": "quokka mit *", "teams": "yes", "category": "Teams"}],
    [{"title": "* mit *", "location": "quokka" + "*" * 9, "category": "Teams"}],
    [{"title": "* mit *", "location": "quokka" + "x" * 200, "category": "Teams"}],
    [{"title": "* mit *", "location": "  ", "category": "Teams"}],
    [{"title": "* mit *", "location": ["quokka"], "category": "Teams"}],
    [{"title": "quokka mit *", "colour": "preset1", "category": "Teams"}],
    [{"title": "quokka mit *"}],
    [TEAMS_RULE, {"title": "quokka mit *", "category": "Abgesagt"}],
    ["quokka"],
    "quokka",
]


@pytest.mark.parametrize("rules", REFUSED_RULES)
def test_the_refused_rules_are_refused_by_the_settings_too(rules: Any):
    with pytest.raises(ValidationError):
        CalendarSettings(_env_file=None, rules=rules)


STORABLE_ONLY = [
    [{"title": "quokka\x00 mit *", "category": "Teams"}],
    [TEAMS_RULE, {"title": "quokka\ud800 mit *", "category": "Teams"}],
    [{"title": "* mit *", "location": "*quokka\x00*", "category": "Teams"}],
    [TEAMS_RULE, {"title": "* mit *", "location": "*quokka\udfff*", "category": "Teams"}],
]


@pytest.mark.parametrize("rules", [*REFUSED_RULES, *STORABLE_ONLY])
async def test_rules_the_settings_would_refuse_are_a_422_on_create_and_update(
    client: AsyncClient, session: AsyncSession, rules: Any
):
    """A title or a location with a NUL character would load as a setting but cannot be stored as JSONB: refused too.
    A lone surrogate is refused by pydantic already; ``_storable_patterns`` checks it again as a second fence, so only
    the NUL rows pin that check. Sent as ASCII JSON, which carries a lone surrogate as an escape."""
    created = await _create(client)
    headers = {"Content-Type": "application/json"}

    responses = [
        await client.post(
            MAILBOXES, content=json.dumps({"address": "lessons.b@example.org", "rules": rules}), headers=headers
        ),
        await client.patch(f"{MAILBOXES}/{created['id']}", content=json.dumps({"rules": rules}), headers=headers),
    ]

    for response in responses:
        assert response.status_code == 422
        assert response.json()["code"] == "validation_error"
        assert "quokka" not in response.text
    assert await _count(session) == 1
    assert await _pending(session) == [_ensure(created["id"])]
    stored = await session.scalar(select(Mailbox.rules).where(Mailbox.id == uuid.UUID(created["id"])))
    assert stored is None


async def test_rules_are_stored_without_omitted_conditions_and_shown_with_them(
    client: AsyncClient, session: AsyncSession
):
    created = await _create(client, rules=[TEAMS_RULE, {**DISCORD_RULE, "teams": None}, EMPTY_LOCATION_RULE])

    assert created["rules"] == [
        {"title": "* mit *", "teams": True, "phone": None, "location": None, "category": "Teams"},
        {"title": "* mit *", "teams": None, "phone": None, "location": "*discord.gg/*", "category": "Discord"},
        {"title": "* mit *", "teams": None, "phone": None, "location": "", "category": "Telefon"},
    ]
    stored = await session.scalar(select(Mailbox.rules).where(Mailbox.id == uuid.UUID(created["id"])))
    assert stored == [TEAMS_RULE, DISCORD_RULE, EMPTY_LOCATION_RULE]


async def test_rules_null_clears_the_override_and_absent_rules_leave_it(client: AsyncClient, session: AsyncSession):
    created = await _create(client, rules=[TEAMS_RULE])
    path = f"{MAILBOXES}/{created['id']}"

    switched_off = await client.patch(path, json={"active": False})
    cleared = await client.patch(path, json={"rules": None})

    assert (switched_off.json()["active"], switched_off.json()["rules"]) == (False, created["rules"])
    assert (cleared.json()["active"], cleared.json()["rules"]) == (False, None)
    # `null` is SQL NULL - "use the global rules" - not the JSON `null`.
    is_null = await session.scalar(
        text("SELECT rules IS NULL FROM calendar.mailbox WHERE id = :id"), {"id": created["id"]}
    )
    assert is_null is True


async def test_every_write_stores_one_pending_ensure_job_for_its_mailbox(client: AsyncClient, session: AsyncSession):
    first, second = await _create(client), await _create(client, "lessons.b@example.org")
    # Two quick writes of one mailbox fold into its pending job.
    await client.patch(f"{MAILBOXES}/{first['id']}", json={"active": False})
    await client.patch(f"{MAILBOXES}/{first['id']}", json={"rules": [DISCORD_RULE]})

    assert await _pending(session) == sorted([_ensure(first["id"]), _ensure(second["id"])])

    # A write while that job runs stores one more: the running job may have read the mailbox before the write.
    await session.execute(
        update(Job)
        .where(Job.kind == jobs.ENSURE_MAILBOX, Job.dedupe_key == first["id"])
        .values(status=JobStatus.RUNNING, attempts=1, locked_until=func.now())
    )
    await client.patch(f"{MAILBOXES}/{first['id']}", json={"active": True})

    assert await _pending(session) == sorted([_ensure(first["id"]), _ensure(second["id"])])
    running = await session.scalar(select(func.count()).select_from(Job).where(Job.status == JobStatus.RUNNING))
    assert running == 1


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"active": True},
        {"rules": [TEAMS_RULE]},
        {"rules": [{**TEAMS_RULE, "phone": None}]},
        {"rules": [{**TEAMS_RULE, "location": None}]},
        {"active": True, "rules": [TEAMS_RULE]},
    ],
)
async def test_a_patch_that_changes_nothing_is_no_write_and_stores_no_job(
    client: AsyncClient, session: AsyncSession, body: dict[str, Any]
):
    created = await _create(client, rules=[TEAMS_RULE])
    await session.execute(update(Job).values(status=JobStatus.SUCCEEDED, finished_at=func.now()))

    response = await client.patch(f"{MAILBOXES}/{created['id']}", json=body)

    assert response.status_code == 200, response.text
    assert response.json() == created
    assert await _pending(session) == []


@pytest.mark.parametrize("body", [{"active": False}, {"rules": None}, {"rules": [DISCORD_RULE]}])
async def test_a_patch_that_changes_something_stores_the_ensure_job_again(
    client: AsyncClient, session: AsyncSession, body: dict[str, Any]
):
    created = await _create(client, rules=[TEAMS_RULE])
    await session.execute(update(Job).values(status=JobStatus.SUCCEEDED, finished_at=func.now()))

    response = await client.patch(f"{MAILBOXES}/{created['id']}", json=body)

    assert response.status_code == 200, response.text
    assert await _pending(session) == [_ensure(created["id"])]


async def test_clearing_rules_a_mailbox_does_not_have_is_no_write(client: AsyncClient, session: AsyncSession):
    created = await _create(client)
    await session.execute(update(Job).values(status=JobStatus.SUCCEEDED, finished_at=func.now()))

    response = await client.patch(f"{MAILBOXES}/{created['id']}", json={"rules": None})

    assert response.json() == created
    assert await _pending(session) == []


@pytest.mark.parametrize("body", [{"active": None}, {"active": "false"}, {"active": 0}])
async def test_active_is_a_strict_boolean(client: AsyncClient, body: dict[str, Any]):
    created = await _create(client)

    response = await client.patch(f"{MAILBOXES}/{created['id']}", json=body)

    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"


async def test_an_unknown_mailbox_is_mailbox_not_found(client: AsyncClient, session: AsyncSession):
    path = f"{MAILBOXES}/{uuid.uuid4()}"

    responses = [await client.patch(path, json={"active": False}), await client.post(f"{path}/sync")]

    for response in responses:
        assert response.status_code == 404
        assert response.json() == {"detail": "Mailbox not found", "code": "mailbox_not_found"}
    assert await _pending(session) == []


async def test_a_sync_of_an_active_mailbox_stores_one_sync_job(client: AsyncClient, session: AsyncSession):
    created = await _create(client)

    responses = [await client.post(f"{MAILBOXES}/{created['id']}/sync") for _ in range(2)]

    assert [(response.status_code, response.content) for response in responses] == [(202, b"")] * 2
    assert await _pending(session) == [
        _ensure(created["id"]),
        (jobs.SYNC, created["id"], {"mailbox_id": created["id"]}),
    ]


async def test_a_sync_of_an_inactive_mailbox_stores_nothing(client: AsyncClient, session: AsyncSession):
    created = await _create(client)
    await client.patch(f"{MAILBOXES}/{created['id']}", json={"active": False})

    response = await client.post(f"{MAILBOXES}/{created['id']}/sync")

    assert (response.status_code, response.content) == (202, b"")
    assert await _pending(session) == [_ensure(created["id"])]


async def test_a_mailbox_never_shows_its_subscription_secrets_or_delta_state(
    client: AsyncClient, session: AsyncSession
):
    created = await _create(client)
    await session.execute(
        update(Mailbox)
        .where(Mailbox.id == uuid.UUID(created["id"]))
        .values(client_state_digest=b"\x01" * 32, subscription_id="sub-quokka", delta_link="https://delta.quokka")
    )

    listed = (await client.get(MAILBOXES)).json()["items"][0]
    patched = await client.patch(f"{MAILBOXES}/{created['id']}", json={"active": False})

    for shown in (listed, patched.json()):
        assert set(shown) == SHOWN
    assert "quokka" not in f"{listed} {patched.text}"
    mailbox = await session.get(Mailbox, uuid.UUID(created["id"]))
    assert "lessons" not in repr(mailbox).casefold()


@pytest.fixture
def restore_logging() -> Iterator[None]:
    yield
    configure_logging(LoggingSettings())


async def test_no_answer_message_or_log_line_holds_an_address(
    client: AsyncClient, session: AsyncSession, restore_logging, capsys, caplog
):
    """Neither the answers nor a log line nor a domain error's message, ``repr`` or traceback repeats an address -
    for an add, a conflict, a refused address, a change and a sync."""
    configure_logging(LoggingSettings(level=LogLevel.DEBUG, format=LogFormat.JSON))
    capsys.readouterr()
    address = "lessons.quokka@example.org"
    created = await _create(client, address)

    responses = [
        await client.post(MAILBOXES, json={"address": address.upper()}),
        await client.post(MAILBOXES, json={"address": "quokka zoo@example.org"}),
        await client.patch(f"{MAILBOXES}/{created['id']}", json={"rules": [DISCORD_RULE]}),
        await client.post(f"{MAILBOXES}/{created['id']}/sync"),
        await client.patch(f"{MAILBOXES}/{uuid.uuid4()}", json={"active": False}),
    ]
    messages: list[str] = []
    for call in (
        mailboxes.create_mailbox(session, address=address),
        mailboxes.update_mailbox(session, uuid.uuid4(), active=False),
    ):
        with pytest.raises(DomainError) as raised:
            async with session.begin_nested():
                await call
        messages += [str(raised.value), repr(raised.value), "".join(traceback.format_exception(raised.value))]

    output = capsys.readouterr().out
    assert [response.status_code for response in responses] == [409, 422, 200, 202, 404]
    assert output.count("http_request") >= len(responses)
    for logged in (output, caplog.text, *messages, *(response.text for response in responses[:2])):
        assert "quokka" not in logged.casefold()
