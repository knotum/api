"""A lesson mailbox's subscription: listed to the last page, created with both URLs and a secret ``clientState``,
renewed and deleted - each write sent once, planned in ``dry_run``, its id one path segment (calendar-categories,
P0-8)."""

import json
from datetime import UTC, datetime, timedelta, timezone
from urllib.parse import quote

import httpx
import pytest
from knotum_core.logging.redaction import REDACTED
from pydantic import SecretStr

from app.core.logging import LogFormat, LoggingSettings, LogLevel, configure_logging
from app.integrations.config import IntegrationMode
from app.integrations.errors import (
    IdentityCheckError,
    IntegrationError,
    IntegrationRefusedError,
    IntegrationRejectedError,
    OutcomeUnknownError,
    UnexpectedResponseError,
)
from app.integrations.graph.client import (
    MAX_CLIENT_STATE_LENGTH,
    MAX_PAGES,
    SUBSCRIPTION_TEMPLATE,
    SUBSCRIPTIONS_TEMPLATE,
    GraphClient,
)
from app.integrations.graph.config import GraphSettings
from app.integrations.graph.credential import TokenCache
from app.integrations.graph.models import Subscription
from app.integrations.transport import PlannedRequest
from tests.integrations.graph.fake_graph import (
    CLIENT_STATE,
    DEFAULT_CALENDAR_PATH,
    GRAPH_HOST,
    LOGIN_HOST,
    NOTIFICATION_BASE_URL,
    ROW_MAILBOX,
    SUBSCRIPTION_ID,
    SUBSCRIPTIONS_PATH,
    TOKEN_REQUEST,
    FakeGraph,
    collection,
    exception_texts,
    graph_subscription,
)

TOKEN = f"POST {LOGIN_HOST}{TOKEN_REQUEST['path']}"
IDENTITY = f"GET {GRAPH_HOST}{DEFAULT_CALENDAR_PATH}"
SUBSCRIPTION_PATH = f"{SUBSCRIPTIONS_PATH}/{SUBSCRIPTION_ID}"
LIST = f"GET {GRAPH_HOST}{SUBSCRIPTIONS_PATH}"
CREATE = f"POST {GRAPH_HOST}{SUBSCRIPTIONS_PATH}"
RENEW = f"PATCH {GRAPH_HOST}{SUBSCRIPTION_PATH}"
DELETE = f"DELETE {GRAPH_HOST}{SUBSCRIPTION_PATH}"
EXPIRES_AT = datetime(2026, 12, 6, 13, 0, tzinfo=timezone(timedelta(hours=1)))
"""12:00 UTC, given in another offset: the body says it in UTC."""
PRIVATE = (CLIENT_STATE, SUBSCRIPTION_ID, ROW_MAILBOX)
"""What no log line, error or ``repr`` may hold."""


@pytest.fixture
def subscribing(settings: GraphSettings) -> GraphSettings:
    return settings.model_copy(update={"notification_base_url": NOTIFICATION_BASE_URL})


@pytest.fixture
def live(subscribing: GraphSettings) -> GraphSettings:
    """``live`` on the fake's ``httpx.MockTransport``, which reaches no network (ADR 0011, point 8)."""
    return subscribing.model_copy(update={"mode": IntegrationMode.LIVE})


def connect(settings: GraphSettings, fake: FakeGraph, *, mailbox: str | None = ROW_MAILBOX):
    return GraphClient.connect(
        settings, mailbox=mailbox, transport=fake.transport, tokens=TokenCache(), sleep=fake.sleep
    )


async def create(settings: GraphSettings, fake: FakeGraph) -> Subscription | PlannedRequest:
    async with connect(settings, fake) as client:
        return await client.create_subscription(SecretStr(CLIENT_STATE), EXPIRES_AT)


async def renew(settings: GraphSettings, fake: FakeGraph, subscription_id: str = SUBSCRIPTION_ID):
    async with connect(settings, fake) as client:
        return await client.renew_subscription(subscription_id, EXPIRES_AT)


async def delete(settings: GraphSettings, fake: FakeGraph, subscription_id: str = SUBSCRIPTION_ID):
    async with connect(settings, fake) as client:
        return await client.delete_subscription(subscription_id)


def throttled(retry_after: str) -> httpx.Response:
    return httpx.Response(429, json={"error": {"code": "TooManyRequests"}}, headers={"Retry-After": retry_after})


def assert_names_nothing(texts: list[str]) -> None:
    for text in texts:
        for private in PRIVATE:
            assert private not in text


EXPECTED = Subscription(
    id=SUBSCRIPTION_ID,
    resource=f"users/{ROW_MAILBOX}/events",
    notification_url=f"{NOTIFICATION_BASE_URL}/graph/notifications",
    expires_at=datetime(2026, 12, 6, 12, 0, tzinfo=UTC),
)


# --- only a client for a mailbox row ---


async def test_billing_s_client_reaches_no_subscription(subscribing, fake_graph: FakeGraph):
    async with connect(subscribing, fake_graph, mailbox=None) as client:
        for call in (
            client.list_subscriptions(),
            client.create_subscription(SecretStr(CLIENT_STATE), EXPIRES_AT),
            client.renew_subscription(SUBSCRIPTION_ID, EXPIRES_AT),
            client.delete_subscription(SUBSCRIPTION_ID),
        ):
            with pytest.raises(IdentityCheckError, match="default calendar is not confirmed"):
                await call

    assert not any("/subscriptions" in line for line in fake_graph.sent())


# --- create ---


async def test_a_create_sends_one_post_with_exactly_the_documented_body(live, fake_graph: FakeGraph):
    fake_graph.on("POST", SUBSCRIPTIONS_PATH, httpx.Response(201, json=graph_subscription()))

    created = await create(live, fake_graph)

    assert fake_graph.sent() == [TOKEN, IDENTITY, CREATE]
    post = fake_graph.requests[-1]
    assert json.loads(post.content) == {
        "changeType": "created,updated",
        "notificationUrl": f"{NOTIFICATION_BASE_URL}/graph/notifications",
        "lifecycleNotificationUrl": f"{NOTIFICATION_BASE_URL}/graph/lifecycle",
        "resource": f"users/{ROW_MAILBOX}/events",
        "expirationDateTime": "2026-12-06T12:00:00Z",
        "clientState": CLIENT_STATE,
    }
    assert post.url.query == b"" and post.headers["Content-Type"] == "application/json"
    assert created == EXPECTED


async def test_a_create_returns_the_id_and_expiry_graph_answered_and_never_the_client_state(
    live, fake_graph: FakeGraph
):
    answered = graph_subscription(id="synthetic-other-id", expirationDateTime="2026-12-05T08:30:00.1234567Z")
    fake_graph.on("POST", SUBSCRIPTIONS_PATH, httpx.Response(201, json=answered))

    created = await create(live, fake_graph)

    assert isinstance(created, Subscription)
    assert created.id == "synthetic-other-id"
    assert created.expires_at == datetime(2026, 12, 5, 8, 30, 0, 123456, tzinfo=UTC)
    assert set(Subscription.model_fields) == {"id", "resource", "notification_url", "expires_at"}
    assert CLIENT_STATE not in created.model_dump_json()
    assert_names_nothing([repr(created), str(created)])


async def test_a_dry_run_create_sends_nothing_and_returns_no_client_state(subscribing, fake_graph: FakeGraph):
    planned = await create(subscribing, fake_graph)

    assert fake_graph.sent() == [TOKEN, IDENTITY]
    assert isinstance(planned, PlannedRequest)
    assert (planned.method, planned.url) == ("POST", f"https://{GRAPH_HOST}{SUBSCRIPTIONS_PATH}")
    assert isinstance(planned.body, dict) and planned.body["clientState"] == REDACTED
    assert planned.body["resource"] == f"users/{ROW_MAILBOX}/events"
    assert CLIENT_STATE not in json.dumps(planned.body)
    assert_names_nothing([repr(planned), str(planned)])


@pytest.mark.parametrize("mode", [IntegrationMode.DRY_RUN, IntegrationMode.LIVE])
async def test_without_the_base_url_no_subscription_is_created_and_nothing_is_sent(
    settings, fake_graph: FakeGraph, mode
):
    assert settings.notification_base_url is None

    with pytest.raises(IntegrationRefusedError, match="GRAPH__NOTIFICATION_BASE_URL is not set") as raised:
        await create(settings.model_copy(update={"mode": mode}), fake_graph)

    assert fake_graph.sent() == [TOKEN, IDENTITY]
    assert_names_nothing(exception_texts(raised.value))


async def test_a_client_state_of_the_longest_length_graph_takes_is_sent(live, fake_graph: FakeGraph):
    client_state = "x" * MAX_CLIENT_STATE_LENGTH
    fake_graph.on("POST", SUBSCRIPTIONS_PATH, httpx.Response(201, json=graph_subscription(clientState=client_state)))

    async with connect(live, fake_graph) as client:
        assert await client.create_subscription(SecretStr(client_state), EXPIRES_AT) == EXPECTED

    assert json.loads(fake_graph.requests[-1].content)["clientState"] == client_state


@pytest.mark.parametrize("client_state", ["", "x" * (MAX_CLIENT_STATE_LENGTH + 1)], ids=["empty", "one-too-long"])
async def test_a_client_state_graph_would_refuse_is_refused_before_anything_is_sent(
    live, fake_graph: FakeGraph, client_state
):
    async with connect(live, fake_graph) as client:
        with pytest.raises(ValueError, match="1 to 128 characters") as raised:
            await client.create_subscription(SecretStr(client_state), EXPIRES_AT)

    assert fake_graph.sent() == [TOKEN, IDENTITY]
    assert client_state not in str(raised.value) or not client_state


async def test_a_naive_expiry_is_refused(live, fake_graph: FakeGraph):
    async with connect(live, fake_graph) as client:
        with pytest.raises(ValueError, match="aware"):
            await client.create_subscription(SecretStr(CLIENT_STATE), datetime(2026, 12, 6, 12, 0))  # noqa: DTZ001
        with pytest.raises(ValueError, match="aware"):
            await client.renew_subscription(SUBSCRIPTION_ID, datetime(2026, 12, 6, 12, 0))  # noqa: DTZ001

    assert fake_graph.sent() == [TOKEN, IDENTITY]


async def test_a_throttled_create_is_raised_with_its_retry_after_and_not_repeated(live, fake_graph: FakeGraph):
    fake_graph.on("POST", SUBSCRIPTIONS_PATH, throttled("9"), httpx.Response(201, json=graph_subscription()))

    with pytest.raises(IntegrationRejectedError) as raised:
        await create(live, fake_graph)

    assert (raised.value.status, raised.value.retry_after) == (429, "9")
    assert fake_graph.sent() == [TOKEN, IDENTITY, CREATE] and fake_graph.sleeps == []


@pytest.mark.parametrize(
    "failure",
    [
        httpx.ReadTimeout("timed out"),
        httpx.RemoteProtocolError("closed"),
        httpx.Response(500),
        httpx.Response(201, content=b"not json"),
        httpx.Response(201, json={"id": SUBSCRIPTION_ID}),
    ],
    ids=["read-timeout", "protocol-error", "500", "answer-not-json", "answer-without-expiry"],
)
async def test_a_create_that_may_have_arrived_is_an_unknown_outcome_sent_once(live, fake_graph: FakeGraph, failure):
    fake_graph.on("POST", SUBSCRIPTIONS_PATH, failure, httpx.Response(201, json=graph_subscription()))

    with pytest.raises(OutcomeUnknownError) as raised:
        await create(live, fake_graph)

    assert fake_graph.sent() == [TOKEN, IDENTITY, CREATE]
    assert raised.value.status == (failure.status_code if isinstance(failure, httpx.Response) else None)
    assert_names_nothing(exception_texts(raised.value))


@pytest.mark.parametrize("status", [400, 403, 409])
async def test_a_refused_create_raises_and_is_not_repeated(live, fake_graph: FakeGraph, status):
    refusal = {"error": {"code": "Synthetic", "message": f"{SUBSCRIPTION_ID} {ROW_MAILBOX} {CLIENT_STATE}"}}
    fake_graph.on("POST", SUBSCRIPTIONS_PATH, httpx.Response(status, json=refusal))

    with pytest.raises(IntegrationRejectedError) as raised:
        await create(live, fake_graph)

    assert raised.value.status == status and raised.value.remote_message == "Synthetic"
    assert fake_graph.sent() == [TOKEN, IDENTITY, CREATE]
    assert_names_nothing(exception_texts(raised.value))


# --- renew ---


async def test_a_renewal_sends_one_patch_with_only_the_expiry(live, fake_graph: FakeGraph):
    fake_graph.on("PATCH", SUBSCRIPTION_PATH, httpx.Response(200, json=graph_subscription()))

    renewed = await renew(live, fake_graph)

    assert fake_graph.sent() == [TOKEN, IDENTITY, RENEW]
    patch = fake_graph.requests[-1]
    assert json.loads(patch.content) == {"expirationDateTime": "2026-12-06T12:00:00Z"}
    assert patch.url.query == b"" and "If-Match" not in patch.headers
    assert renewed == EXPECTED


async def test_a_renewal_of_a_gone_subscription_is_none_and_not_an_error(live, fake_graph: FakeGraph):
    fake_graph.on("PATCH", SUBSCRIPTION_PATH, httpx.Response(404, json={"error": {"code": "ResourceNotFound"}}))

    assert await renew(live, fake_graph) is None
    assert fake_graph.sent() == [TOKEN, IDENTITY, RENEW]


@pytest.mark.parametrize("status", [400, 403, 409, 410])
async def test_any_other_refused_renewal_raises(live, fake_graph: FakeGraph, status):
    """Only a ``404`` means the subscription is gone; a ``410`` is refused like any other ``4xx``."""
    fake_graph.on("PATCH", SUBSCRIPTION_PATH, httpx.Response(status, json={"error": {"code": "Synthetic"}}))

    with pytest.raises(IntegrationRejectedError) as raised:
        await renew(live, fake_graph)

    assert raised.value.status == status
    assert fake_graph.sent() == [TOKEN, IDENTITY, RENEW]


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(200, content=b"not json"),
        httpx.Response(200, json={"id": SUBSCRIPTION_ID}),
        httpx.Response(200, json=graph_subscription(expirationDateTime="2026-12-06T12:00:00")),
    ],
    ids=["not-json", "without-expiry", "naive-expiry"],
)
async def test_a_renewal_whose_answer_cannot_be_read_is_an_unknown_outcome(live, fake_graph: FakeGraph, answer):
    fake_graph.on("PATCH", SUBSCRIPTION_PATH, answer, httpx.Response(200, json=graph_subscription()))

    with pytest.raises(OutcomeUnknownError) as raised:
        await renew(live, fake_graph)

    assert raised.value.status == 200
    assert fake_graph.sent() == [TOKEN, IDENTITY, RENEW]
    assert_names_nothing(exception_texts(raised.value))


async def test_a_throttled_renewal_is_raised_with_its_retry_after_and_not_repeated(live, fake_graph: FakeGraph):
    fake_graph.on("PATCH", SUBSCRIPTION_PATH, throttled("4"), httpx.Response(200, json=graph_subscription()))

    with pytest.raises(IntegrationRejectedError) as raised:
        await renew(live, fake_graph)

    assert (raised.value.status, raised.value.retry_after) == (429, "4")
    assert fake_graph.sent() == [TOKEN, IDENTITY, RENEW] and fake_graph.sleeps == []


@pytest.mark.parametrize("failure", [httpx.ReadTimeout("timed out"), httpx.Response(503)], ids=["timeout", "503"])
async def test_a_renewal_that_may_have_arrived_is_an_unknown_outcome(live, fake_graph: FakeGraph, failure):
    fake_graph.on("PATCH", SUBSCRIPTION_PATH, failure, httpx.Response(200, json=graph_subscription()))

    with pytest.raises(OutcomeUnknownError):
        await renew(live, fake_graph)

    assert fake_graph.sent() == [TOKEN, IDENTITY, RENEW]


async def test_a_dry_run_renewal_returns_the_planned_request_and_sends_nothing(subscribing, fake_graph: FakeGraph):
    planned = await renew(subscribing, fake_graph)

    assert planned == PlannedRequest(
        "PATCH", f"https://{GRAPH_HOST}{SUBSCRIPTION_PATH}", {"expirationDateTime": "2026-12-06T12:00:00Z"}
    )
    assert fake_graph.sent() == [TOKEN, IDENTITY]
    assert_names_nothing([repr(planned), str(planned)])


# --- delete ---


async def test_a_delete_sends_one_delete(live, fake_graph: FakeGraph):
    fake_graph.on("DELETE", SUBSCRIPTION_PATH, httpx.Response(204))

    assert await delete(live, fake_graph) is None

    assert fake_graph.sent() == [TOKEN, IDENTITY, DELETE]
    request = fake_graph.requests[-1]
    assert request.content == b"" and request.url.query == b""


async def test_deleting_a_gone_subscription_is_success(live, fake_graph: FakeGraph):
    fake_graph.on("DELETE", SUBSCRIPTION_PATH, httpx.Response(404, json={"error": {"code": "ResourceNotFound"}}))

    assert await delete(live, fake_graph) is None
    assert fake_graph.sent() == [TOKEN, IDENTITY, DELETE]


@pytest.mark.parametrize("status", [400, 401, 403, 409, 429])
async def test_any_other_refused_delete_raises_and_is_not_repeated(live, fake_graph: FakeGraph, status):
    fake_graph.on("DELETE", SUBSCRIPTION_PATH, httpx.Response(status, json={"error": {"code": "Synthetic"}}))

    with pytest.raises(IntegrationRejectedError) as raised:
        await delete(live, fake_graph)

    assert raised.value.status == status
    assert fake_graph.sent() == [TOKEN, IDENTITY, DELETE] and fake_graph.sleeps == []


async def test_a_delete_that_may_have_arrived_is_an_unknown_outcome(live, fake_graph: FakeGraph):
    fake_graph.on("DELETE", SUBSCRIPTION_PATH, httpx.Response(502))

    with pytest.raises(OutcomeUnknownError):
        await delete(live, fake_graph)

    assert fake_graph.sent() == [TOKEN, IDENTITY, DELETE]


async def test_a_dry_run_delete_returns_the_planned_request_and_sends_nothing(subscribing, fake_graph: FakeGraph):
    planned = await delete(subscribing, fake_graph)

    assert planned == PlannedRequest("DELETE", f"https://{GRAPH_HOST}{SUBSCRIPTION_PATH}")
    assert fake_graph.sent() == [TOKEN, IDENTITY]


# --- list ---


def listed(index: int) -> dict[str, object]:
    return graph_subscription(id=f"synthetic-subscription-{index}", clientState=None)


async def test_a_listing_follows_every_page_and_keeps_only_four_fields(subscribing, fake_graph: FakeGraph):
    next_link = f"https://{GRAPH_HOST}{SUBSCRIPTIONS_PATH}?$skiptoken=SyntheticListPage2"

    def pages(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("$skiptoken") == "SyntheticListPage2":
            return collection([listed(2)])
        return collection([listed(0), listed(1)], next_link=next_link)

    fake_graph.on("GET", SUBSCRIPTIONS_PATH, pages)

    async with connect(subscribing, fake_graph) as client:
        subscriptions = await client.list_subscriptions()

    assert fake_graph.sent() == [TOKEN, IDENTITY, LIST, LIST]
    first, second = fake_graph.requests[2:]
    assert first.url.query == b"" and str(second.url) == next_link
    assert [subscription.id for subscription in subscriptions] == [f"synthetic-subscription-{i}" for i in range(3)]
    assert subscriptions[0] == EXPECTED.model_copy(update={"id": "synthetic-subscription-0"})


async def test_an_empty_listing_is_empty(subscribing, fake_graph: FakeGraph):
    fake_graph.on("GET", SUBSCRIPTIONS_PATH, collection([]))

    async with connect(subscribing, fake_graph) as client:
        assert await client.list_subscriptions() == []


async def test_a_listing_longer_than_max_pages_is_refused(subscribing, fake_graph: FakeGraph):
    endless = f"https://{GRAPH_HOST}{SUBSCRIPTIONS_PATH}?$skiptoken=SyntheticEndless"
    fake_graph.on("GET", SUBSCRIPTIONS_PATH, collection([listed(0)], next_link=endless))

    async with connect(subscribing, fake_graph) as client:
        with pytest.raises(UnexpectedResponseError, match=f"more than {MAX_PAGES} pages") as raised:
            await client.list_subscriptions()

    assert fake_graph.sent().count(LIST) == MAX_PAGES
    assert SUBSCRIPTIONS_TEMPLATE in str(raised.value)


async def test_a_listing_item_without_its_expiry_names_the_field(subscribing, fake_graph: FakeGraph):
    fake_graph.on("GET", SUBSCRIPTIONS_PATH, collection([graph_subscription(expirationDateTime=...)]))

    async with connect(subscribing, fake_graph) as client:
        with pytest.raises(UnexpectedResponseError, match="expirationDateTime") as raised:
            await client.list_subscriptions()

    assert_names_nothing(exception_texts(raised.value))


async def test_a_throttled_listing_is_a_read_repeated_as_asked(subscribing, fake_graph: FakeGraph):
    fake_graph.on("GET", SUBSCRIPTIONS_PATH, throttled("1"), collection([listed(0)]))

    async with connect(subscribing, fake_graph) as client:
        assert len(await client.list_subscriptions()) == 1

    assert fake_graph.sleeps == [1] and fake_graph.sent().count(LIST) == 2


# --- hostile subscription ids ---

ACCEPTED_IDS = ["a/b", "/", "AAMk+/=", "Zm9v_YmFy-", "0fc0d6db-0073-42e5-a186-853da75fb308", "x" * 512]
"""Ids of Graph's alphabet: each goes into the path as exactly one percent-encoded segment."""
REFUSED_IDS = [
    "",
    ".",
    "..",
    "a..b",
    "..a",
    "../x",
    "x/..",
    "./x",
    "../users/other@example.org/events",
    "a?b=c",
    "a#b",
    "50%",
    "%2F",
    "%2E%2E",
    "a b",
    "a\nb",
    "Ünïcødé-€",
    "x" * 513,
]
"""Ids outside Graph's alphabet - a dot, ``%``, a space, ``?``, ``#``, non-ASCII, too long: nothing is sent."""


def target_of(request: httpx.Request) -> bytes:
    """The raw path's last segment, after the subscriptions collection - asserting that it is that."""
    raw = request.url.raw_path.split(b"?")[0]
    collection_path = f"{SUBSCRIPTIONS_PATH}/".encode()
    assert raw.startswith(collection_path)
    assert raw.count(b"/") == collection_path.count(b"/") == SUBSCRIPTION_PATH.count("/")
    return raw.removeprefix(collection_path)


@pytest.mark.parametrize("subscription_id", ACCEPTED_IDS)
async def test_a_subscription_id_is_one_segment_of_the_subscriptions_collection(
    live, fake_graph: FakeGraph, subscription_id: str
):
    fake_graph.on("PATCH", f"{SUBSCRIPTIONS_PATH}/{subscription_id}", httpx.Response(200, json=graph_subscription()))
    fake_graph.on("DELETE", f"{SUBSCRIPTIONS_PATH}/{subscription_id}", httpx.Response(204))

    async with connect(live, fake_graph) as client:
        await client.renew_subscription(subscription_id, EXPIRES_AT)
        await client.delete_subscription(subscription_id)

    patch, delete_request = fake_graph.requests[2:]
    assert (patch.method, delete_request.method) == ("PATCH", "DELETE")
    for request in (patch, delete_request):
        assert target_of(request) == quote(subscription_id, safe="").encode()
        assert request.url.query == b""


@pytest.mark.parametrize("subscription_id", ACCEPTED_IDS)
async def test_a_planned_subscription_write_names_the_same_one_segment(subscribing, subscription_id: str):
    url = f"https://{GRAPH_HOST}{SUBSCRIPTIONS_PATH}/{quote(subscription_id, safe='')}"

    planned = [
        await renew(subscribing, FakeGraph(), subscription_id),
        await delete(subscribing, FakeGraph(), subscription_id),
    ]

    assert [request.url for request in planned if isinstance(request, PlannedRequest)] == [url, url]


@pytest.mark.parametrize("subscription_id", REFUSED_IDS)
@pytest.mark.parametrize("mode", [IntegrationMode.DRY_RUN, IntegrationMode.LIVE])
async def test_an_id_outside_graph_s_alphabet_sends_nothing(subscribing, fake_graph, subscription_id, mode):
    async with connect(subscribing.model_copy(update={"mode": mode}), fake_graph) as client:
        with pytest.raises(IntegrationRefusedError) as renewal:
            await client.renew_subscription(subscription_id, EXPIRES_AT)
        with pytest.raises(IntegrationRefusedError) as deletion:
            await client.delete_subscription(subscription_id)

    assert fake_graph.sent() == [TOKEN, IDENTITY]
    if len(subscription_id) > 2:
        for error in (renewal.value, deletion.value):
            assert all(subscription_id not in text for text in exception_texts(error))


# --- what a log line, an error and a repr name ---


@pytest.fixture
def restore_logging():
    yield
    configure_logging(LoggingSettings())


async def test_no_log_line_error_or_repr_names_the_client_state_the_subscription_or_the_mailbox(
    live, restore_logging, capsys, caplog
):
    configure_logging(LoggingSettings(level=LogLevel.DEBUG, format=LogFormat.JSON))
    capsys.readouterr()
    errors: list[IntegrationError] = []
    results: list[object] = []

    async def attempt(setup, call, settings: GraphSettings = live) -> None:
        fake = FakeGraph()
        setup(fake)
        try:
            async with connect(settings, fake) as client:
                results.append(await call(client))
        except IntegrationError as exc:
            errors.append(exc)

    def answer(method: str, path: str, *answers):
        return lambda fake: fake.on(method, path, *answers)

    def post(client: GraphClient):
        return client.create_subscription(SecretStr(CLIENT_STATE), EXPIRES_AT)

    def patch(client: GraphClient):
        return client.renew_subscription(SUBSCRIPTION_ID, EXPIRES_AT)

    def remove(client: GraphClient):
        return client.delete_subscription(SUBSCRIPTION_ID)

    def listing(client: GraphClient):
        return client.list_subscriptions()

    echoed = {"error": {"code": "Synthetic", "message": f"{CLIENT_STATE} {SUBSCRIPTION_ID} {ROW_MAILBOX}"}}
    await attempt(answer("POST", SUBSCRIPTIONS_PATH, httpx.Response(201, json=graph_subscription())), post)
    await attempt(answer("POST", SUBSCRIPTIONS_PATH, httpx.Response(400, json=echoed)), post)
    await attempt(answer("POST", SUBSCRIPTIONS_PATH, httpx.Response(500, json=echoed)), post)
    await attempt(answer("POST", SUBSCRIPTIONS_PATH, httpx.ReadTimeout(CLIENT_STATE)), post)
    await attempt(answer("POST", SUBSCRIPTIONS_PATH, httpx.Response(201, json={"clientState": CLIENT_STATE})), post)
    await attempt(lambda fake: None, post, live.model_copy(update={"mode": IntegrationMode.DRY_RUN}))
    await attempt(lambda fake: None, post, live.model_copy(update={"notification_base_url": None}))
    await attempt(answer("PATCH", SUBSCRIPTION_PATH, httpx.Response(200, json=graph_subscription())), patch)
    await attempt(answer("PATCH", SUBSCRIPTION_PATH, httpx.Response(404, json=echoed)), patch)
    await attempt(answer("PATCH", SUBSCRIPTION_PATH, httpx.Response(403, json=echoed)), patch)
    await attempt(lambda fake: None, patch, live.model_copy(update={"mode": IntegrationMode.DRY_RUN}))
    await attempt(answer("DELETE", SUBSCRIPTION_PATH, httpx.Response(204)), remove)
    await attempt(answer("DELETE", SUBSCRIPTION_PATH, httpx.Response(409, json=echoed)), remove)
    await attempt(answer("GET", SUBSCRIPTIONS_PATH, collection([graph_subscription()])), listing)
    await attempt(answer("GET", SUBSCRIPTIONS_PATH, httpx.Response(503, json=echoed)), listing)

    output = capsys.readouterr().out
    assert len(errors) == 8 and len(results) == 7
    texts = [output, caplog.text, *(text for error in errors for text in exception_texts(error))]
    texts += [repr(result) for result in results] + [str(result) for result in results]
    assert_names_nothing(texts)
    for template in (SUBSCRIPTIONS_TEMPLATE, SUBSCRIPTION_TEMPLATE):
        assert f'"{template}"' in output
    lines = [json.loads(line) for line in output.splitlines() if line.startswith("{")]
    assert {"planned", "response"} <= {line.get("outcome") for line in lines}
