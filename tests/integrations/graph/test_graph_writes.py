"""Every Graph write of a lesson mailbox - an event's categories, a category of the list, a subscription's create,
renewal and delete: one request with exactly its body, planned in ``dry_run``, never repeated, a write that may have
arrived an unknown outcome (calendar-categories, P0-7 and P0-8; ADR 0011, point 4)."""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from urllib.parse import quote

import httpx
import pytest
from knotum_core.logging.redaction import REDACTED
from pydantic import SecretStr

from app.integrations.config import IntegrationMode
from app.integrations.errors import IntegrationRejectedError, OutcomeUnknownError
from app.integrations.graph.client import GraphClient
from app.integrations.graph.config import GraphSettings
from app.integrations.graph.credential import TokenCache
from app.integrations.graph.models import Subscription
from app.integrations.transport import PlannedRequest
from tests.integrations.graph.fake_graph import (
    CLIENT_STATE,
    DEFAULT_CALENDAR_PATH,
    EVENT_ID,
    EVENTS_PATH,
    GRAPH_HOST,
    LOCATION,
    LOGIN_HOST,
    MASTER_CATEGORIES_PATH,
    NOTIFICATION_BASE_URL,
    ROW_MAILBOX,
    SUBJECT,
    SUBSCRIPTION_ID,
    SUBSCRIPTIONS_PATH,
    TOKEN_REQUEST,
    FakeGraph,
    exception_texts,
    graph_event,
    graph_subscription,
)

TOKEN = f"POST {LOGIN_HOST}{TOKEN_REQUEST['path']}"
IDENTITY = f"GET {GRAPH_HOST}{DEFAULT_CALENDAR_PATH}"
EXPIRES_AT = datetime(2026, 12, 6, 13, 0, tzinfo=timezone(timedelta(hours=1)))
"""12:00 UTC, given in another offset: the body says it in UTC."""
PRIVATE = (EVENT_ID, ROW_MAILBOX, SUBJECT, LOCATION, CLIENT_STATE, SUBSCRIPTION_ID)
"""What no error or ``repr`` may hold."""
SUBSCRIBED = Subscription(
    id=SUBSCRIPTION_ID,
    resource=f"users/{ROW_MAILBOX}/events",
    notification_url=f"{NOTIFICATION_BASE_URL}/graph/notifications",
    expires_at=datetime(2026, 12, 6, 12, 0, tzinfo=UTC),
)


@dataclass(frozen=True)
class Write:
    call: Callable[[GraphClient], Awaitable[object]]
    method: str
    path: str
    body: object
    """The body sent - in ``dry_run`` the planned one, a ``clientState`` redacted."""
    success: httpx.Response
    result: object
    """What the client returns for ``success``."""

    @property
    def sent(self) -> str:
        return f"{self.method} {GRAPH_HOST}{self.path}"


SUBSCRIPTION_BODY = {
    "changeType": "created,updated",
    "notificationUrl": f"{NOTIFICATION_BASE_URL}/graph/notifications",
    "lifecycleNotificationUrl": f"{NOTIFICATION_BASE_URL}/graph/lifecycle",
    "resource": f"users/{ROW_MAILBOX}/events",
    "expirationDateTime": "2026-12-06T12:00:00Z",
    "clientState": CLIENT_STATE,
}
WRITES = {
    "set_categories": Write(
        lambda client: client.set_categories(EVENT_ID, ["Teams"]),
        "PATCH",
        f"{EVENTS_PATH}/{EVENT_ID}",
        {"categories": ["Teams"]},
        httpx.Response(200, json=graph_event(categories=["Teams"])),
        None,
    ),
    "create_category": Write(
        lambda client: client.create_category("Telefon", "preset7"),
        "POST",
        MASTER_CATEGORIES_PATH,
        {"displayName": "Telefon", "color": "preset7"},
        httpx.Response(201, json={"id": "synthetic-category", "displayName": "Telefon", "color": "preset7"}),
        None,
    ),
    "create_subscription": Write(
        lambda client: client.create_subscription(SecretStr(CLIENT_STATE), EXPIRES_AT),
        "POST",
        SUBSCRIPTIONS_PATH,
        SUBSCRIPTION_BODY,
        httpx.Response(201, json=graph_subscription()),
        SUBSCRIBED,
    ),
    "renew_subscription": Write(
        lambda client: client.renew_subscription(SUBSCRIPTION_ID, EXPIRES_AT),
        "PATCH",
        f"{SUBSCRIPTIONS_PATH}/{SUBSCRIPTION_ID}",
        {"expirationDateTime": "2026-12-06T12:00:00Z"},
        httpx.Response(200, json=graph_subscription()),
        SUBSCRIBED,
    ),
    "delete_subscription": Write(
        lambda client: client.delete_subscription(SUBSCRIPTION_ID),
        "DELETE",
        f"{SUBSCRIPTIONS_PATH}/{SUBSCRIPTION_ID}",
        None,
        httpx.Response(204),
        None,
    ),
}


@pytest.fixture
def subscribing(settings: GraphSettings) -> GraphSettings:
    return settings.model_copy(update={"notification_base_url": NOTIFICATION_BASE_URL})


@pytest.fixture
def live(subscribing: GraphSettings) -> GraphSettings:
    """``live`` on the fake's ``httpx.MockTransport``, which reaches no network (ADR 0011, point 8)."""
    return subscribing.model_copy(update={"mode": IntegrationMode.LIVE})


async def write(settings: GraphSettings, fake: FakeGraph, chosen: Write) -> object:
    async with GraphClient.connect(
        settings, mailbox=ROW_MAILBOX, transport=fake.transport, tokens=TokenCache(), sleep=fake.sleep
    ) as client:
        return await chosen.call(client)


def assert_names_nothing(texts: list[str]) -> None:
    for text in texts:
        for private in PRIVATE:
            assert private not in text


@pytest.mark.parametrize("chosen", WRITES.values(), ids=WRITES.keys())
async def test_a_live_write_sends_one_request_with_exactly_its_body(live, fake_graph: FakeGraph, chosen: Write):
    fake_graph.on(chosen.method, chosen.path, chosen.success)

    assert await write(live, fake_graph, chosen) == chosen.result

    assert fake_graph.sent() == [TOKEN, IDENTITY, chosen.sent]
    request = fake_graph.requests[-1]
    assert request.url.query == b"" and "If-Match" not in request.headers
    if chosen.body is None:
        assert request.content == b""
    else:
        assert json.loads(request.content) == chosen.body
        assert request.headers["Content-Type"] == "application/json"


@pytest.mark.parametrize("chosen", WRITES.values(), ids=WRITES.keys())
async def test_a_dry_run_write_returns_the_planned_request_and_sends_nothing(subscribing, fake_graph, chosen: Write):
    planned = await write(subscribing, fake_graph, chosen)

    body = chosen.body if chosen.body is not SUBSCRIPTION_BODY else {**SUBSCRIPTION_BODY, "clientState": REDACTED}
    url = f"https://{GRAPH_HOST}{chosen.path}".replace(EVENT_ID, quote(EVENT_ID, safe=""))
    assert planned == PlannedRequest(chosen.method, url, body)
    assert fake_graph.sent() == [TOKEN, IDENTITY]
    assert_names_nothing([repr(planned), str(planned)])


@pytest.mark.parametrize("chosen", WRITES.values(), ids=WRITES.keys())
async def test_a_throttled_write_is_raised_with_its_retry_after_and_not_repeated(live, fake_graph, chosen: Write):
    throttled = httpx.Response(429, json={"error": {"code": "TooManyRequests"}}, headers={"Retry-After": "7"})
    fake_graph.on(chosen.method, chosen.path, throttled, chosen.success)

    with pytest.raises(IntegrationRejectedError) as raised:
        await write(live, fake_graph, chosen)

    assert (raised.value.status, raised.value.retry_after) == (429, "7")
    assert fake_graph.sent() == [TOKEN, IDENTITY, chosen.sent] and fake_graph.sleeps == []


REFUSED = [
    ("set_categories", 403),
    ("create_category", 409),
    ("create_subscription", 400),
    ("create_subscription", 403),
    ("create_subscription", 409),
    ("renew_subscription", 400),
    ("renew_subscription", 410),  # only a 404 means the subscription is gone
    ("delete_subscription", 401),
    ("delete_subscription", 409),
]


@pytest.mark.parametrize(("name", "status"), REFUSED, ids=[f"{name}-{status}" for name, status in REFUSED])
async def test_a_refused_write_raises_and_is_not_repeated(live, fake_graph: FakeGraph, name: str, status: int):
    chosen = WRITES[name]
    refusal = {"error": {"code": "Synthetic", "message": f"{SUBSCRIPTION_ID} {ROW_MAILBOX} {CLIENT_STATE} {SUBJECT}"}}
    fake_graph.on(chosen.method, chosen.path, httpx.Response(status, json=refusal), chosen.success)

    with pytest.raises(IntegrationRejectedError) as raised:
        await write(live, fake_graph, chosen)

    assert raised.value.status == status and raised.value.remote_message == "Synthetic"
    assert fake_graph.sent() == [TOKEN, IDENTITY, chosen.sent]
    assert_names_nothing(exception_texts(raised.value))


MAY_HAVE_ARRIVED = [
    ("set_categories", httpx.ReadTimeout("timed out")),
    ("set_categories", httpx.Response(500)),
    ("create_category", httpx.ReadTimeout(f"timed out {ROW_MAILBOX}")),
    ("create_subscription", httpx.RemoteProtocolError("closed")),
    ("create_subscription", httpx.Response(500)),
    ("create_subscription", httpx.Response(201, content=b"not json")),
    ("create_subscription", httpx.Response(201, json={"id": SUBSCRIPTION_ID})),
    ("renew_subscription", httpx.Response(503)),
    ("renew_subscription", httpx.Response(200, content=b"not json")),
    ("renew_subscription", httpx.Response(200, json=graph_subscription(expirationDateTime="2026-12-06T12:00:00"))),
    ("delete_subscription", httpx.Response(502)),
]
MAY_HAVE_ARRIVED_IDS = [
    "set_categories-read-timeout",
    "set_categories-500",
    "create_category-read-timeout",
    "create_subscription-protocol-error",
    "create_subscription-500",
    "create_subscription-answer-not-json",
    "create_subscription-answer-without-expiry",
    "renew_subscription-503",
    "renew_subscription-answer-not-json",
    "renew_subscription-answer-with-a-naive-expiry",
    "delete_subscription-502",
]


@pytest.mark.parametrize(("name", "failure"), MAY_HAVE_ARRIVED, ids=MAY_HAVE_ARRIVED_IDS)
async def test_a_write_that_may_have_arrived_is_an_unknown_outcome_sent_once(live, fake_graph, name: str, failure):
    chosen = WRITES[name]
    fake_graph.on(chosen.method, chosen.path, failure, chosen.success)

    with pytest.raises(OutcomeUnknownError) as raised:
        await write(live, fake_graph, chosen)

    assert fake_graph.sent() == [TOKEN, IDENTITY, chosen.sent]
    assert raised.value.status == (failure.status_code if isinstance(failure, httpx.Response) else None)
    assert_names_nothing(exception_texts(raised.value))
