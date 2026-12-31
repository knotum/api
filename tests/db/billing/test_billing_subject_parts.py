"""BIL-54: a subject's sevDesk part is a link in the database, per sevDesk account - through the routes, under two
writers at once, and by the maintainer's `just billing-link-subjects` (billing spec, "Subjects and their parts",
SF5-7). What an unlinked label does to a preview is a row of the blocker table in
``test_billing_invoice_preview_api.py``; a link changed after a preview is in ``test_billing_invoice_create.py``.
"""

import json
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from httpx import AsyncClient
from pydantic import SecretStr
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.billing.params import get_sevdesk, get_sevdesk_account_id
from app.cli import link_subjects
from app.cli.billing_backfill import MappingRefusedError
from app.core.db import Database
from app.core.db.models import Subject, SubjectPart
from app.integrations.config import IntegrationAccount, IntegrationMode
from app.integrations.sevdesk.config import SevdeskSettings
from app.main import app
from app.services.billing import subject_parts
from app.services.billing.errors import SubjectPartChangedError
from app.services.billing.sevdesk import sevdesk_connect
from app.services.crm import subjects
from tests.db.auth.overlap import overlapping
from tests.db.billing.subject_support import link_parts
from tests.integrations.sevdesk.fake_sevdesk import ACCOUNT_ID, TOKEN, FakeSevdesk, objects, page, recorded

pytestmark = pytest.mark.db

MATHE, OTHER = 31, 32
UNLISTED = 99


def _settings(expected_account_id: int = ACCOUNT_ID) -> SevdeskSettings:
    return SevdeskSettings(
        _env_file=None,
        mode=IntegrationMode.DRY_RUN,
        account=IntegrationAccount.TRIAL,
        token=SecretStr(TOKEN),
        expected_account_id=expected_account_id,
    )


@pytest.fixture
def fake() -> FakeSevdesk:
    """sevDesk listing two parts, shaped as the recorded listing's first."""
    [template, *_] = recorded("discovery-07")["response"]["body"]["objects"]
    fake = FakeSevdesk()
    parts = {OTHER: "englisch-Online", MATHE: "Mathe-Online"}
    fake.on("GET", "/Part", page([{**template, "id": str(id_), "name": name} for id_, name in parts.items()]))
    return fake


@pytest.fixture
def api(client: AsyncClient, fake: FakeSevdesk) -> AsyncClient:
    """``client`` with the synthetic sevDesk, in ``dry_run``; its teardown clears the overrides."""
    app.dependency_overrides[get_sevdesk] = lambda: sevdesk_connect(_settings(), transport=fake.transport)
    app.dependency_overrides[get_sevdesk_account_id] = lambda: ACCOUNT_ID
    return client


async def _links(session: AsyncSession) -> set[tuple[int, int, int]]:
    rows = await session.execute(select(SubjectPart.sevdesk_account_id, SubjectPart.subject_id, SubjectPart.part_id))
    return {(account, subject, part) for account, subject, part in rows}


async def _put(api: AsyncClient, subject_id: int, part_id: int, expected: int | None) -> httpx.Response:
    body = {"part_id": str(part_id), "expected_part_id": None if expected is None else str(expected)}
    return await api.put(f"/subject-parts/{subject_id}", json=body)


async def test_a_new_subject_is_listed_unlinked_and_billable_from_its_link_until_it_is_removed(
    api: AsyncClient, session: AsyncSession, fake: FakeSevdesk
):
    """Without a restart, and without sevDesk but for the link itself. Another account's link neither shows nor goes."""
    [physik] = await link_parts(session, {"Physik": OTHER})
    mathe = (await subjects.create_subject(session, title="mathe")).id
    await link_parts(session, {"mathe": 77}, account_id=ACCOUNT_ID + 1)

    async def state() -> tuple[list[Any], list[str]]:
        listed = (await api.get("/subject-parts")).json()
        assert listed["total"] == 2
        billable = (await api.get("/subjects")).json()
        return [(i["subject_id"], i["title"], i["part_id"]) for i in listed["items"]], [
            i["label"] for i in billable["items"]
        ]

    assert await state() == ([(mathe, "mathe", None), (physik, "Physik", "32")], ["Physik"])
    assert fake.sent() == []

    linked = await _put(api, mathe, MATHE, None)
    assert (linked.status_code, linked.json()) == (200, {"subject_id": mathe, "title": "mathe", "part_id": "31"})
    assert fake.sent() == ["GET /SevClient", "GET /Part"]
    assert await state() == ([(mathe, "mathe", "31"), (physik, "Physik", "32")], ["Physik", "mathe"])

    for _ in range(2):
        assert (await api.delete(f"/subject-parts/{mathe}")).status_code == 204
    assert await state() == ([(mathe, "mathe", None), (physik, "Physik", "32")], ["Physik"])
    assert await _links(session) == {(ACCOUNT_ID, physik, OTHER), (ACCOUNT_ID + 1, mathe, 77)}


async def test_the_parts_come_from_sevdesk_by_name_in_pages(api: AsyncClient):
    first = (await api.get("/sevdesk-parts", params={"limit": 1})).json()
    second = (await api.get("/sevdesk-parts", params={"limit": 1, "offset": 1})).json()

    assert (first["total"], first["items"]) == (2, [{"id": "32", "name": "englisch-Online"}])
    assert (second["total"], second["items"]) == (2, [{"id": "31", "name": "Mathe-Online"}])


def _healthy(fake: FakeSevdesk) -> None:
    pass


def _another_account(fake: FakeSevdesk) -> None:
    fake.on("GET", "/SevClient", objects([{"id": "4712", "objectName": "SevClient", "name": "Example TRIAL"}]))


def _parts_unreadable(fake: FakeSevdesk) -> None:
    fake.on("GET", "/Part", httpx.Response(503))


@pytest.mark.parametrize(
    ("sevdesk", "part_id", "expected", "answer"),
    [
        (_healthy, UNLISTED, OTHER, (422, "sevdesk_part_unknown")),
        (_healthy, MATHE, None, (409, "subject_part_changed")),
        (_healthy, MATHE, UNLISTED, (409, "subject_part_changed")),
        (_another_account, MATHE, OTHER, (502, "sevdesk_refused")),
        (_parts_unreadable, MATHE, OTHER, (502, "sevdesk_unavailable")),
        (_healthy, MATHE, OTHER, (200, None)),
        (_healthy, OTHER, None, (200, None)),
    ],
    ids=["part unknown", "linked meanwhile", "changed meanwhile", "another account", "unreadable", "change", "retry"],
)
async def test_a_link_is_stored_only_for_a_listed_part_over_the_one_the_caller_saw(
    api: AsyncClient,
    session: AsyncSession,
    fake: FakeSevdesk,
    sevdesk: Callable[[FakeSevdesk], None],
    part_id: int,
    expected: int | None,
    answer: tuple[int, str | None],
):
    [subject_id] = await link_parts(session, {"Mathe": OTHER})
    sevdesk(fake)

    response = await _put(api, subject_id, part_id, expected)

    assert (response.status_code, response.json().get("code")) == answer
    assert await _links(session) == {(ACCOUNT_ID, subject_id, part_id if answer[0] == 200 else OTHER)}


@pytest.fixture
async def committed_subject(db: Database) -> AsyncIterator[int]:
    async with db.session() as setup:
        subject_id = (await subjects.create_subject(setup, title="Synthetic subject")).id
    try:
        yield subject_id
    finally:
        async with db.session() as cleanup:
            await cleanup.execute(delete(Subject).where(Subject.id == subject_id))


async def test_of_two_writers_that_saw_no_link_the_second_is_refused(db: Database, committed_subject: int):
    async def link(session: AsyncSession, part_id: int) -> None:
        await subject_parts.store_link(session, ACCOUNT_ID, committed_subject, part_id=part_id, expected_part_id=None)

    second = await overlapping(db, lambda s: link(s, MATHE), lambda s: link(s, OTHER))

    assert isinstance(second.exception(), SubjectPartChangedError)

    async with db.session(write=False) as session:
        assert (ACCOUNT_ID, committed_subject, MATHE) in await _links(session)


# --- just billing-link-subjects ---


async def _command(session: AsyncSession, fake: FakeSevdesk, links: dict[str, int], *, apply: bool) -> list[str]:
    connect = sevdesk_connect(_settings(), transport=fake.transport)
    return await link_subjects.link_subjects(session, connect, links, apply=apply)


async def test_the_command_adds_the_links_only_with_apply_and_a_second_run_changes_nothing(
    session: AsyncSession, fake: FakeSevdesk
):
    [englisch] = await link_parts(session, {"Englisch": OTHER})
    mathe = (await subjects.create_subject(session, title="Mathe")).id
    links = {"Mathe": MATHE, "Englisch": OTHER}
    before = await _links(session)

    assert await _command(session, fake, links, apply=False) == ["links: 1 to add, 1 unchanged"]
    assert await _links(session) == before
    assert await _command(session, fake, links, apply=True) == ["links: 1 added, 1 unchanged"]
    assert await _command(session, fake, links, apply=True) == ["links: 0 added, 2 unchanged"]
    assert await _links(session) == {(ACCOUNT_ID, englisch, OTHER), (ACCOUNT_ID, mathe, MATHE)}


@pytest.mark.parametrize(
    ("label", "part_id", "reason"),
    [
        ("mathe", MATHE, link_subjects.Reason.NO_SUBJECT),
        ("Mathe", UNLISTED, link_subjects.Reason.NO_PART),
        ("Englisch", MATHE, link_subjects.Reason.LINKED_ELSEWHERE),
    ],
)
async def test_one_problem_refuses_the_whole_file(
    session: AsyncSession, fake: FakeSevdesk, label: str, part_id: int, reason: str
):
    await link_parts(session, {"Englisch": OTHER})
    for title in ("Mathe", "Physik"):
        await subjects.create_subject(session, title=title)
    before = await _links(session)

    with pytest.raises(MappingRefusedError, match=f"{label}: {reason}"):
        await _command(session, fake, {"Physik": OTHER, label: part_id}, apply=True)
    assert await _links(session) == before


@pytest.mark.parametrize(
    ("text", "links"),
    [
        ('{" Mathe": 31, "Englisch": 32}', {"Mathe": 31, "Englisch": 32}),
        ('{"Mathe": 31, "Mathe": 32}', None),
        ('{"Mathe": 31, " Mathe": 32}', None),
        ('{"Mathe": 0}', None),
        ('{"Mathe": {"id": 31}}', None),
        ('["Mathe"]', None),
        ("{}", None),
        ("Mathe=31", None),
    ],
)
def test_the_file_is_one_object_of_distinct_labels(tmp_path: Path, text: str, links: dict[str, int] | None):
    path = tmp_path / "parts.json"
    path.write_text(text)

    if links is not None:
        assert link_subjects.read_links(str(path)) == links == json.loads(text.replace(" M", "M"))
        return
    with pytest.raises(MappingRefusedError) as refused:
        link_subjects.read_links(str(path))
    assert "31" not in str(refused.value)


async def test_the_command_commits_only_with_apply_and_names_no_url_when_it_fails(
    db: Database, db_url: str, committed_subject: int, fake: FakeSevdesk, tmp_path: Path, monkeypatch, capsys
):
    path = tmp_path / "parts.json"
    path.write_text(json.dumps({"Synthetic subject": MATHE}))
    settings = SimpleNamespace(db=SimpleNamespace(url=db_url), sevdesk=_settings())
    monkeypatch.setattr(link_subjects, "get_settings", lambda: settings)
    monkeypatch.setattr(link_subjects, "sevdesk_connect", lambda s: sevdesk_connect(s, transport=fake.transport))

    async def stored() -> set[tuple[int, int, int]]:
        async with db.session(write=False) as session:
            return {link for link in await _links(session) if link[1] == committed_subject}

    await link_subjects.run(str(path), apply=False)
    assert await stored() == set()
    await link_subjects.run(str(path), apply=True)
    assert await stored() == {(ACCOUNT_ID, committed_subject, MATHE)}
    assert "written in one transaction" in capsys.readouterr().out

    settings.db.url = "postgresql+asyncpg://synthetic:secret-pw-4711@127.0.0.1:1/none"
    with pytest.raises(SystemExit) as failed:
        await link_subjects.run(str(path), apply=True)
    assert "secret-pw-4711" not in str(failed.value)
    assert "127.0.0.1" not in str(failed.value)


def test_an_agent_session_is_refused_before_anything_is_read(monkeypatch):
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setattr("sys.argv", ["link_subjects", "/nonexistent.json", "--apply"])

    with pytest.raises(SystemExit, match="never runs in an agent session"):
        link_subjects.main()
