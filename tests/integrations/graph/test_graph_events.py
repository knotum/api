"""A client for a lesson mailbox row: decision T first, then one event read with the tagging's fields and one write
of its categories - planned in ``dry_run``, never repeated, its id one path segment (calendar-categories, P0-7)."""

import asyncio
import json
from urllib.parse import quote

import httpx
import pytest

from app.core.logging import LogFormat, LoggingSettings, LogLevel, configure_logging
from app.integrations.config import IntegrationMode
from app.integrations.errors import (
    IdentityCheckError,
    IntegrationError,
    IntegrationRefusedError,
    IntegrationRejectedError,
    IntegrationUnavailableError,
    OutcomeUnknownError,
    UnexpectedResponseError,
)
from app.integrations.graph.client import (
    DEFAULT_CALENDAR_TEMPLATE,
    EVENT_TEMPLATE,
    EXCEPTION_OCCURRENCES,
    READ_DEADLINE_SECONDS,
    TAGGING_FIELDS,
    GraphClient,
)
from app.integrations.graph.config import GraphSettings
from app.integrations.graph.credential import TokenCache
from app.integrations.graph.models import EventException, EventType, TaggingEvent
from app.integrations.transport import PlannedRequest
from tests.integrations.graph.fake_graph import (
    CALENDARS,
    DEFAULT_CALENDAR_PATH,
    EVENT_ID,
    EVENTS_PATH,
    GRAPH_HOST,
    LOCATION,
    LOGIN_HOST,
    MAILBOX,
    ROW_MAILBOX,
    SUBJECT,
    TOKEN_REQUEST,
    WINDOW,
    FakeGraph,
    default_calendar,
    exception_texts,
    graph_event,
)

TOKEN = f"POST {LOGIN_HOST}{TOKEN_REQUEST['path']}"
IDENTITY = f"GET {GRAPH_HOST}{DEFAULT_CALENDAR_PATH}"
EVENT_PATH = f"{EVENTS_PATH}/{EVENT_ID}"
READ = f"GET {GRAPH_HOST}{EVENT_PATH}"
WRITE = f"PATCH {GRAPH_HOST}{EVENT_PATH}"
PRIVATE = (EVENT_ID, ROW_MAILBOX, SUBJECT, LOCATION)
"""What no log line, error or ``repr`` may hold."""


@pytest.fixture
def live(settings: GraphSettings) -> GraphSettings:
    """``live`` on the fake's ``httpx.MockTransport``, which reaches no network (ADR 0011, point 8)."""
    return settings.model_copy(update={"mode": IntegrationMode.LIVE})


def connect(settings: GraphSettings, fake: FakeGraph, *, mailbox: str | None = ROW_MAILBOX):
    return GraphClient.connect(
        settings, mailbox=mailbox, transport=fake.transport, tokens=TokenCache(), sleep=fake.sleep
    )


async def read_event(settings: GraphSettings, fake: FakeGraph, *, with_exceptions: bool = False) -> TaggingEvent | None:
    async with connect(settings, fake) as client:
        return await client.get_event(EVENT_ID, with_exceptions=with_exceptions)


async def write_categories(settings: GraphSettings, fake: FakeGraph, event_id: str = EVENT_ID) -> object:
    async with connect(settings, fake) as client:
        return await client.set_categories(event_id, ["Teams"])


def throttled(retry_after: str) -> httpx.Response:
    return httpx.Response(429, json={"error": {"code": "TooManyRequests"}}, headers={"Retry-After": retry_after})


def assert_names_nothing(texts: list[str]) -> None:
    for text in texts:
        for private in PRIVATE:
            assert private not in text


# --- decision T: the default calendar's owner, before anything else ---


async def test_the_default_calendar_is_confirmed_before_the_event_is_read(settings, fake_graph: FakeGraph):
    event = await read_event(settings, fake_graph)

    assert fake_graph.sent() == [TOKEN, IDENTITY, READ]
    identity = fake_graph.requests[1]
    assert dict(identity.url.params) == {"$select": "id,owner"}
    assert event is not None and event.id == EVENT_ID


async def test_an_owner_in_other_letter_case_is_the_same_mailbox(settings, fake_graph: FakeGraph):
    fake_graph.on("GET", DEFAULT_CALENDAR_PATH, default_calendar(ROW_MAILBOX.upper()))

    await read_event(settings, fake_graph)

    assert fake_graph.sent() == [TOKEN, IDENTITY, READ]


@pytest.mark.parametrize(
    "calendar",
    [
        default_calendar("someone-else@example.org"),
        default_calendar(f"{ROW_MAILBOX}.example.net"),
        default_calendar(...),
        default_calendar(None),
        default_calendar({"name": "Synthetic Owner"}),
        default_calendar({"name": "Synthetic Owner", "address": ""}),
        default_calendar({"name": "Synthetic Owner", "address": None}),
        httpx.Response(403, json={"error": {"code": "ErrorAccessDenied", "message": f"no access to {ROW_MAILBOX}"}}),
        httpx.Response(404, json={"error": {"code": "ErrorItemNotFound"}}),
        httpx.Response(500, json={"error": {"code": "InternalServerError"}}),
        httpx.ConnectError(f"refused for {ROW_MAILBOX}"),
        httpx.Response(200, json={"owner": {"address": ROW_MAILBOX}}),
        httpx.Response(200, content=b"not json"),
    ],
    ids=[
        "another-owner",
        "owner-with-a-suffix",
        "no-owner",
        "null-owner",
        "owner-without-address",
        "empty-address",
        "null-address",
        "403",
        "404",
        "500",
        "transport-error",
        "no-id",
        "no-json",
    ],
)
async def test_a_default_calendar_that_is_not_the_mailbox_s_stops_before_any_other_call(
    settings, fake_graph: FakeGraph, calendar
):
    fake_graph.on("GET", DEFAULT_CALENDAR_PATH, calendar)

    with pytest.raises(IdentityCheckError) as raised:
        async with connect(settings, fake_graph) as client:
            await client.get_event(EVENT_ID)

    assert fake_graph.sent() == [TOKEN, IDENTITY]
    assert_names_nothing(exception_texts(raised.value))


async def test_the_mailbox_comes_from_the_argument_never_from_graph_mailbox(settings, fake_graph: FakeGraph):
    await read_event(settings, fake_graph)

    graph = [request for request in fake_graph.requests if request.url.host == GRAPH_HOST]
    assert len(graph) == 2
    for request in graph:
        assert request.url.raw_path.startswith(f"/v1.0/users/{ROW_MAILBOX}/".encode())
        assert MAILBOX not in str(request.url)
    assert f"GET {GRAPH_HOST}{CALENDARS['request']['path']}" not in fake_graph.sent()


async def test_a_mailbox_row_needs_neither_graph_mailbox_nor_the_calendar_name(settings, fake_graph: FakeGraph):
    bare = settings.model_copy(update={"mailbox": None, "calendar_name": None})

    assert await read_event(bare, fake_graph) is not None
    assert fake_graph.sent() == [TOKEN, IDENTITY, READ]


@pytest.mark.parametrize("mailbox", ["", "no-address", "a/b@example.org", "a@example.org?x", "a b@example.org"])
async def test_a_mailbox_that_is_no_address_is_refused_before_anything_is_sent(settings, fake_graph, mailbox):
    with pytest.raises(IdentityCheckError, match="not one e-mail address"):
        async with connect(settings, fake_graph, mailbox=mailbox):
            pass

    assert fake_graph.requests == []


async def test_billing_s_client_reaches_no_event(settings, fake_graph: FakeGraph):
    async with connect(settings, fake_graph, mailbox=None) as client:
        await client.calendar_view(*WINDOW)
        with pytest.raises(IdentityCheckError, match="default calendar is not confirmed"):
            await client.get_event(EVENT_ID)
        with pytest.raises(IdentityCheckError, match="default calendar is not confirmed"):
            await client.set_categories(EVENT_ID, ["Teams"])

    assert not any("/events/" in line for line in fake_graph.sent())
    assert f"GET {GRAPH_HOST}{CALENDARS['request']['path']}" in fake_graph.sent()
    assert IDENTITY not in fake_graph.sent()


# --- the tagging read ---


async def test_the_read_asks_for_exactly_the_tagging_fields(settings, fake_graph: FakeGraph):
    event = await read_event(settings, fake_graph)

    request = fake_graph.requests[-1]
    assert dict(request.url.params) == {
        "$select": "id,type,subject,categories,isOnlineMeeting,onlineMeetingProvider,location,seriesMasterId"
    }
    assert ",".join(TAGGING_FIELDS) == request.url.params["$select"]
    assert event == TaggingEvent(
        id=EVENT_ID,
        type=EventType.SINGLE_INSTANCE,
        subject=SUBJECT,
        categories=(),
        is_online_meeting=True,
        online_meeting_provider="teamsForBusiness",
        location=LOCATION,
    )


async def test_a_master_s_read_asks_its_exceptions_for_id_and_categories_only(settings, fake_graph: FakeGraph):
    exception = graph_event(id="AAMkSyntheticException==", type="exception", categories=["Abgesagt"])
    master = graph_event(type="seriesMaster", isOnlineMeeting=False, exceptionOccurrences=[exception])
    fake_graph.on("GET", EVENT_PATH, httpx.Response(200, json=master))

    event = await read_event(settings, fake_graph, with_exceptions=True)

    request = fake_graph.requests[-1]
    assert dict(request.url.params) == {
        "$select": ",".join(TAGGING_FIELDS),
        "$expand": "exceptionOccurrences($select=id,categories)",
    }
    assert event is not None and event.exception_occurrences == (
        EventException(id="AAMkSyntheticException==", categories=("Abgesagt",)),
    )
    assert set(EventException.model_fields) == {"id", "categories"}


async def test_an_expanded_read_without_its_exceptions_is_unexpected(settings, fake_graph: FakeGraph):
    fake_graph.on("GET", EVENT_PATH, httpx.Response(200, json=graph_event(type="seriesMaster")))

    with pytest.raises(UnexpectedResponseError, match=EXCEPTION_OCCURRENCES):
        await read_event(settings, fake_graph, with_exceptions=True)


@pytest.mark.parametrize("with_exceptions", [True, False])
async def test_a_master_whose_exceptions_are_paged_is_refused_never_cut_short(
    settings, fake_graph: FakeGraph, with_exceptions: bool
):
    exception = {"id": "AAMkSyntheticException==", "categories": []}
    master = graph_event(
        type="seriesMaster",
        exceptionOccurrences=[exception],
        **{"exceptionOccurrences@odata.nextLink": f"https://{GRAPH_HOST}{EVENT_PATH}?$skip=1"},
    )
    fake_graph.on("GET", EVENT_PATH, httpx.Response(200, json=master))

    with pytest.raises(UnexpectedResponseError, match="paged") as raised:
        await read_event(settings, fake_graph, with_exceptions=with_exceptions)

    assert fake_graph.sent() == [TOKEN, IDENTITY, READ]
    assert_names_nothing(exception_texts(raised.value))


async def test_a_vanished_event_is_none(settings, fake_graph: FakeGraph):
    fake_graph.on("GET", EVENT_PATH, httpx.Response(404, json={"error": {"code": "ErrorItemNotFound"}}))

    assert await read_event(settings, fake_graph) is None
    assert fake_graph.sent() == [TOKEN, IDENTITY, READ]


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (400, IntegrationRejectedError),
        (403, IntegrationRejectedError),
        (410, IntegrationRejectedError),
        (500, IntegrationUnavailableError),
        (503, IntegrationUnavailableError),
    ],
)
async def test_any_other_failed_read_raises(settings, fake_graph: FakeGraph, status: int, error):
    fake_graph.on("GET", EVENT_PATH, httpx.Response(status, json={"error": {"code": "Synthetic"}}))

    with pytest.raises(error) as raised:
        await read_event(settings, fake_graph)

    assert raised.value.status == status
    assert fake_graph.sent() == [TOKEN, IDENTITY, READ]


async def test_a_throttled_read_is_repeated_as_asked(settings, fake_graph: FakeGraph):
    fake_graph.on("GET", EVENT_PATH, throttled("2"), httpx.Response(200, json=graph_event()))

    assert await read_event(settings, fake_graph) is not None
    assert fake_graph.sleeps == [2] and fake_graph.sent() == [TOKEN, IDENTITY, READ, READ]


@pytest.mark.parametrize(
    "changes",
    [
        {"seriesMasterId": ...},
        {"seriesMasterId": None},
        {"onlineMeetingProvider": None},
        {"onlineMeetingProvider": "unknown"},
        {"location": None},
        {"location": {}},
        {"location": {"displayName": None}},
        {"subject": None},
        {"subject": ...},
    ],
)
async def test_the_model_accepts_what_graph_may_omit_or_leave_empty(settings, fake_graph: FakeGraph, changes):
    fake_graph.on("GET", EVENT_PATH, httpx.Response(200, json=graph_event(**changes)))

    event = await read_event(settings, fake_graph)

    assert event is not None and event.categories == () and event.exception_occurrences is None


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"categories": ...}, "categories"),
        ({"categories": None}, "categories"),
        ({"categories": SUBJECT}, "categories"),
        ({"isOnlineMeeting": ...}, "isOnlineMeeting"),
        ({"isOnlineMeeting": None}, "isOnlineMeeting"),
        ({"onlineMeetingProvider": ...}, "onlineMeetingProvider"),
        ({"location": ...}, "location"),
        ({"type": SUBJECT}, "type"),
        ({"id": ...}, "id"),
        ({"subject": [SUBJECT]}, "subject"),
        ({"location": [LOCATION]}, "location"),
        ({"exceptionOccurrences": [{"id": EVENT_ID, "subject": SUBJECT}]}, "exceptionOccurrences.0.categories"),
    ],
)
async def test_a_rejected_event_names_the_field_never_the_value(settings, fake_graph: FakeGraph, changes, field):
    fake_graph.on("GET", EVENT_PATH, httpx.Response(200, json=graph_event(**changes)))

    with pytest.raises(UnexpectedResponseError) as raised:
        await read_event(settings, fake_graph)

    assert f"'{field}'" in str(raised.value) and EVENT_TEMPLATE in str(raised.value)
    assert_names_nothing(exception_texts(raised.value))


def test_the_tagging_model_hides_ids_subject_and_location_from_repr():
    event = TaggingEvent.model_validate(
        graph_event(seriesMasterId=EVENT_ID, exceptionOccurrences=[{"id": EVENT_ID, "categories": []}])
    )

    assert_names_nothing([repr(event), str(event)])


# --- the write ---


async def test_a_dry_run_write_returns_the_planned_request_and_sends_nothing(settings, fake_graph: FakeGraph):
    planned = await write_categories(settings, fake_graph)

    url = f"https://{GRAPH_HOST}{EVENTS_PATH}/{quote(EVENT_ID, safe='')}"
    assert planned == PlannedRequest("PATCH", url, {"categories": ["Teams"]})
    assert fake_graph.sent() == [TOKEN, IDENTITY]


async def test_a_live_write_sends_one_patch_with_only_the_categories(live, fake_graph: FakeGraph):
    fake_graph.on("PATCH", EVENT_PATH, httpx.Response(200, json=graph_event(categories=["Teams"])))

    assert await write_categories(live, fake_graph) is None

    assert fake_graph.sent() == [TOKEN, IDENTITY, WRITE]
    patch = fake_graph.requests[-1]
    assert json.loads(patch.content) == {"categories": ["Teams"]}
    assert patch.headers["Content-Type"] == "application/json"
    assert patch.url.query == b"" and "If-Match" not in patch.headers


async def test_a_throttled_write_is_raised_with_its_retry_after_and_not_repeated(live, fake_graph: FakeGraph):
    fake_graph.on("PATCH", EVENT_PATH, throttled("7"), httpx.Response(200, json={}))

    with pytest.raises(IntegrationRejectedError) as raised:
        await write_categories(live, fake_graph)

    assert (raised.value.status, raised.value.retry_after) == (429, "7")
    assert fake_graph.sent() == [TOKEN, IDENTITY, WRITE] and fake_graph.sleeps == []


@pytest.mark.parametrize(
    "failure",
    [httpx.ReadTimeout("timed out"), httpx.RemoteProtocolError("closed"), httpx.Response(500), httpx.Response(503)],
    ids=["read-timeout", "protocol-error", "500", "503"],
)
async def test_a_write_that_may_have_arrived_is_an_unknown_outcome_sent_once(live, fake_graph: FakeGraph, failure):
    fake_graph.on("PATCH", EVENT_PATH, failure, httpx.Response(200, json={}))

    with pytest.raises(OutcomeUnknownError):
        await write_categories(live, fake_graph)

    assert fake_graph.sent() == [TOKEN, IDENTITY, WRITE]


@pytest.mark.parametrize("categories", [[], (), "Teams"])
async def test_a_write_sets_at_least_one_category_and_takes_no_bare_string(settings, fake_graph, categories):
    async with connect(settings, fake_graph) as client:
        with pytest.raises(ValueError, match="never clears the list"):
            await client.set_categories(EVENT_ID, categories)

    assert fake_graph.sent() == [TOKEN, IDENTITY]


async def test_no_write_starts_without_time_left(live, fake_graph: FakeGraph):
    now = [1000.0]

    async with GraphClient.connect(
        live, mailbox=ROW_MAILBOX, transport=fake_graph.transport, tokens=TokenCache(), clock=lambda: now[0]
    ) as client:
        now[0] += READ_DEADLINE_SECONDS
        with pytest.raises(IntegrationUnavailableError, match="was not sent: the block passed its deadline"):
            await client.set_categories(EVENT_ID, ["Teams"])

    assert fake_graph.sent() == [TOKEN, IDENTITY]


async def test_a_write_cut_at_the_deadline_is_an_unknown_outcome(live, fake_graph: FakeGraph):
    times = iter([1000.0])  # the deadline starts at 1000 s; every later reading is 50 ms before it

    def clock() -> float:
        return next(times, 1000.0 + READ_DEADLINE_SECONDS - 0.05)

    async def hanging_patch(request: httpx.Request) -> httpx.Response:
        if request.method == "PATCH":
            fake_graph.requests.append(request)
            await asyncio.sleep(10)
        return fake_graph(request)

    async def write() -> None:
        async with GraphClient.connect(
            live, mailbox=ROW_MAILBOX, transport=httpx.MockTransport(hanging_patch), tokens=TokenCache(), clock=clock
        ) as client:
            await client.set_categories(EVENT_ID, ["Teams"])

    with pytest.raises(OutcomeUnknownError, match="outcome is unknown") as raised:
        await asyncio.wait_for(write(), timeout=5)

    assert fake_graph.sent() == [TOKEN, IDENTITY, WRITE]
    assert_names_nothing(exception_texts(raised.value))


# --- hostile event ids: an allowlist, one segment ---

ALLOWED_IDS = {
    "slash": "a/b",
    "base64": "AAMk+/=",
    "url-safe": "AAMk-_==",
    "slashes-only": "//",
    "one": "A",
    "512": "A" * 511 + "=",
}
REFUSED_IDS = {
    "empty": "",
    "dot": ".",
    "dot-dot": "..",
    "dot-slash": "../x",
    "inner-dot": "a.b",
    "percent": "50%",
    "encoded-slash": "%2F",
    "encoded-dots": "%2E%2E",
    "backslash": "a\\b",
    "space": "a b",
    "question-mark": "a?b",
    "hash": "a#b",
    "non-ascii": "Ünïcødé",
    "full-width-dots": "\uff0e\uff0e",
    "lone-surrogate": "a\ud800b",
    "nul": "a\x00b",
    "newline": "a\nb",
    "tab": "a\tb",
    "delete": "a\x7fb",
    "513": "A" * 513,
    "65k": "A" * 65536,
}


def target_of(request: httpx.Request) -> bytes:
    """The raw path's last segment, after the row mailbox's events collection - asserting that it is that."""
    raw = request.url.raw_path.split(b"?")[0]
    collection = f"/v1.0/users/{ROW_MAILBOX}/events/".encode()
    assert raw.startswith(collection)
    assert raw.count(b"/") == collection.count(b"/") == EVENT_PATH.count("/")
    return raw.removeprefix(collection)


@pytest.mark.parametrize("event_id", ALLOWED_IDS.values(), ids=ALLOWED_IDS.keys())
async def test_an_event_id_is_one_segment_of_the_events_collection(live, fake_graph: FakeGraph, event_id: str):
    fake_graph.on("PATCH", f"{EVENTS_PATH}/{event_id}", httpx.Response(200, json={}))

    async with connect(live, fake_graph) as client:
        await client.get_event(event_id)
        await client.set_categories(event_id, ["Teams"])

    read, write = fake_graph.requests[2:]
    assert (read.method, write.method) == ("GET", "PATCH")
    for request in (read, write):
        assert target_of(request) == quote(event_id, safe="").encode()
    assert read.url.params["$select"] == ",".join(TAGGING_FIELDS) and len(read.url.params) == 1
    assert write.url.query == b""


@pytest.mark.parametrize("event_id", ALLOWED_IDS.values(), ids=ALLOWED_IDS.keys())
async def test_a_planned_write_names_the_same_one_segment(settings, fake_graph: FakeGraph, event_id: str):
    planned = await write_categories(settings, fake_graph, event_id)

    assert isinstance(planned, PlannedRequest)
    assert planned.url == f"https://{GRAPH_HOST}{EVENTS_PATH}/{quote(event_id, safe='')}"


@pytest.mark.parametrize("event_id", REFUSED_IDS.values(), ids=REFUSED_IDS.keys())
@pytest.mark.parametrize("mode", [IntegrationMode.DRY_RUN, IntegrationMode.LIVE])
async def test_an_id_outside_the_alphabet_sends_nothing(settings, fake_graph: FakeGraph, event_id: str, mode):
    async with connect(settings.model_copy(update={"mode": mode}), fake_graph) as client:
        with pytest.raises(IntegrationRefusedError, match="not a Graph id") as read:
            await client.get_event(event_id, with_exceptions=True)
        with pytest.raises(IntegrationRefusedError, match="not a Graph id") as write:
            await client.set_categories(event_id, ["Teams"])

    assert fake_graph.sent() == [TOKEN, IDENTITY]
    for error in (read.value, write.value):
        assert type(error) is IntegrationRefusedError and EVENT_TEMPLATE in str(error)
        # A traceback holds dots and paths of its own: an id of one or two characters is looked for in the message.
        texts = exception_texts(error) if len(event_id) > 2 else [str(error), repr(error)]
        for text in texts:
            assert not event_id or event_id not in text


# --- what a log line, an error and a repr name ---


@pytest.fixture
def restore_logging():
    yield
    configure_logging(LoggingSettings())


async def test_no_log_line_error_or_repr_names_the_event_the_mailbox_a_subject_or_a_location(
    live, restore_logging, capsys, caplog
):
    configure_logging(LoggingSettings(level=LogLevel.DEBUG, format=LogFormat.JSON))
    capsys.readouterr()
    errors: list[IntegrationError] = []
    clients: list[GraphClient] = []
    results: list[object] = []

    async def attempt(setup, call, settings: GraphSettings = live) -> None:
        fake = FakeGraph()
        setup(fake)
        try:
            async with connect(settings, fake) as client:
                clients.append(client)
                results.append(await call(client))
        except IntegrationError as exc:
            errors.append(exc)

    def answer(method: str, *answers):
        return lambda fake: fake.on(method, EVENT_PATH, *answers)

    def get(client: GraphClient):
        return client.get_event(EVENT_ID)

    def patch(client: GraphClient):
        return client.set_categories(EVENT_ID, ["Teams"])

    rejected = httpx.Response(403, json={"error": {"code": "ErrorAccessDenied", "message": f"{SUBJECT} {ROW_MAILBOX}"}})
    await attempt(lambda fake: None, get)
    await attempt(answer("GET", httpx.Response(404)), get)
    await attempt(answer("GET", rejected), get)
    await attempt(answer("GET", httpx.Response(500)), get)
    await attempt(answer("GET", httpx.Response(200, json=graph_event(categories=None))), get)
    await attempt(answer("GET", httpx.ConnectError(f"refused {EVENT_ID}")), get)
    await attempt(lambda fake: fake.on("GET", DEFAULT_CALENDAR_PATH, default_calendar("x@example.org")), get)
    await attempt(lambda fake: fake.on("GET", DEFAULT_CALENDAR_PATH, rejected), get)
    await attempt(answer("PATCH", httpx.Response(200, json=graph_event())), patch)
    await attempt(answer("PATCH", throttled("7")), patch)
    await attempt(answer("PATCH", rejected), patch)
    await attempt(answer("PATCH", httpx.Response(500)), patch)
    await attempt(answer("PATCH", httpx.ReadTimeout(f"timed out {EVENT_ID}")), patch)
    await attempt(lambda fake: None, patch, live.model_copy(update={"mode": IntegrationMode.DRY_RUN}))
    await attempt(lambda fake: None, lambda client: client.get_event(f"{EVENT_ID}.{SUBJECT}"))
    await attempt(lambda fake: None, lambda client: client.set_categories(f"../{EVENT_ID}", ["Teams"]))

    output = capsys.readouterr().out
    assert len(errors) == 12 and len(results) == 4
    assert sum(type(error) is IntegrationRefusedError for error in errors) == 2
    texts = [output, caplog.text, *map(repr, clients), *(text for error in errors for text in exception_texts(error))]
    texts += [repr(result) for result in results]
    assert_names_nothing(texts)
    for template in (DEFAULT_CALENDAR_TEMPLATE, EVENT_TEMPLATE):
        assert f'"{template}"' in output
    lines = [json.loads(line) for line in output.splitlines() if line.startswith("{")]
    assert {"planned", "response"} <= {line.get("outcome") for line in lines}
