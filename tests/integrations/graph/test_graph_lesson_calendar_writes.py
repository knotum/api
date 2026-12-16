"""Billing's lesson-calendar client and an event of its calendar (billing spec, SF2-7; BIL-26, CAL-5, CAL-17): the
categories read and replaced on the confirmed calendar's own path, nothing else of the event, and no other client.
``calendar-week.md``'s CW-3 adds its event writes here. Every value is synthetic."""

import json

import httpx
import pytest

from app.integrations.config import IntegrationMode
from app.integrations.errors import IdentityCheckError, IntegrationRefusedError, UnexpectedResponseError
from app.integrations.graph.client import GraphClient
from app.integrations.graph.config import GraphSettings
from app.integrations.graph.credential import TokenCache
from app.integrations.graph.models import LessonEventCategories
from tests.integrations.graph.fake_graph import (
    CALENDAR_ID,
    CALENDARS,
    EVENT_ID,
    GRAPH_HOST,
    LOGIN_HOST,
    MAILBOX,
    ROW_MAILBOX,
    TOKEN_REQUEST,
    FakeGraph,
    graph_event,
)

LESSON_EVENT_PATH = f"/v1.0/users/{MAILBOX}/calendars/{CALENDAR_ID}/events/{EVENT_ID}"
TOKEN = f"POST {LOGIN_HOST}{TOKEN_REQUEST['path']}"
IDENTITY = f"GET {GRAPH_HOST}{CALENDARS['request']['path']}"


def connect(settings: GraphSettings, fake: FakeGraph, *, mailbox: str | None = None):
    return GraphClient.connect(
        settings, mailbox=mailbox, transport=fake.transport, tokens=TokenCache(), sleep=fake.sleep
    )


async def test_the_lesson_calendar_client_reads_and_replaces_only_categories_on_its_confirmed_calendar_s_path(
    settings: GraphSettings, fake_graph: FakeGraph
):
    """The read asks for the categories alone and keeps the etag; the write sends the list alone, without
    ``If-Match`` until calendar-categories' SP-2 showed Graph honours it."""
    live = settings.model_copy(update={"mode": IntegrationMode.LIVE})
    fake_graph.on("GET", LESSON_EVENT_PATH, httpx.Response(200, json=graph_event(categories=["Teams"])))
    fake_graph.on("PATCH", LESSON_EVENT_PATH, httpx.Response(200, json=graph_event(categories=["Teams", "Abgesagt"])))

    async with connect(live, fake_graph) as client:
        found = await client.lesson_event_categories(EVENT_ID)
        written = await client.set_lesson_event_categories(EVENT_ID, ["Teams", "Abgesagt"])

    assert (found, written) == (LessonEventCategories(categories=("Teams",), etag='W/"SyntheticEtag=="'), None)
    event = f"{GRAPH_HOST}{LESSON_EVENT_PATH}"
    assert fake_graph.sent() == [TOKEN, IDENTITY, f"GET {event}", f"PATCH {event}"]
    read, write = fake_graph.requests[2:]
    assert dict(read.url.params) == {"$select": "categories"}
    assert (json.loads(write.content), "if-match" in write.headers) == ({"categories": ["Teams", "Abgesagt"]}, False)


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (httpx.Response(404, json={"error": {"code": "ErrorItemNotFound"}}), None),
        (httpx.Response(200, json=graph_event(categories=...)), UnexpectedResponseError),
    ],
    ids=["gone", "without-categories"],
)
async def test_a_gone_event_reads_as_none_and_one_without_its_categories_is_refused(
    settings: GraphSettings, fake_graph: FakeGraph, answer: httpx.Response, expected: object
):
    """A read without ``categories`` is never "none": the write after it would drop every category the event has."""
    fake_graph.on("GET", LESSON_EVENT_PATH, answer)

    async with connect(settings, fake_graph) as client:
        if expected is None:
            assert await client.lesson_event_categories(EVENT_ID) is None
        else:
            with pytest.raises(UnexpectedResponseError):
                await client.lesson_event_categories(EVENT_ID)


async def test_a_mailbox_row_client_and_an_id_outside_graph_s_alphabet_reach_no_lesson_calendar_event(
    settings: GraphSettings, fake_graph: FakeGraph
):
    async with connect(settings, fake_graph, mailbox=ROW_MAILBOX) as client:
        for call in (client.lesson_event_categories(EVENT_ID), client.set_lesson_event_categories(EVENT_ID, ["x"])):
            with pytest.raises(IdentityCheckError, match="lesson calendar is not confirmed"):
                await call
    async with connect(settings, fake_graph) as client:
        for call in (client.lesson_event_categories("../a"), client.set_lesson_event_categories("a?b", ["x"])):
            with pytest.raises(IntegrationRefusedError):
                await call

    assert not any("/events" in line for line in fake_graph.sent())
