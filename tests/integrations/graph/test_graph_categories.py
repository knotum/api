"""A lesson mailbox's category list: read with each entry's name and colour, extended by one valid category at a time
(calendar-categories, decision U and P0-8); the create's request and outcomes are in ``test_graph_writes.py``."""

import pytest

from app.integrations.config import IntegrationMode
from app.integrations.errors import UnexpectedResponseError
from app.integrations.graph.client import MASTER_CATEGORIES_TEMPLATE, MAX_PAGES, GraphClient
from app.integrations.graph.config import GraphSettings
from app.integrations.graph.credential import TokenCache
from app.integrations.graph.models import MasterCategory
from tests.integrations.graph.fake_graph import (
    DEFAULT_CALENDAR_PATH,
    GRAPH_HOST,
    LOGIN_HOST,
    MASTER_CATEGORIES_PATH,
    ROW_MAILBOX,
    TOKEN_REQUEST,
    FakeGraph,
    collection,
)

TOKEN = f"POST {LOGIN_HOST}{TOKEN_REQUEST['path']}"
IDENTITY = f"GET {GRAPH_HOST}{DEFAULT_CALENDAR_PATH}"
READ = f"GET {GRAPH_HOST}{MASTER_CATEGORIES_PATH}"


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


@pytest.mark.parametrize(("name", "color"), [("Teams", "preset25"), ("Teams", "red"), ("Teams", ""), (" ", "none")])
async def test_a_category_graph_would_refuse_is_refused_before_anything_is_sent(live, fake_graph, name, color):
    async with connect(live, fake_graph) as client:
        with pytest.raises(ValueError, match="a category"):
            await client.create_category(name, color)

    assert fake_graph.sent() == [TOKEN, IDENTITY]
