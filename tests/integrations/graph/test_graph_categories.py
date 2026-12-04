"""A lesson mailbox's category list: read with each entry's name and colour, extended by one category at a time -
planned in ``dry_run``, never repeated (calendar-categories, decision U and P0-8)."""

import json

import httpx
import pytest

from app.integrations.config import IntegrationMode
from app.integrations.errors import (
    IdentityCheckError,
    IntegrationRejectedError,
    OutcomeUnknownError,
    UnexpectedResponseError,
)
from app.integrations.graph.client import MASTER_CATEGORIES_TEMPLATE, MAX_PAGES, GraphClient
from app.integrations.graph.config import GraphSettings
from app.integrations.graph.credential import TokenCache
from app.integrations.graph.models import MasterCategory
from app.integrations.transport import PlannedRequest
from tests.integrations.graph.fake_graph import (
    DEFAULT_CALENDAR_PATH,
    GRAPH_HOST,
    LOGIN_HOST,
    MASTER_CATEGORIES_PATH,
    ROW_MAILBOX,
    TOKEN_REQUEST,
    FakeGraph,
    collection,
    exception_texts,
)

TOKEN = f"POST {LOGIN_HOST}{TOKEN_REQUEST['path']}"
IDENTITY = f"GET {GRAPH_HOST}{DEFAULT_CALENDAR_PATH}"
READ = f"GET {GRAPH_HOST}{MASTER_CATEGORIES_PATH}"
CREATE = f"POST {GRAPH_HOST}{MASTER_CATEGORIES_PATH}"


@pytest.fixture
def live(settings: GraphSettings) -> GraphSettings:
    return settings.model_copy(update={"mode": IntegrationMode.LIVE})


def connect(settings: GraphSettings, fake: FakeGraph, *, mailbox: str | None = ROW_MAILBOX):
    return GraphClient.connect(
        settings, mailbox=mailbox, transport=fake.transport, tokens=TokenCache(), sleep=fake.sleep
    )


def category(name: str, color: str, index: int = 0) -> dict[str, str]:
    return {"id": f"00000000-0000-4000-8000-00000000000{index}", "displayName": name, "color": color}


async def test_the_list_maps_each_entry_to_its_name_and_colour(settings, fake_graph: FakeGraph):
    fake_graph.on(
        "GET",
        MASTER_CATEGORIES_PATH,
        collection([category("Discord", "preset4"), category("Abgesagt", "preset12", 1), category("Ohne", "none", 2)]),
    )

    async with connect(settings, fake_graph) as client:
        categories = await client.master_categories()

    assert fake_graph.sent() == [TOKEN, IDENTITY, READ]
    assert fake_graph.requests[-1].url.query == b""
    assert categories == [
        MasterCategory(name="Discord", color="preset4"),
        MasterCategory(name="Abgesagt", color="preset12"),
        MasterCategory(name="Ohne", color="none"),
    ]
    assert set(MasterCategory.model_fields) == {"name", "color"}
    assert all("Discord" not in text for text in (repr(categories), str(categories[0])))
    assert "preset4" in repr(categories[0])


async def test_the_list_follows_its_pages_and_is_refused_after_max_pages(settings, fake_graph: FakeGraph):
    endless = f"https://{GRAPH_HOST}{MASTER_CATEGORIES_PATH}?$skiptoken=SyntheticCategories"
    fake_graph.on("GET", MASTER_CATEGORIES_PATH, collection([category("Discord", "preset4")], next_link=endless))

    async with connect(settings, fake_graph) as client:
        with pytest.raises(UnexpectedResponseError, match=f"more than {MAX_PAGES} pages") as raised:
            await client.master_categories()

    assert fake_graph.sent().count(READ) == MAX_PAGES
    assert MASTER_CATEGORIES_TEMPLATE in str(raised.value) and ROW_MAILBOX not in str(raised.value)


async def test_an_entry_without_a_name_names_the_field(settings, fake_graph: FakeGraph):
    fake_graph.on("GET", MASTER_CATEGORIES_PATH, collection([{"id": "x", "color": "preset4"}]))

    async with connect(settings, fake_graph) as client:
        with pytest.raises(UnexpectedResponseError, match="displayName"):
            await client.master_categories()


async def test_a_live_create_sends_exactly_the_name_and_the_colour(live, fake_graph: FakeGraph):
    fake_graph.on("POST", MASTER_CATEGORIES_PATH, httpx.Response(201, json=category("Telefon", "preset7")))

    async with connect(live, fake_graph) as client:
        assert await client.create_category("Telefon", "preset7") is None

    assert fake_graph.sent() == [TOKEN, IDENTITY, CREATE]
    post = fake_graph.requests[-1]
    assert json.loads(post.content) == {"displayName": "Telefon", "color": "preset7"}
    assert post.url.query == b""


async def test_a_dry_run_create_returns_the_planned_request_and_sends_nothing(settings, fake_graph: FakeGraph):
    async with connect(settings, fake_graph) as client:
        planned = await client.create_category("Teams", "preset8")

    assert planned == PlannedRequest(
        "POST", f"https://{GRAPH_HOST}{MASTER_CATEGORIES_PATH}", {"displayName": "Teams", "color": "preset8"}
    )
    assert fake_graph.sent() == [TOKEN, IDENTITY]
    assert ROW_MAILBOX not in repr(planned)


@pytest.mark.parametrize(("name", "color"), [("Teams", "preset25"), ("Teams", "red"), ("Teams", ""), (" ", "none")])
async def test_a_category_graph_would_refuse_is_refused_before_anything_is_sent(live, fake_graph, name, color):
    async with connect(live, fake_graph) as client:
        with pytest.raises(ValueError, match="a category"):
            await client.create_category(name, color)

    assert fake_graph.sent() == [TOKEN, IDENTITY]


async def test_a_throttled_create_is_raised_with_its_retry_after_and_not_repeated(live, fake_graph: FakeGraph):
    throttled = httpx.Response(429, json={"error": {"code": "TooManyRequests"}}, headers={"Retry-After": "3"})
    fake_graph.on("POST", MASTER_CATEGORIES_PATH, throttled, httpx.Response(201, json={}))

    async with connect(live, fake_graph) as client:
        with pytest.raises(IntegrationRejectedError) as raised:
            await client.create_category("Teams", "preset8")

    assert (raised.value.status, raised.value.retry_after) == (429, "3")
    assert fake_graph.sent() == [TOKEN, IDENTITY, CREATE] and fake_graph.sleeps == []


async def test_a_create_that_may_have_arrived_is_an_unknown_outcome(live, fake_graph: FakeGraph):
    fake_graph.on("POST", MASTER_CATEGORIES_PATH, httpx.ReadTimeout(f"timed out {ROW_MAILBOX}"))

    async with connect(live, fake_graph) as client:
        with pytest.raises(OutcomeUnknownError) as raised:
            await client.create_category("Teams", "preset8")

    assert fake_graph.sent() == [TOKEN, IDENTITY, CREATE]
    assert all(ROW_MAILBOX not in text for text in exception_texts(raised.value))


async def test_billing_s_client_reaches_no_category_list(settings, fake_graph: FakeGraph):
    async with connect(settings, fake_graph, mailbox=None) as client:
        with pytest.raises(IdentityCheckError, match="default calendar is not confirmed"):
            await client.master_categories()
        with pytest.raises(IdentityCheckError, match="default calendar is not confirmed"):
            await client.create_category("Teams", "preset8")

    assert not any("masterCategories" in line for line in fake_graph.sent())
