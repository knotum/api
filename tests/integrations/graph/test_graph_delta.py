"""A lesson mailbox's ``calendarView/delta``: a round read to its end, its items kept as candidates with the tagging's
fields only, its links hostile until checked, an expired round one error of its own (calendar-categories, decisions
Q and R, P0-8)."""

from datetime import UTC, datetime, timedelta, timezone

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
    UnexpectedResponseError,
)
from app.integrations.graph.client import (
    CALENDAR_DELTA_TEMPLATE,
    MAX_DELTA_LINK_LENGTH,
    MAX_PAGES,
    PAGE_SIZE,
    TAGGING_FIELDS,
    DeltaExpiredError,
    GraphClient,
    _delta_link,
)
from app.integrations.graph.config import GraphSettings
from app.integrations.graph.credential import TokenCache
from app.integrations.graph.models import DeltaEvent, DeltaRound, EventType
from tests.integrations.graph.fake_graph import (
    DEFAULT_CALENDAR_PATH,
    DELTA_LINK,
    DELTA_PATH,
    DELTA_TOKEN,
    EVENT_ID,
    GRAPH_HOST,
    LOCATION,
    LOGIN_HOST,
    NEXT_LINK,
    ROW_MAILBOX,
    SKIP_TOKEN,
    SUBJECT,
    TOKEN_REQUEST,
    FakeGraph,
    collection,
    exception_texts,
    graph_event,
    removed,
)

TOKEN = f"POST {LOGIN_HOST}{TOKEN_REQUEST['path']}"
IDENTITY = f"GET {GRAPH_HOST}{DEFAULT_CALENDAR_PATH}"
DELTA = f"GET {GRAPH_HOST}{DELTA_PATH}"
START = datetime(2026, 11, 23, 1, 0, tzinfo=timezone(timedelta(hours=1)))
END = datetime(2027, 11, 30, tzinfo=UTC)
MASTER_ID = "AAMkSyntheticMasterId9b=="
BODY = "Synthetic body text of the lesson"
ATTENDEE = "synthia.attendee@example.org"
ORGANIZER = "synthia.organizer@example.org"
OTHER_MAILBOX = "synthetic-other-row@example.org"
PRIVATE = (EVENT_ID, MASTER_ID, ROW_MAILBOX, SUBJECT, LOCATION, SKIP_TOKEN, DELTA_TOKEN, BODY, ATTENDEE, ORGANIZER)
"""What no log line, error or ``repr`` may hold."""


def connect(settings: GraphSettings, fake: FakeGraph, *, mailbox: str | None = ROW_MAILBOX):
    return GraphClient.connect(
        settings, mailbox=mailbox, transport=fake.transport, tokens=TokenCache(), sleep=fake.sleep
    )


async def first_round(settings: GraphSettings, fake: FakeGraph) -> DeltaRound:
    async with connect(settings, fake) as client:
        return await client.calendar_delta(start=START, end=END)


async def next_round(settings: GraphSettings, fake: FakeGraph, link: str = DELTA_LINK) -> DeltaRound:
    async with connect(settings, fake) as client:
        return await client.calendar_delta(delta_link=link)


def whole_event(**changes: object) -> dict[str, object]:
    """An event as the delta returns it: every property, a body, attendees and an organizer among them."""
    return graph_event(
        body={"contentType": "html", "content": BODY},
        bodyPreview=BODY,
        attendees=[{"emailAddress": {"name": "Synthia Attendee", "address": ATTENDEE}}],
        organizer={"emailAddress": {"name": "Synthia Organizer", "address": ORGANIZER}},
        start={"dateTime": "2026-12-01T15:00:00.0000000", "timeZone": "UTC"},
        end={"dateTime": "2026-12-01T16:00:00.0000000", "timeZone": "UTC"},
        iCalUId="SyntheticICalUId",
        **changes,
    )


def sparse_occurrence() -> dict[str, object]:
    """An occurrence with few properties, as the delta may return one."""
    return {"@odata.type": "#microsoft.graph.event", "id": EVENT_ID, "type": "occurrence", "seriesMasterId": MASTER_ID}


def assert_names_nothing(texts: list[str]) -> None:
    for text in texts:
        for private in PRIVATE:
            assert private not in text


# --- the request ---


async def test_a_first_round_asks_for_the_window_in_utc_without_select_and_with_a_page_size(
    settings, fake_graph: FakeGraph
):
    fake_graph.on("GET", DELTA_PATH, collection([], delta_link=DELTA_LINK))

    round_ = await first_round(settings, fake_graph)

    assert fake_graph.sent() == [TOKEN, IDENTITY, DELTA]
    request = fake_graph.requests[-1]
    assert dict(request.url.params) == {"startDateTime": "2026-11-23T00:00:00Z", "endDateTime": "2027-11-30T00:00:00Z"}
    assert request.headers["Prefer"] == f"odata.maxpagesize={PAGE_SIZE}"
    assert request.headers.get_list("Prefer") == [f"odata.maxpagesize={PAGE_SIZE}"]
    assert round_ == DeltaRound((), DELTA_LINK)


async def test_billing_s_reads_keep_their_headers(settings, fake_graph: FakeGraph):
    """The page size is a delta read's own: the identity read of the same client keeps the client's preference."""
    fake_graph.on("GET", DELTA_PATH, collection([], delta_link=DELTA_LINK))

    await first_round(settings, fake_graph)

    assert fake_graph.requests[1].headers["Prefer"] == 'outlook.timezone="UTC"'


async def test_the_pages_are_followed_and_the_delta_link_returned(settings, fake_graph: FakeGraph):
    second = graph_event(id="AAMkSyntheticSecond==", categories=["Discord"])

    def pages(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("$skiptoken") == SKIP_TOKEN:
            return collection([second], delta_link=DELTA_LINK)
        return collection([whole_event()], next_link=NEXT_LINK)

    fake_graph.on("GET", DELTA_PATH, pages)

    round_ = await first_round(settings, fake_graph)

    assert fake_graph.sent() == [TOKEN, IDENTITY, DELTA, DELTA]
    follow = fake_graph.requests[-1]
    assert str(follow.url) == NEXT_LINK
    assert follow.headers["Prefer"] == f"odata.maxpagesize={PAGE_SIZE}"
    assert [event.id for event in round_.events] == [EVENT_ID, "AAMkSyntheticSecond=="]
    assert round_.delta_link == DELTA_LINK
    assert round_.events[1].categories == ("Discord",)


async def test_continuing_from_a_link_sends_exactly_that_link(settings, fake_graph: FakeGraph):
    fake_graph.on("GET", DELTA_PATH, collection([], delta_link=f"{DELTA_LINK}next"))

    round_ = await next_round(settings, fake_graph)

    assert fake_graph.sent() == [TOKEN, IDENTITY, DELTA]
    request = fake_graph.requests[-1]
    assert str(request.url) == DELTA_LINK and request.url.raw_path.endswith(DELTA_TOKEN.encode())
    assert request.headers["Prefer"] == f"odata.maxpagesize={PAGE_SIZE}"
    assert round_.delta_link == f"{DELTA_LINK}next"


@pytest.mark.parametrize(
    "link",
    [
        f"https://{GRAPH_HOST}/v1.0/users/{ROW_MAILBOX.upper()}/calendarView/delta?$deltatoken={DELTA_TOKEN}",
        f"https://{GRAPH_HOST}/v1.0/users/00000000-0000-4000-8000-0000000000aa/calendarView/delta?$deltatoken=x",
        f"https://{GRAPH_HOST}/v1.0/users('{ROW_MAILBOX}')/calendarView/delta?$deltatoken={DELTA_TOKEN}",
        f"https://{GRAPH_HOST}/v1.0/users/{ROW_MAILBOX}/calendarview/delta?$deltatoken={DELTA_TOKEN}",
        f"https://{GRAPH_HOST}/v1.0/users/{ROW_MAILBOX}/calendarView/microsoft.graph.delta?$deltatoken=x",
        f"https://{GRAPH_HOST}/v1.0/users/{ROW_MAILBOX}/calendarView/delta()?$deltatoken={DELTA_TOKEN}",
        f"https://{GRAPH_HOST}/v1.0/users/{ROW_MAILBOX}/calendarView/microsoft.graph.delta()?$deltatoken=x",
        f"https://{GRAPH_HOST}/v1.0/Users/{ROW_MAILBOX.replace('@', '%40')}/calendarView/delta?$deltatoken=x",
        f"https://{GRAPH_HOST}/v1.0/users('{ROW_MAILBOX.replace('@', '%40')}')/calendarView/delta?$skiptoken=x",
    ],
    ids=[
        "upper-case-address",
        "user-id",
        "key-syntax",
        "lower-case-view",
        "qualified-function",
        "call-parentheses",
        "qualified-call",
        "encoded-address",
        "encoded-key",
    ],
)
async def test_a_link_may_spell_the_mailbox_as_graph_does(settings, fake_graph: FakeGraph, link: str):
    fake_graph.on("GET", httpx.URL(link).path, collection([], delta_link=DELTA_LINK))

    round_ = await next_round(settings, fake_graph, link)

    assert len(fake_graph.requests) == 3 and str(fake_graph.requests[-1].url) == link
    assert round_.delta_link == DELTA_LINK


# --- the items ---


async def test_a_removed_item_is_skipped(settings, fake_graph: FakeGraph):
    fake_graph.on("GET", DELTA_PATH, collection([removed(), removed(MASTER_ID), whole_event()], delta_link=DELTA_LINK))

    round_ = await first_round(settings, fake_graph)

    assert len(round_.events) == 1 and round_.events[0].type is EventType.SINGLE_INSTANCE


@pytest.mark.parametrize("marker", [{}, None], ids=["empty", "null"])
async def test_a_removed_item_is_skipped_whatever_its_marker_holds(settings, fake_graph: FakeGraph, marker):
    item = {"id": EVENT_ID, "@removed": marker}
    fake_graph.on("GET", DELTA_PATH, collection([item, whole_event(id=MASTER_ID)], delta_link=DELTA_LINK))

    round_ = await first_round(settings, fake_graph)

    assert [event.id for event in round_.events] == [MASTER_ID]


async def test_an_occurrence_with_only_id_type_and_master_is_a_candidate(settings, fake_graph: FakeGraph):
    fake_graph.on("GET", DELTA_PATH, collection([sparse_occurrence()], delta_link=DELTA_LINK))

    round_ = await first_round(settings, fake_graph)

    assert round_.events == (DeltaEvent(id=EVENT_ID, type=EventType.OCCURRENCE, series_master_id=MASTER_ID),)
    event = round_.events[0]
    assert (event.subject, event.categories, event.is_online_meeting, event.location) == (None, None, None, None)


async def test_an_item_keeps_the_tagging_fields_and_nothing_else(settings, fake_graph: FakeGraph):
    fake_graph.on("GET", DELTA_PATH, collection([whole_event()], delta_link=DELTA_LINK))

    round_ = await first_round(settings, fake_graph)

    assert round_.events == (
        DeltaEvent(
            id=EVENT_ID,
            type=EventType.SINGLE_INSTANCE,
            subject=SUBJECT,
            categories=(),
            is_online_meeting=True,
            online_meeting_provider="teamsForBusiness",
            location=LOCATION,
        ),
    )
    snake = {"".join(f"_{c.lower()}" if c.isupper() else c for c in field) for field in TAGGING_FIELDS}
    assert set(DeltaEvent.model_fields) == snake
    dumped = round_.events[0].model_dump_json()
    for extra in (BODY, ATTENDEE, ORGANIZER, "SyntheticICalUId", "2026-12-01"):
        assert extra not in dumped
    assert_names_nothing([repr(round_), str(round_), repr(round_.events[0])])


@pytest.mark.parametrize(
    ("item", "field"),
    [
        ({"id": EVENT_ID}, "type"),
        ({"type": "occurrence"}, "id"),
        ({"id": EVENT_ID, "type": SUBJECT}, "type"),
        ({"id": EVENT_ID, "type": "occurrence", "location": [LOCATION]}, "location"),
        ({"id": EVENT_ID, "type": "occurrence", "subject": [SUBJECT]}, "subject"),
    ],
)
async def test_an_item_graph_should_not_send_names_the_field_never_the_value(settings, fake_graph, item, field):
    fake_graph.on("GET", DELTA_PATH, collection([item], delta_link=DELTA_LINK))

    with pytest.raises(UnexpectedResponseError) as raised:
        await first_round(settings, fake_graph)

    assert f"'{field}'" in str(raised.value) and CALENDAR_DELTA_TEMPLATE in str(raised.value)
    assert_names_nothing(exception_texts(raised.value))


# --- the end of a round ---


async def test_a_round_that_ends_without_a_delta_link_is_unexpected(settings, fake_graph: FakeGraph):
    fake_graph.on("GET", DELTA_PATH, collection([whole_event()]))

    with pytest.raises(UnexpectedResponseError, match="without an @odata.deltaLink"):
        await first_round(settings, fake_graph)


async def test_a_delta_that_never_ends_is_refused_after_max_pages(settings, fake_graph: FakeGraph):
    fake_graph.on("GET", DELTA_PATH, collection([sparse_occurrence()], next_link=NEXT_LINK))

    with pytest.raises(UnexpectedResponseError, match=f"more than {MAX_PAGES} pages") as raised:
        await first_round(settings, fake_graph)

    assert fake_graph.sent().count(DELTA) == MAX_PAGES
    assert_names_nothing(exception_texts(raised.value))


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(410, headers={"Location": f"https://{GRAPH_HOST}{DELTA_PATH}?$deltatoken="}),
        httpx.Response(410, json={"error": {"code": "resyncRequired"}}),
        httpx.Response(400, json={"error": {"code": "syncStateNotFound", "message": DELTA_TOKEN}}),
        httpx.Response(404, json={"error": {"code": "syncStateNotFound"}}),
        httpx.Response(500, json={"error": {"code": "syncStateNotFound"}}),
        httpx.Response(400, json={"error": {"code": "SyncStateNotFound"}}),
        httpx.Response(400, json={"error": {"code": "SYNCSTATENOTFOUND"}}),
    ],
    ids=["410", "410-with-code", "400-sync-state", "404-sync-state", "500-sync-state", "capitalised", "upper-case"],
)
async def test_an_expired_round_is_one_error_of_its_own(settings, fake_graph: FakeGraph, answer):
    fake_graph.on("GET", DELTA_PATH, answer)

    with pytest.raises(DeltaExpiredError) as raised:
        await next_round(settings, fake_graph)

    assert raised.value.status == answer.status_code
    assert not isinstance(raised.value, (IntegrationRejectedError, IntegrationUnavailableError))
    assert fake_graph.sent() == [TOKEN, IDENTITY, DELTA]
    assert_names_nothing(exception_texts(raised.value))


async def test_an_expired_round_on_a_later_page_is_the_same_error(settings, fake_graph: FakeGraph):
    fake_graph.on("GET", DELTA_PATH, collection([], next_link=NEXT_LINK), httpx.Response(410))

    with pytest.raises(DeltaExpiredError):
        await next_round(settings, fake_graph)

    assert fake_graph.sent() == [TOKEN, IDENTITY, DELTA, DELTA]


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(410),
        httpx.Response(400, json={"error": {"code": "syncStateNotFound"}}),
    ],
    ids=["410", "sync-state"],
)
@pytest.mark.parametrize("page", [1, 2])
async def test_a_new_round_lets_graph_s_error_through_as_it_is(settings, fake_graph: FakeGraph, answer, page):
    """A new round has no stored state to lose: "start a new round" would only repeat it."""
    first = [collection([], next_link=NEXT_LINK)] if page == 2 else []
    fake_graph.on("GET", DELTA_PATH, *first, answer)

    with pytest.raises(IntegrationRejectedError) as raised:
        await first_round(settings, fake_graph)

    assert not isinstance(raised.value, DeltaExpiredError)
    assert raised.value.status == answer.status_code
    assert fake_graph.sent().count(DELTA) == page


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (httpx.Response(400, json={"error": {"code": "BadRequest"}}), IntegrationRejectedError),
        (httpx.Response(404, json={"error": {"code": "ErrorItemNotFound"}}), IntegrationRejectedError),
        (httpx.Response(403, json={"error": {"code": "ErrorAccessDenied"}}), IntegrationRejectedError),
        (httpx.Response(503), IntegrationUnavailableError),
    ],
)
async def test_any_other_failure_is_not_an_expired_round(settings, fake_graph: FakeGraph, answer, error):
    fake_graph.on("GET", DELTA_PATH, answer)

    with pytest.raises(error) as raised:
        await next_round(settings, fake_graph)

    assert not isinstance(raised.value, DeltaExpiredError)


async def test_a_throttled_page_is_a_read_repeated_as_asked(settings, fake_graph: FakeGraph):
    throttled = httpx.Response(429, json={"error": {"code": "TooManyRequests"}}, headers={"Retry-After": "2"})
    fake_graph.on("GET", DELTA_PATH, throttled, collection([], delta_link=DELTA_LINK))

    assert (await first_round(settings, fake_graph)).delta_link == DELTA_LINK
    assert fake_graph.sleeps == [2] and fake_graph.sent().count(DELTA) == 2


# --- hostile links ---

HOSTILE_LINKS = [
    f"https://graph.example.org{DELTA_PATH}?$deltatoken={DELTA_TOKEN}",
    f"https://{GRAPH_HOST}.example.org{DELTA_PATH}?$deltatoken={DELTA_TOKEN}",
    f"https://x{GRAPH_HOST}{DELTA_PATH}?$deltatoken={DELTA_TOKEN}",
    f"https://{GRAPH_HOST}.{DELTA_PATH}?$deltatoken={DELTA_TOKEN}",
    f"http://{GRAPH_HOST}{DELTA_PATH}?$deltatoken={DELTA_TOKEN}",
    f"https://{GRAPH_HOST}:8443{DELTA_PATH}?$deltatoken={DELTA_TOKEN}",
    f"https://synthetic@{GRAPH_HOST}{DELTA_PATH}?$deltatoken={DELTA_TOKEN}",
    f"https://{GRAPH_HOST}/v1.0/users/{ROW_MAILBOX}/events?$deltatoken={DELTA_TOKEN}",
    f"https://{GRAPH_HOST}/v1.0/users/{ROW_MAILBOX}/calendarView?$deltatoken={DELTA_TOKEN}",
    f"https://{GRAPH_HOST}/v1.0/subscriptions?$deltatoken={DELTA_TOKEN}",
    f"https://{GRAPH_HOST}/beta/users/{ROW_MAILBOX}/calendarView/delta?$deltatoken={DELTA_TOKEN}",
    f"https://{GRAPH_HOST}/v1.0/users/{ROW_MAILBOX}/calendarView/delta/x?$deltatoken={DELTA_TOKEN}",
    f"https://{GRAPH_HOST}/v1.0/users/a/b/calendarView/delta?$deltatoken={DELTA_TOKEN}",
    f"https://{GRAPH_HOST}/v1.0/users/../calendarView/delta?$deltatoken={DELTA_TOKEN}",
    f"https://{GRAPH_HOST}/v1.0/users/%2E%2E/calendarView/delta?$deltatoken={DELTA_TOKEN}",
    f"https://{GRAPH_HOST}/v1.0/users/./calendarView/delta?$deltatoken={DELTA_TOKEN}",
    f"https://{GRAPH_HOST}/v1.0/me/calendarView/delta?$deltatoken={DELTA_TOKEN}",
    f"https://{GRAPH_HOST}/V1.0/users/{ROW_MAILBOX}/calendarView/delta?$deltatoken={DELTA_TOKEN}",
    f"https://{GRAPH_HOST}/v1.0/users/{ROW_MAILBOX}/calendarView/delta(x)?$deltatoken={DELTA_TOKEN}",
    f"https://{GRAPH_HOST}/v1.0/users/{ROW_MAILBOX}/calendarView/deltax?$deltatoken={DELTA_TOKEN}",
    f"https://{GRAPH_HOST}/v1.0/users/{OTHER_MAILBOX}/calendarView/delta?$deltatoken={DELTA_TOKEN}",
    f"https://{GRAPH_HOST}/v1.0/users/{OTHER_MAILBOX.replace('@', '%40')}/calendarView/delta?$deltatoken=x",
    f"https://{GRAPH_HOST}/v1.0/users('{OTHER_MAILBOX}')/calendarView/delta?$deltatoken={DELTA_TOKEN}",
    f"https://{GRAPH_HOST}/v1.0/users/{ROW_MAILBOX}x/calendarView/delta?$deltatoken={DELTA_TOKEN}",
    f"https://{GRAPH_HOST}/v1.0/users/a%2Fb/calendarView/delta?$deltatoken={DELTA_TOKEN}",
    f"https://{GRAPH_HOST}/v1.0/users/a%2fb/calendarView/delta?$deltatoken={DELTA_TOKEN}",
    f"https://{GRAPH_HOST}/v1.0/users/a%5Cb/calendarView/delta?$deltatoken={DELTA_TOKEN}",
    f"https://{GRAPH_HOST}/v1.0/users('a%5cb')/calendarView/delta?$deltatoken={DELTA_TOKEN}",
    f"https://{GRAPH_HOST}/v1.0/users/a%252Fb/calendarView/delta?$deltatoken={DELTA_TOKEN}",
    f"https://{GRAPH_HOST}{DELTA_PATH}?$deltatoken={DELTA_TOKEN}#fragment",
    f"{DELTA_PATH}?$deltatoken={DELTA_TOKEN}",
    "",
]
"""Links that name no ``calendarView/delta`` of this mailbox on the Graph host."""
MALFORMED_LINKS = [
    f" {DELTA_LINK}",
    f"{DELTA_LINK} ",
    f"\t{DELTA_LINK}",
    f"{DELTA_LINK}\r\n",
    f"{DELTA_LINK}\x00",
    f"https://{GRAPH_HOST}\\v1.0\\users\\{ROW_MAILBOX}\\calendarView\\delta",
    f"https://{GRAPH_HOST}{DELTA_PATH}\\..?$deltatoken={DELTA_TOKEN}",
    f"{DELTA_LINK}é",
    f"{DELTA_LINK}{'x' * 65_000}",
    f"https://{GRAPH_HOST}:443{DELTA_PATH}?$deltatoken={DELTA_TOKEN}",
    f"https://{GRAPH_HOST}:{DELTA_PATH}?$deltatoken={DELTA_TOKEN}",
    f"https://{GRAPH_HOST}:99999{DELTA_PATH}?$deltatoken={DELTA_TOKEN}",
    f"https://[{GRAPH_HOST}{DELTA_PATH}?$deltatoken={DELTA_TOKEN}",
]
"""Links httpx could not send as they are, or would read otherwise: refused before they are parsed or sent - no
``httpx.InvalidURL`` escapes."""


@pytest.mark.parametrize("link", HOSTILE_LINKS + MALFORMED_LINKS)
async def test_a_stored_link_that_is_no_delta_of_the_mailbox_sends_nothing(settings, fake_graph, link: str):
    with pytest.raises(IntegrationRefusedError) as raised:
        await next_round(settings, fake_graph, link)

    assert type(raised.value) is IntegrationRefusedError
    assert fake_graph.sent() == [TOKEN, IDENTITY]
    assert_names_nothing(exception_texts(raised.value))


@pytest.mark.parametrize("link", HOSTILE_LINKS + MALFORMED_LINKS)
async def test_a_next_link_that_is_no_delta_of_the_mailbox_is_not_followed(settings, fake_graph, link: str):
    fake_graph.on("GET", DELTA_PATH, collection([], next_link=link))

    with pytest.raises(UnexpectedResponseError) as raised:
        await first_round(settings, fake_graph)

    assert fake_graph.sent() == [TOKEN, IDENTITY, DELTA]
    assert_names_nothing(exception_texts(raised.value))


@pytest.mark.parametrize("link", HOSTILE_LINKS + MALFORMED_LINKS)
async def test_a_delta_link_that_is_no_delta_of_the_mailbox_is_not_returned(settings, fake_graph, link: str):
    fake_graph.on("GET", DELTA_PATH, collection([], delta_link=link))

    with pytest.raises(UnexpectedResponseError) as raised:
        await next_round(settings, fake_graph)

    assert fake_graph.sent() == [TOKEN, IDENTITY, DELTA]
    assert_names_nothing(exception_texts(raised.value))


def test_a_link_at_the_length_cap_is_read_and_one_beyond_is_not():
    padding = MAX_DELTA_LINK_LENGTH - len(DELTA_LINK)

    assert _delta_link(f"{DELTA_LINK}{'x' * padding}", mailbox=ROW_MAILBOX, refused=IntegrationRefusedError)
    with pytest.raises(IntegrationRefusedError):
        _delta_link(f"{DELTA_LINK}{'x' * (padding + 1)}", mailbox=ROW_MAILBOX, refused=IntegrationRefusedError)


# --- arguments and the client ---


@pytest.mark.parametrize(
    "arguments",
    [
        {},
        {"start": START},
        {"end": END},
        {"start": END, "end": START},
        {"start": START.replace(tzinfo=None), "end": END},
        {"start": START, "end": END, "delta_link": DELTA_LINK},
    ],
    ids=["nothing", "no-end", "no-start", "reversed", "naive", "window-and-link"],
)
async def test_a_round_takes_a_window_or_a_link(settings, fake_graph: FakeGraph, arguments):
    async with connect(settings, fake_graph) as client:
        with pytest.raises(ValueError, match="calendar_delta takes"):
            await client.calendar_delta(**arguments)

    assert fake_graph.sent() == [TOKEN, IDENTITY]


async def test_billing_s_client_reads_no_delta(settings, fake_graph: FakeGraph):
    async with connect(settings, fake_graph, mailbox=None) as client:
        with pytest.raises(IdentityCheckError, match="default calendar is not confirmed"):
            await client.calendar_delta(start=START, end=END)

    assert not any("delta" in line for line in fake_graph.sent())


# --- what a log line, an error and a repr name ---


@pytest.fixture
def restore_logging():
    yield
    configure_logging(LoggingSettings())


async def test_no_log_line_error_or_repr_names_a_token_the_mailbox_an_event_or_its_content(
    settings, restore_logging, capsys, caplog
):
    configure_logging(LoggingSettings(level=LogLevel.DEBUG, format=LogFormat.JSON))
    capsys.readouterr()
    errors: list[IntegrationError] = []
    rounds: list[DeltaRound] = []

    async def attempt(*answers, link: str | None = DELTA_LINK) -> None:
        fake = FakeGraph()
        fake.on("GET", DELTA_PATH, *answers)
        live = settings.model_copy(update={"mode": IntegrationMode.LIVE})
        try:
            rounds.append(await (next_round(live, fake, link) if link else first_round(live, fake)))
        except IntegrationError as exc:
            errors.append(exc)

    echoed = {"error": {"code": "Synthetic", "message": f"{DELTA_TOKEN} {ROW_MAILBOX} {SUBJECT}"}}
    page = collection([whole_event(), sparse_occurrence(), removed()], next_link=NEXT_LINK)
    await attempt(page, collection([whole_event(id=MASTER_ID)], delta_link=DELTA_LINK), link=None)
    await attempt(collection([whole_event()], delta_link=DELTA_LINK))
    await attempt(httpx.Response(410, json=echoed))
    await attempt(httpx.Response(400, json={"error": {"code": "syncStateNotFound", "message": DELTA_TOKEN}}))
    await attempt(httpx.Response(400, json=echoed))
    await attempt(httpx.Response(503, json=echoed))
    await attempt(httpx.ConnectError(f"refused {DELTA_LINK}"))
    await attempt(collection([whole_event(type=SUBJECT)], delta_link=DELTA_LINK))
    await attempt(collection([], next_link=NEXT_LINK))
    await attempt(collection([], delta_link=f"https://graph.example.org{DELTA_PATH}?$deltatoken={DELTA_TOKEN}"))
    await attempt(link=f"https://graph.example.org{DELTA_PATH}?$deltatoken={DELTA_TOKEN}")
    await attempt(link=f"https://{GRAPH_HOST}/v1.0/users/{ROW_MAILBOX}/events?$deltatoken={DELTA_TOKEN}")

    output = capsys.readouterr().out
    assert len(rounds) == 2 and len(errors) == 10
    texts = [output, caplog.text, *(text for error in errors for text in exception_texts(error))]
    texts += [repr(round_) for round_ in rounds] + [str(round_) for round_ in rounds]
    texts += [repr(event) for round_ in rounds for event in round_.events]
    assert_names_nothing(texts)
    assert f'"{CALENDAR_DELTA_TEMPLATE}"' in output
