"""The ``calendar.ensure_mailbox`` and ``calendar.renew_subscription`` handlers (calendar-categories spec, P0-10;
decisions L, S, U and V) on Postgres, against Microsoft Graph behind ``FakeGraph``'s ``httpx.MockTransport`` with the
app's subscriptions kept by ``Subscriptions``: what each run asks of Graph, what it leaves there, and what it stores in
the row and the queue - asserted on the requests the fake saw and on the rows.

Every value is synthetic; the addresses, the subscription ids, the ``clientState`` values and the URLs are easy to find
in a log line or an error, and the tests assert that none is.
"""

import asyncio
import json
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import text, update

from app.core.db import Database
from app.core.db.models import Mailbox
from app.core.logging import LogFormat, LoggingSettings, LogLevel, configure_logging
from app.integrations.config import IntegrationMode
from app.integrations.errors import IdentityCheckError, IntegrationRejectedError, OutcomeUnknownError
from app.integrations.graph.credential import TokenCache
from app.services.calendar import jobs
from app.services.calendar import subscriptions as subscriptions_module
from app.services.calendar.notifications import accept_notifications
from app.services.jobs import queue
from app.services.jobs.handler import JobContext
from tests.db.calendar.subscription_support import (
    CATEGORIES,
    CATEGORY_LIST,
    CONNECT,
    CREATE,
    FOREIGN_URLS,
    IDENTITY,
    LIST,
    NOTIFICATION_URL,
    ORPHAN_ID,
    OTHER_MAILBOX,
    OTHER_RESOURCE,
    OWN_ID,
    RESOURCE,
    Subscriptions,
    add_row,
    db_now,
    digest,
    ensure,
    payload,
    pending,
    renew,
    requests,
    row,
    with_base,
)
from tests.db.calendar.tagging_support import job_context
from tests.integrations.graph.fake_graph import (
    CLIENT_STATE,
    DEFAULT_CALENDAR_PATH,
    EVENT_ID,
    LOGIN_HOST,
    MASTER_CATEGORIES_PATH,
    NOTIFICATION_BASE_URL,
    ROW_MAILBOX,
    SUBSCRIPTIONS_PATH,
    FakeGraph,
    collection,
    default_calendar,
    exception_texts,
)

pytestmark = pytest.mark.db

DELTA_LINK = "https://graph.microsoft.com/v1.0/users/synthetic/calendarView/delta?$deltatoken=SyntheticSubsToken"
CREATED = "synthetic-created-1"
PRIVATE = (
    ROW_MAILBOX,
    OTHER_MAILBOX,
    OWN_ID,
    ORPHAN_ID,
    CREATED,
    "synthetic-created-2",
    CLIENT_STATE,
    "knotum.example.org",
    "elsewhere.example.org",
    "SyntheticSubsToken",
)
"""What no log line, error or ``last_error`` may hold; the ``clientState`` values a create drew are added per test."""


@pytest.fixture
def ensuring(tagging: JobContext) -> JobContext:
    """The jobs' context, Graph ``live`` with ``GRAPH__NOTIFICATION_BASE_URL`` set; rows and jobs cleared around."""
    return with_base(tagging)


@pytest.fixture
def subscriptions(fake: FakeGraph) -> Subscriptions:
    """The app's subscriptions - none to start with - and a category list that holds every configured category."""
    fake.on("GET", MASTER_CATEGORIES_PATH, collection(CATEGORIES))
    fake.on("POST", MASTER_CATEGORIES_PATH, httpx.Response(201, json={"id": "synthetic-category"}))
    return Subscriptions(fake)


def soon(days: float, now: datetime | None = None) -> datetime:
    return (now or datetime.now(UTC)) + timedelta(days=days)


def close(found: datetime | None, expected: datetime, within: timedelta = timedelta(minutes=1)) -> bool:
    return found is not None and abs(found - expected) <= within


def before(fake: FakeGraph, method: str, path: str, action: Callable[[], Awaitable[None]]) -> httpx.MockTransport:
    """The fake's transport, running ``action`` - while the handler waits for Graph - before each matching request."""

    async def handle(request: httpx.Request) -> httpx.Response:
        if request.method == method and request.url.path == path:
            await action()
        return fake(request)

    return httpx.MockTransport(handle)


def log_lines(output: str) -> list[dict]:
    return [json.loads(line) for line in output.splitlines()]


# --- decision S: one subscription per active mailbox ---


async def test_two_runs_leave_one_subscription_which_the_second_renews(
    ensuring: JobContext, fake: FakeGraph, subscriptions: Subscriptions
):
    mailbox_id = await add_row(ensuring.database)
    handler = ensure(fake, TokenCache())

    assert await handler(ensuring, payload(mailbox_id)) is None
    first = await row(ensuring.database, mailbox_id)

    assert requests(fake) == [*CONNECT, LIST, CREATE, CATEGORY_LIST]
    (client_state,) = subscriptions.client_states
    assert (first.subscription_id, first.client_state_digest) == (CREATED, digest(client_state))
    assert close(first.subscription_expires_at, soon(6))
    create = json.loads(fake.requests[-2].content)
    assert {key: create[key] for key in ("changeType", "notificationUrl", "lifecycleNotificationUrl", "resource")} == {
        "changeType": "created,updated",
        "notificationUrl": NOTIFICATION_URL,
        "lifecycleNotificationUrl": f"{NOTIFICATION_BASE_URL}/graph/lifecycle",
        "resource": RESOURCE,
    }

    fake.requests.clear()
    assert await handler(ensuring, payload(mailbox_id)) is None
    second = await row(ensuring.database, mailbox_id)

    assert requests(fake) == [IDENTITY, LIST, f"renew {CREATED}", CATEGORY_LIST]
    assert list(subscriptions.items) == [CREATED]
    assert (second.subscription_id, second.client_state_digest) == (CREATED, digest(client_state))
    assert close(second.subscription_expires_at, soon(6))


@pytest.mark.parametrize("foreign", list(FOREIGN_URLS), ids=list(FOREIGN_URLS))
async def test_this_deployment_s_other_subscription_on_the_resource_is_deleted_and_every_other_one_is_left(
    ensuring: JobContext, fake: FakeGraph, subscriptions: Subscriptions, restore_logging, capsys, foreign: str
):
    configure_logging(LoggingSettings(level=LogLevel.DEBUG, format=LogFormat.JSON))
    capsys.readouterr()
    subscriptions.add(OWN_ID)
    subscriptions.add(ORPHAN_ID)
    subscriptions.add("synthetic-foreign-0c3", notification_url=FOREIGN_URLS[foreign])
    subscriptions.add("synthetic-other-mailbox-0d4", resource=OTHER_RESOURCE)
    mailbox_id = await add_row(ensuring.database, subscription_id=OWN_ID, expires_at=soon(1), client_state=CLIENT_STATE)

    await ensure(fake)(ensuring, payload(mailbox_id))

    assert requests(fake) == [*CONNECT, LIST, f"delete {ORPHAN_ID}", f"renew {OWN_ID}", CATEGORY_LIST]
    assert sorted(subscriptions.items) == sorted([OWN_ID, "synthetic-foreign-0c3", "synthetic-other-mailbox-0d4"])
    assert (await row(ensuring.database, mailbox_id)).subscription_id == OWN_ID
    lines = log_lines(capsys.readouterr().out)
    (left,) = [line for line in lines if line["event"] == "calendar_subscriptions_left"]
    assert (left["level"], left["count"], left["mailbox_id"]) == ("warning", 1, str(mailbox_id))


async def test_the_resource_is_compared_ignoring_case_and_the_own_subscription_is_known_by_its_id(
    ensuring: JobContext, fake: FakeGraph, subscriptions: Subscriptions
):
    subscriptions.add(OWN_ID, resource="Users/Synthetic-Lessons-Row@Example.org/Events")
    subscriptions.add(ORPHAN_ID, resource=RESOURCE.upper())
    mailbox_id = await add_row(ensuring.database, subscription_id=OWN_ID, expires_at=soon(1), client_state=CLIENT_STATE)

    await ensure(fake)(ensuring, payload(mailbox_id))

    assert requests(fake)[-3:] == [f"delete {ORPHAN_ID}", f"renew {OWN_ID}", CATEGORY_LIST]
    assert list(subscriptions.items) == [OWN_ID]


async def test_a_subscription_the_listing_no_longer_shows_or_a_renewal_finds_gone_is_created_anew(
    ensuring: JobContext, fake: FakeGraph, subscriptions: Subscriptions
):
    subscriptions.add(OWN_ID)
    # Listed, then gone before the renewal: Graph answers `404`.
    fake.on("PATCH", f"{SUBSCRIPTIONS_PATH}/{OWN_ID}", httpx.Response(404, json={"error": {"code": "x"}}))
    mailbox_id = await add_row(ensuring.database, subscription_id=OWN_ID, expires_at=soon(1), client_state=CLIENT_STATE)

    await ensure(fake)(ensuring, payload(mailbox_id))

    assert requests(fake) == [*CONNECT, LIST, f"renew {OWN_ID}", CREATE, CATEGORY_LIST]
    mailbox = await row(ensuring.database, mailbox_id)
    assert (mailbox.subscription_id, mailbox.client_state_digest) == (CREATED, digest(subscriptions.client_states[0]))
    assert jobs.SYNC in await pending(ensuring.database)


# --- the jobs it stores ---


async def test_creating_stores_the_sync_and_the_renewal_due_in_three_days(
    ensuring: JobContext, fake: FakeGraph, subscriptions: Subscriptions
):
    # A recent round: only the create is a reason to sync.
    mailbox_id = await add_row(ensuring.database, synced_at=soon(-0.1), window_start=soon(-1), delta_link=DELTA_LINK)

    await ensure(fake)(ensuring, payload(mailbox_id))
    now = await db_now(ensuring.database)

    stored = await pending(ensuring.database)
    assert set(stored) == {jobs.SYNC, jobs.RENEW_SUBSCRIPTION}
    assert close(stored[jobs.SYNC].available_at, now)
    assert close(stored[jobs.RENEW_SUBSCRIPTION].available_at, now + timedelta(days=3))
    for job in stored.values():
        assert (job.payload, job.dedupe_key) == (payload(mailbox_id), str(mailbox_id))


@pytest.mark.parametrize(
    ("synced_days", "window_days", "sync"),
    # `window_expired`: a round that began more than 30 days ago - its window started 7 days before that.
    [(-0.1, -1, False), (None, None, True), (-0.1, -38, True), (-0.1, None, True)],
    ids=["recent-round", "no-sync-yet", "window-old", "no-window"],
)
async def test_renewing_stores_the_renewal_and_a_sync_only_without_a_recent_round(
    ensuring: JobContext,
    fake: FakeGraph,
    subscriptions: Subscriptions,
    synced_days: float | None,
    window_days: float | None,
    sync: bool,
):
    subscriptions.add(OWN_ID)
    mailbox_id = await add_row(
        ensuring.database,
        subscription_id=OWN_ID,
        expires_at=soon(1),
        client_state=CLIENT_STATE,
        synced_at=None if synced_days is None else soon(synced_days),
        window_start=None if window_days is None else soon(window_days),
        delta_link=DELTA_LINK,
    )

    await ensure(fake)(ensuring, payload(mailbox_id))

    assert requests(fake)[-2:] == [f"renew {OWN_ID}", CATEGORY_LIST]
    expected = {jobs.RENEW_SUBSCRIPTION, jobs.SYNC} if sync else {jobs.RENEW_SUBSCRIPTION}
    assert set(await pending(ensuring.database)) == expected


async def test_an_earlier_pending_renewal_keeps_its_time(
    ensuring: JobContext, fake: FakeGraph, subscriptions: Subscriptions
):
    """Decision C: the renewal ``ensure`` stores is no later than one already waiting."""
    mailbox_id = await add_row(ensuring.database)
    async with ensuring.database.session() as session:
        await queue.enqueue_many(
            session, jobs.RENEW_SUBSCRIPTION, [jobs.mailbox_job(mailbox_id)], delay=timedelta(hours=1)
        )

    await ensure(fake)(ensuring, payload(mailbox_id))

    renewal = (await pending(ensuring.database))[jobs.RENEW_SUBSCRIPTION]
    assert close(renewal.available_at, await db_now(ensuring.database) + timedelta(hours=1))


# --- decision L: the clientState ---


async def test_the_digest_is_committed_before_the_create_and_only_the_new_client_state_is_accepted(
    ensuring: JobContext, fake: FakeGraph, subscriptions: Subscriptions, session, restore_logging, capsys
):
    configure_logging(LoggingSettings(level=LogLevel.DEBUG, format=LogFormat.JSON))
    capsys.readouterr()
    db = ensuring.database
    mailbox_id = await add_row(db, subscription_id=OWN_ID, expires_at=soon(1), client_state=CLIENT_STATE)
    seen: list[tuple[bytes | None, str | None, datetime | None]] = []

    async def observe() -> None:
        found = await row(db, mailbox_id)
        seen.append((found.client_state_digest, found.subscription_id, found.subscription_expires_at))

    handler = ensure(fake, transport=before(fake, "POST", SUBSCRIPTIONS_PATH, observe))
    returned = await handler(ensuring, payload(mailbox_id))

    (client_state,) = subscriptions.client_states
    assert seen == [(digest(client_state), None, None)]
    assert returned is None
    mailbox = await row(db, mailbox_id)
    assert (mailbox.subscription_id, mailbox.client_state_digest) == (CREATED, digest(client_state))
    columns = [getattr(mailbox, column.key) for column in Mailbox.__table__.columns]
    assert all(client_state not in str(value) for value in columns)
    assert client_state not in capsys.readouterr().out

    def change(subscription_id: str, state: str) -> dict:
        return {"subscriptionId": subscription_id, "clientState": state, "resourceData": {"id": EVENT_ID}}

    await accept_notifications(session, [change(CREATED, CLIENT_STATE), change(OWN_ID, CLIENT_STATE)])
    assert await _tag_jobs(session) == 0
    await accept_notifications(session, [change(CREATED, client_state)])
    assert await _tag_jobs(session) == 1


async def _tag_jobs(session) -> int:
    return (
        await session.execute(text("SELECT count(*) FROM system.job WHERE kind = :kind"), {"kind": jobs.TAG_EVENT})
    ).scalar_one()


async def test_a_create_with_an_unknown_outcome_fails_and_the_retry_deletes_its_orphan_and_creates_anew(
    ensuring: JobContext, fake: FakeGraph, subscriptions: Subscriptions
):
    def arrives_then_fails(request: httpx.Request) -> httpx.Response:
        subscriptions.create(request)
        raise httpx.ReadError("synthetic: the answer was lost")

    fake.on("POST", SUBSCRIPTIONS_PATH, arrives_then_fails, subscriptions.create)
    mailbox_id = await add_row(ensuring.database)
    handler = ensure(fake, TokenCache())

    with pytest.raises(OutcomeUnknownError) as raised:
        await handler(ensuring, payload(mailbox_id))

    first_state = subscriptions.client_states[0]
    for text_ in exception_texts(raised.value):
        assert first_state not in text_
        for private in PRIVATE:
            assert private not in text_
    mailbox = await row(ensuring.database, mailbox_id)
    assert (mailbox.subscription_id, mailbox.client_state_digest) == (None, digest(first_state))
    assert await pending(ensuring.database) == {}

    fake.requests.clear()
    await handler(ensuring, payload(mailbox_id))

    assert requests(fake) == [IDENTITY, LIST, f"delete {CREATED}", CREATE, CATEGORY_LIST]
    assert list(subscriptions.items) == ["synthetic-created-2"]
    mailbox = await row(ensuring.database, mailbox_id)
    assert (mailbox.subscription_id, mailbox.client_state_digest) == (
        "synthetic-created-2",
        digest(subscriptions.client_states[1]),
    )


async def test_a_mailbox_switched_off_before_the_create_gets_no_create_and_no_write(
    ensuring: JobContext, fake: FakeGraph, subscriptions: Subscriptions
):
    db = ensuring.database
    mailbox_id = await add_row(db)

    async def switch_off() -> None:
        async with db.session() as session:
            await session.execute(update(Mailbox).where(Mailbox.id == mailbox_id).values(active=False))

    await ensure(fake, transport=before(fake, "GET", SUBSCRIPTIONS_PATH, switch_off))(ensuring, payload(mailbox_id))

    assert requests(fake) == [*CONNECT, LIST]
    mailbox = await row(db, mailbox_id)
    assert (mailbox.client_state_digest, mailbox.subscription_id) == (None, None)
    assert await pending(db) == {}  # inactive now: its route stored the job that removes the rest


# --- decision U: the category list ---


async def test_a_missing_category_is_created_with_its_colour_and_an_existing_one_is_left_as_it_is(
    ensuring: JobContext, fake: FakeGraph, subscriptions: Subscriptions
):
    # `Discord` in another case and colour, `Teams` as configured; `Telefon` and the manual `Abgesagt` are missing.
    fake.on(
        "GET",
        MASTER_CATEGORIES_PATH,
        collection([{"displayName": "dISCORD", "color": "preset0"}, {"displayName": "Teams", "color": "preset8"}]),
    )
    mailbox_id = await add_row(ensuring.database)

    await ensure(fake)(ensuring, payload(mailbox_id))

    assert requests(fake) == [
        *CONNECT,
        LIST,
        CREATE,
        CATEGORY_LIST,
        "create category Telefon preset7",
        "create category Abgesagt preset12",
    ]
    assert [request.method for request in fake.requests if request.url.path == MASTER_CATEGORIES_PATH] == [
        "GET",
        "POST",
        "POST",
    ]
    for request in fake.requests:
        if request.method == "POST" and request.url.path == MASTER_CATEGORIES_PATH:
            assert set(json.loads(request.content)) == {"displayName", "color"}


# --- without GRAPH__NOTIFICATION_BASE_URL ---


@pytest.mark.parametrize(("synced", "sync"), [(False, True), (True, False)], ids=["no-sync-yet", "recent-round"])
async def test_without_the_base_url_the_categories_are_ensured_and_no_subscription_is_touched(
    tagging: JobContext, fake: FakeGraph, subscriptions: Subscriptions, synced: bool, sync: bool
):
    subscriptions.add(ORPHAN_ID)
    fake.on("GET", MASTER_CATEGORIES_PATH, collection(CATEGORIES[:3]))
    mailbox_id = await add_row(
        tagging.database,
        synced_at=soon(-0.1) if synced else None,
        window_start=soon(-1) if synced else None,
        delta_link=DELTA_LINK if synced else None,
    )

    await ensure(fake)(tagging, payload(mailbox_id))

    assert requests(fake) == [*CONNECT, CATEGORY_LIST, "create category Abgesagt preset12"]
    assert list(subscriptions.items) == [ORPHAN_ID]
    assert set(await pending(tagging.database)) == ({jobs.SYNC} if sync else set())
    mailbox = await row(tagging.database, mailbox_id)
    assert (mailbox.client_state_digest, mailbox.subscription_id) == (None, None)


# --- calendar.renew_subscription ---


async def test_a_renewal_moves_the_expiry_and_stores_the_next_renewal_in_three_days(
    ensuring: JobContext, fake: FakeGraph, subscriptions: Subscriptions
):
    subscriptions.add(OWN_ID)
    mailbox_id = await add_row(ensuring.database, subscription_id=OWN_ID, expires_at=soon(2), client_state=CLIENT_STATE)

    assert await renew(fake)(ensuring, payload(mailbox_id)) is None
    now = await db_now(ensuring.database)

    assert requests(fake) == [*CONNECT, f"renew {OWN_ID}"]
    assert json.loads(fake.requests[-1].content).keys() == {"expirationDateTime"}
    mailbox = await row(ensuring.database, mailbox_id)
    assert close(mailbox.subscription_expires_at, now + timedelta(days=6))
    assert (mailbox.subscription_id, mailbox.client_state_digest) == (OWN_ID, digest(CLIENT_STATE))
    stored = await pending(ensuring.database)
    assert set(stored) == {jobs.RENEW_SUBSCRIPTION}
    assert close(stored[jobs.RENEW_SUBSCRIPTION].available_at, now + timedelta(days=3))


async def test_a_renewal_within_the_hour_of_the_last_sends_nothing_and_stores_the_next_renewal(
    ensuring: JobContext, fake: FakeGraph, subscriptions: Subscriptions
):
    expires_at = soon(6) - timedelta(minutes=30)
    subscriptions.add(OWN_ID)
    mailbox_id = await add_row(
        ensuring.database, subscription_id=OWN_ID, expires_at=expires_at, client_state=CLIENT_STATE
    )

    await renew(fake)(ensuring, payload(mailbox_id))

    assert fake.requests == []
    assert (await row(ensuring.database, mailbox_id)).subscription_expires_at == expires_at
    stored = await pending(ensuring.database)
    assert set(stored) == {jobs.RENEW_SUBSCRIPTION}
    assert close(stored[jobs.RENEW_SUBSCRIPTION].available_at, expires_at - timedelta(days=3))


async def test_a_renewal_past_the_guard_is_sent(ensuring: JobContext, fake: FakeGraph, subscriptions: Subscriptions):
    subscriptions.add(OWN_ID)
    expires_at = soon(6) - timedelta(minutes=61)
    mailbox_id = await add_row(
        ensuring.database, subscription_id=OWN_ID, expires_at=expires_at, client_state=CLIENT_STATE
    )

    await renew(fake)(ensuring, payload(mailbox_id))

    assert requests(fake) == [*CONNECT, f"renew {OWN_ID}"]


async def test_a_renewal_answered_404_stores_ensure_and_clears_nothing(
    ensuring: JobContext, fake: FakeGraph, subscriptions: Subscriptions
):
    expires_at = soon(1)
    mailbox_id = await add_row(
        ensuring.database, subscription_id=OWN_ID, expires_at=expires_at, client_state=CLIENT_STATE
    )

    await renew(fake)(ensuring, payload(mailbox_id))

    assert requests(fake) == [*CONNECT, f"renew {OWN_ID}"]
    assert set(await pending(ensuring.database)) == {jobs.ENSURE_MAILBOX}
    mailbox = await row(ensuring.database, mailbox_id)
    assert (mailbox.subscription_id, mailbox.subscription_expires_at, mailbox.client_state_digest) == (
        OWN_ID,
        expires_at,
        digest(CLIENT_STATE),
    )


async def test_a_renewal_for_a_row_without_a_subscription_stores_ensure_only(
    ensuring: JobContext, fake: FakeGraph, subscriptions: Subscriptions
):
    mailbox_id = await add_row(ensuring.database)

    await renew(fake)(ensuring, payload(mailbox_id))

    assert fake.requests == []
    assert set(await pending(ensuring.database)) == {jobs.ENSURE_MAILBOX}


@pytest.mark.parametrize("state", ["inactive", "missing"])
async def test_a_renewal_for_an_inactive_or_missing_mailbox_does_nothing(
    ensuring: JobContext, fake: FakeGraph, subscriptions: Subscriptions, state: str
):
    subscriptions.add(OWN_ID)
    if state == "inactive":
        mailbox_id = await add_row(
            ensuring.database, active=False, subscription_id=OWN_ID, expires_at=soon(1), client_state=CLIENT_STATE
        )
    else:
        mailbox_id = uuid.uuid4()

    assert await renew(fake)(ensuring, payload(mailbox_id)) is None

    assert fake.requests == []
    assert await pending(ensuring.database) == {}


# --- an inactive mailbox ---


@pytest.mark.parametrize("own_gone", [False, True], ids=["own-listed", "own-already-gone"])
async def test_an_inactive_mailbox_ends_without_its_subscriptions_and_without_state(
    ensuring: JobContext, fake: FakeGraph, subscriptions: Subscriptions, own_gone: bool
):
    if not own_gone:
        subscriptions.add(OWN_ID)
    subscriptions.add(ORPHAN_ID, resource=RESOURCE.upper())
    subscriptions.add("synthetic-foreign-0c3", notification_url=FOREIGN_URLS["look-alike-host"])
    subscriptions.add("synthetic-other-mailbox-0d4", resource=OTHER_RESOURCE)
    mailbox_id = await add_row(
        ensuring.database,
        active=False,
        subscription_id=OWN_ID,
        expires_at=soon(2),
        client_state=CLIENT_STATE,
        delta_link=DELTA_LINK,
        window_start=soon(-3),
        synced_at=soon(-0.1),
    )

    assert await ensure(fake)(ensuring, payload(mailbox_id)) is None

    assert requests(fake) == [*CONNECT, LIST, f"delete {OWN_ID}", f"delete {ORPHAN_ID}"]
    assert sorted(subscriptions.items) == ["synthetic-foreign-0c3", "synthetic-other-mailbox-0d4"]
    mailbox = await row(ensuring.database, mailbox_id)
    assert (
        mailbox.client_state_digest,
        mailbox.subscription_id,
        mailbox.subscription_expires_at,
        mailbox.delta_link,
        mailbox.delta_window_start,
        mailbox.synced_at,
    ) == (None,) * 6
    assert await pending(ensuring.database) == {}


async def test_an_inactive_mailbox_switched_back_on_while_the_job_runs_keeps_its_state(
    ensuring: JobContext, fake: FakeGraph, subscriptions: Subscriptions
):
    db = ensuring.database
    subscriptions.add(OWN_ID)
    mailbox_id = await add_row(
        db, active=False, subscription_id=OWN_ID, expires_at=soon(2), client_state=CLIENT_STATE, delta_link=DELTA_LINK
    )

    async def switch_on() -> None:
        async with db.session() as session:
            await session.execute(update(Mailbox).where(Mailbox.id == mailbox_id).values(active=True))

    path = f"{SUBSCRIPTIONS_PATH}/{OWN_ID}"
    await ensure(fake, transport=before(fake, "DELETE", path, switch_on))(ensuring, payload(mailbox_id))

    mailbox = await row(db, mailbox_id)
    assert (mailbox.active, mailbox.subscription_id, mailbox.client_state_digest, mailbox.delta_link) == (
        True,
        OWN_ID,
        digest(CLIENT_STATE),
        DELTA_LINK,
    )


async def test_an_inactive_mailbox_without_a_subscription_reaches_no_graph_and_clears_its_delta_state(
    ensuring: JobContext, fake: FakeGraph, subscriptions: Subscriptions
):
    subscriptions.add(ORPHAN_ID)
    mailbox_id = await add_row(ensuring.database, active=False, delta_link=DELTA_LINK, synced_at=soon(-1))

    await ensure(fake)(ensuring, payload(mailbox_id))

    assert fake.requests == []
    mailbox = await row(ensuring.database, mailbox_id)
    assert (mailbox.delta_link, mailbox.synced_at) == (None, None)


async def test_an_inactive_mailbox_whose_create_had_an_unknown_outcome_lists_and_deletes_the_orphan(
    ensuring: JobContext, fake: FakeGraph, subscriptions: Subscriptions
):
    subscriptions.add(ORPHAN_ID)
    mailbox_id = await add_row(ensuring.database, active=False, client_state=CLIENT_STATE)

    await ensure(fake)(ensuring, payload(mailbox_id))

    assert requests(fake) == [*CONNECT, LIST, f"delete {ORPHAN_ID}"]
    assert subscriptions.items == {}
    assert (await row(ensuring.database, mailbox_id)).client_state_digest is None


async def test_a_missing_mailbox_is_a_success_without_a_request(
    ensuring: JobContext, fake: FakeGraph, subscriptions: Subscriptions
):
    assert await ensure(fake)(ensuring, payload(uuid.uuid4())) is None

    assert fake.requests == []
    assert await pending(ensuring.database) == {}


@pytest.mark.parametrize(
    "bad",
    [None, [], {}, {"mailbox_id": 7}, {"mailbox_id": "synthetic-no-uuid"}],
    ids=["none", "list", "empty", "int", "str"],
)
async def test_a_payload_of_another_shape_fails_before_any_request(
    ensuring: JobContext, fake: FakeGraph, subscriptions: Subscriptions, bad: object
):
    for handler in (ensure(fake), renew(fake)):
        with pytest.raises((TypeError, ValueError)) as raised:
            await handler(ensuring, bad)  # ty: ignore[invalid-argument-type]
        assert "synthetic-no-uuid" not in str(raised.value)
    assert fake.requests == []


# --- decision V: dry_run ---


async def test_in_dry_run_no_write_leaves_no_row_changes_and_the_sync_is_stored(
    db: Database,
    graph_credential,
    tagging: JobContext,
    fake: FakeGraph,
    subscriptions: Subscriptions,
    restore_logging,
    capsys,
):
    configure_logging(LoggingSettings(level=LogLevel.DEBUG, format=LogFormat.JSON))
    capsys.readouterr()
    preview = with_base(job_context(db, graph_credential, mode=IntegrationMode.DRY_RUN))
    fake.on("GET", MASTER_CATEGORIES_PATH, collection(CATEGORIES[:2]))
    subscriptions.add(ORPHAN_ID)
    mailbox_id = await add_row(db)

    assert await ensure(fake)(preview, payload(mailbox_id)) is None

    assert requests(fake) == [*CONNECT, LIST, CATEGORY_LIST]
    assert list(subscriptions.items) == [ORPHAN_ID]
    mailbox = await row(db, mailbox_id)
    assert (mailbox.client_state_digest, mailbox.subscription_id, mailbox.subscription_expires_at) == (None,) * 3
    assert set(await pending(db)) == {jobs.SYNC}
    planned = [line for line in log_lines(capsys.readouterr().out) if line["event"] == "calendar_write_planned"]
    assert [(line["write"], line.get("category")) for line in planned] == [
        ("delete_subscription", None),
        ("create_subscription", None),
        ("create_category", "Telefon"),
        ("create_category", "Abgesagt"),
    ]
    assert {line["mailbox_id"] for line in planned} == {str(mailbox_id)}


async def test_in_dry_run_a_renewal_and_an_inactive_mailbox_only_plan(
    db: Database, graph_credential, tagging: JobContext, fake: FakeGraph, subscriptions: Subscriptions
):
    preview = with_base(job_context(db, graph_credential, mode=IntegrationMode.DRY_RUN))
    fake.on("GET", f"/v1.0/users/{OTHER_MAILBOX}/calendar", default_calendar(OTHER_MAILBOX))
    subscriptions.add(OWN_ID)
    subscriptions.add("synthetic-inactive-0e5", resource=OTHER_RESOURCE)
    expires_at = soon(1)
    active = await add_row(db, subscription_id=OWN_ID, expires_at=expires_at, client_state=CLIENT_STATE)
    inactive = await add_row(
        db,
        active=False,
        address=OTHER_MAILBOX,
        subscription_id="synthetic-inactive-0e5",
        client_state="SyntheticOtherState",
        delta_link=DELTA_LINK,
    )

    assert await renew(fake)(preview, payload(active)) is None
    assert await ensure(fake)(preview, payload(active)) is None
    assert await ensure(fake)(preview, payload(inactive)) is None

    assert {request.method for request in fake.requests} == {"GET", "POST"}
    assert all(request.method == "GET" for request in fake.requests if request.url.host != LOGIN_HOST)
    assert sorted(subscriptions.items) == sorted([OWN_ID, "synthetic-inactive-0e5"])
    mailbox = await row(db, active)
    assert (mailbox.subscription_id, mailbox.subscription_expires_at) == (OWN_ID, expires_at)
    switched_off = await row(db, inactive)
    assert (switched_off.subscription_id, switched_off.delta_link) == ("synthetic-inactive-0e5", DELTA_LINK)
    assert jobs.RENEW_SUBSCRIPTION not in await pending(db)


# --- no transaction across a Graph call ---


async def test_no_transaction_is_open_while_graph_is_called(
    ensuring: JobContext, fake: FakeGraph, subscriptions: Subscriptions
):
    """Observed in Postgres before every request: no other connection of the test database is inside a transaction -
    the row's read is closed, the digest committed, the final write not begun."""
    db = ensuring.database
    fake.on("GET", MASTER_CATEGORIES_PATH, collection(CATEGORIES[:3]))
    subscriptions.add(OWN_ID)
    subscriptions.add(ORPHAN_ID)
    seen: list[int] = []

    async def count_open_transactions() -> None:
        async with db.engine.connect() as connection:
            open_ = await connection.scalar(
                text(
                    "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                    "AND pid <> pg_backend_pid() AND xact_start IS NOT NULL"
                )
            )
            seen.append(open_ or 0)

    async def handle(request: httpx.Request) -> httpx.Response:
        await count_open_transactions()
        return fake(request)

    transport = httpx.MockTransport(handle)
    active = await add_row(db, subscription_id="synthetic-gone-0f6", expires_at=soon(2), client_state=CLIENT_STATE)
    await ensure(fake, transport=transport)(ensuring, payload(active))
    await renew(fake, transport=transport)(ensuring, payload(active))
    async with db.session() as session:
        await session.execute(update(Mailbox).where(Mailbox.id == active).values(active=False))
    await ensure(fake, transport=transport)(ensuring, payload(active))

    assert CREATE in requests(fake)
    assert f"delete {CREATED}" in requests(fake)
    assert len(seen) == len(fake.requests) and set(seen) == {0}


def after(fake: FakeGraph, method: str, path: str, action: Callable[[], Awaitable[None]]) -> httpx.MockTransport:
    """The fake's transport, running ``action`` once Graph answered each matching request - before the handler sees
    the answer."""

    async def handle(request: httpx.Request) -> httpx.Response:
        response = fake(request)
        if request.method == method and request.url.path == path:
            await action()
        return response

    return httpx.MockTransport(handle)


async def set_row(db: Database, mailbox_id: uuid.UUID, **values: object) -> None:
    async with db.session() as session:
        await session.execute(update(Mailbox).where(Mailbox.id == mailbox_id).values(**values))


# --- a base URL that changed ---


@pytest.mark.parametrize(
    "old_url",
    ["https://old-host.example.org/graph/notifications", FOREIGN_URLS["look-alike-host"]],
    ids=["old-base-url", "look-alike-host"],
)
async def test_the_row_s_subscription_under_another_url_is_deleted_and_replaced(
    ensuring: JobContext, fake: FakeGraph, subscriptions: Subscriptions, old_url: str
):
    subscriptions.add(OWN_ID, notification_url=old_url)
    mailbox_id = await add_row(
        ensuring.database,
        subscription_id=OWN_ID,
        expires_at=soon(1),
        client_state=CLIENT_STATE,
        synced_at=soon(-0.1),
        window_start=soon(-1),
        delta_link=DELTA_LINK,
    )

    await ensure(fake)(ensuring, payload(mailbox_id))

    assert requests(fake) == [*CONNECT, LIST, f"delete {OWN_ID}", CREATE, CATEGORY_LIST]
    assert list(subscriptions.items) == [CREATED]
    assert subscriptions.items[CREATED]["notificationUrl"] == NOTIFICATION_URL
    mailbox = await row(ensuring.database, mailbox_id)
    (client_state,) = subscriptions.client_states
    assert (mailbox.subscription_id, mailbox.client_state_digest) == (CREATED, digest(client_state))
    assert set(await pending(ensuring.database)) == {jobs.SYNC, jobs.RENEW_SUBSCRIPTION}


async def test_without_the_base_url_the_renewal_job_keeps_renewing_what_exists(
    tagging: JobContext, fake: FakeGraph, subscriptions: Subscriptions
):
    subscriptions.add(OWN_ID)
    mailbox_id = await add_row(tagging.database, subscription_id=OWN_ID, expires_at=soon(1), client_state=CLIENT_STATE)

    await renew(fake)(tagging, payload(mailbox_id))

    assert requests(fake) == [*CONNECT, f"renew {OWN_ID}"]
    assert set(await pending(tagging.database)) == {jobs.RENEW_SUBSCRIPTION}


async def test_a_listing_that_repeats_the_own_entry_renews_it_and_deletes_nothing(
    ensuring: JobContext, fake: FakeGraph, subscriptions: Subscriptions
):
    subscriptions.add(OWN_ID)
    item = dict(subscriptions.items[OWN_ID])
    fake.on("GET", SUBSCRIPTIONS_PATH, collection([item, dict(item)]))
    mailbox_id = await add_row(ensuring.database, subscription_id=OWN_ID, expires_at=soon(1), client_state=CLIENT_STATE)

    await ensure(fake)(ensuring, payload(mailbox_id))

    assert requests(fake) == [*CONNECT, LIST, f"renew {OWN_ID}", CATEGORY_LIST]
    assert list(subscriptions.items) == [OWN_ID]


# --- the next renewal follows the expiry Graph answered ---


async def test_a_create_graph_answers_with_a_short_expiry_gets_its_renewal_before_that_expiry(
    ensuring: JobContext, fake: FakeGraph, subscriptions: Subscriptions
):
    short = soon(2).strftime("%Y-%m-%dT%H:%M:%SZ")

    def create_short(request: httpx.Request) -> httpx.Response:
        body = json.loads(subscriptions.create(request).content)
        return httpx.Response(201, json={**body, "expirationDateTime": short})

    fake.on("POST", SUBSCRIPTIONS_PATH, create_short)
    mailbox_id = await add_row(ensuring.database)

    await ensure(fake)(ensuring, payload(mailbox_id))

    expires_at = (await row(ensuring.database, mailbox_id)).subscription_expires_at
    assert close(expires_at, soon(2))
    renewal = (await pending(ensuring.database))[jobs.RENEW_SUBSCRIPTION]
    assert expires_at is not None and renewal.available_at < expires_at
    # Nearer than 3 days: due once half of what is left has passed, never at once.
    assert close(renewal.available_at, await db_now(ensuring.database) + timedelta(days=1))


async def test_a_renewal_graph_answers_with_a_shorter_expiry_is_renewed_three_days_before_it(
    ensuring: JobContext, fake: FakeGraph, subscriptions: Subscriptions
):
    subscriptions.add(OWN_ID)
    answered = soon(4).strftime("%Y-%m-%dT%H:%M:%SZ")
    fake.on(
        "PATCH",
        f"{SUBSCRIPTIONS_PATH}/{OWN_ID}",
        httpx.Response(200, json={**subscriptions.items[OWN_ID], "expirationDateTime": answered}),
    )
    mailbox_id = await add_row(ensuring.database, subscription_id=OWN_ID, expires_at=soon(1), client_state=CLIENT_STATE)

    await renew(fake)(ensuring, payload(mailbox_id))

    renewal = (await pending(ensuring.database))[jobs.RENEW_SUBSCRIPTION]
    assert close(renewal.available_at, await db_now(ensuring.database) + timedelta(days=1))


# --- decision L: every create draws its own clientState ---


async def test_every_create_draws_a_new_client_state_of_64_url_safe_characters(
    ensuring: JobContext, fake: FakeGraph, subscriptions: Subscriptions
):
    mailbox_id = await add_row(ensuring.database)
    handler = ensure(fake, TokenCache())
    await handler(ensuring, payload(mailbox_id))
    subscriptions.items.pop(CREATED)  # Graph dropped it: the next run creates another

    await handler(ensuring, payload(mailbox_id))

    first, second = subscriptions.client_states
    assert first != second
    for state in (first, second):
        assert re.fullmatch(r"[A-Za-z0-9_-]{64}", state)
    assert (await row(ensuring.database, mailbox_id)).client_state_digest == digest(second)


# --- a row changed by another run ---


async def test_a_run_that_deletes_a_fresh_subscription_of_another_run_is_followed_by_one_that_repairs_it(
    ensuring: JobContext, fake: FakeGraph, subscriptions: Subscriptions
):
    """Two runs interleaved - a lease that passed, two workers: run A committed its digest and its create reached
    Graph; run B read the row then, lists A's subscription as one the row does not name and deletes it - and A stores
    it in that moment. B must leave a ``calendar.ensure_mailbox`` behind, and that run ends with one subscription."""
    db = ensuring.database
    by_a = "synthetic-created-by-a"
    mailbox_id = await add_row(db, client_state="SyntheticStateOfRunA")
    subscriptions.add(by_a)

    async def run_a_stores() -> None:
        async with db.session() as session:
            await session.execute(
                update(Mailbox)
                .where(Mailbox.id == mailbox_id)
                .values(subscription_id=by_a, subscription_expires_at=soon(6))
            )
            await queue.enqueue_many(
                session, jobs.RENEW_SUBSCRIPTION, [jobs.mailbox_job(mailbox_id)], delay=timedelta(days=3)
            )

    await ensure(fake, transport=before(fake, "DELETE", f"{SUBSCRIPTIONS_PATH}/{by_a}", run_a_stores))(
        ensuring, payload(mailbox_id)
    )

    assert subscriptions.items == {}
    assert (await row(db, mailbox_id)).subscription_id == by_a
    assert set(await pending(db)) == {jobs.RENEW_SUBSCRIPTION, jobs.ENSURE_MAILBOX}

    fake.requests.clear()
    await ensure(fake)(ensuring, payload(mailbox_id))

    assert requests(fake) == [*CONNECT, LIST, CREATE, CATEGORY_LIST]
    assert list(subscriptions.items) == [CREATED]
    assert (await row(db, mailbox_id)).subscription_id == CREATED


async def test_a_digest_another_run_committed_before_the_create_stops_this_one_and_stores_ensure(
    ensuring: JobContext, fake: FakeGraph, subscriptions: Subscriptions
):
    db = ensuring.database
    mailbox_id = await add_row(db)

    async def another_run_prepares() -> None:
        await set_row(db, mailbox_id, client_state_digest=digest("SyntheticStateOfAnotherRun"))

    await ensure(fake, transport=before(fake, "GET", SUBSCRIPTIONS_PATH, another_run_prepares))(
        ensuring, payload(mailbox_id)
    )

    assert requests(fake) == [*CONNECT, LIST]
    assert (await row(db, mailbox_id)).client_state_digest == digest("SyntheticStateOfAnotherRun")
    assert set(await pending(db)) == {jobs.ENSURE_MAILBOX}


@pytest.mark.parametrize("change", ["digest", "inactive"])
async def test_a_row_changed_between_the_create_and_its_store_gets_nothing_of_this_run(
    ensuring: JobContext, fake: FakeGraph, subscriptions: Subscriptions, change: str
):
    db = ensuring.database
    mailbox_id = await add_row(db)
    values: dict[str, object] = (
        {"client_state_digest": digest("SyntheticStateOfAnotherRun")} if change == "digest" else {"active": False}
    )

    async def changes() -> None:
        await set_row(db, mailbox_id, **values)

    await ensure(fake, transport=after(fake, "POST", SUBSCRIPTIONS_PATH, changes))(ensuring, payload(mailbox_id))

    mailbox = await row(db, mailbox_id)
    assert (mailbox.subscription_id, mailbox.subscription_expires_at) == (None, None)
    # An active row that changed is followed up; an inactive one has the job of the write that switched it off.
    assert set(await pending(db)) == ({jobs.ENSURE_MAILBOX} if change == "digest" else set())
    assert CATEGORY_LIST not in requests(fake)


async def test_a_renewal_whose_row_changed_meanwhile_writes_no_expiry_and_stores_ensure(
    ensuring: JobContext, fake: FakeGraph, subscriptions: Subscriptions
):
    db = ensuring.database
    subscriptions.add(OWN_ID)
    expires_at = soon(1)
    mailbox_id = await add_row(db, subscription_id=OWN_ID, expires_at=expires_at, client_state=CLIENT_STATE)

    async def another_run_creates() -> None:
        await set_row(db, mailbox_id, subscription_id="synthetic-newer-0a7", subscription_expires_at=expires_at)

    await renew(fake, transport=after(fake, "PATCH", f"{SUBSCRIPTIONS_PATH}/{OWN_ID}", another_run_creates))(
        ensuring, payload(mailbox_id)
    )

    mailbox = await row(db, mailbox_id)
    assert (mailbox.subscription_id, mailbox.subscription_expires_at) == ("synthetic-newer-0a7", expires_at)
    assert set(await pending(db)) == {jobs.ENSURE_MAILBOX}


async def test_a_renewal_answered_404_for_a_mailbox_switched_off_meanwhile_stores_nothing(
    ensuring: JobContext, fake: FakeGraph, subscriptions: Subscriptions
):
    db = ensuring.database
    mailbox_id = await add_row(db, subscription_id=OWN_ID, expires_at=soon(1), client_state=CLIENT_STATE)

    async def switch_off() -> None:
        await set_row(db, mailbox_id, active=False)

    await renew(fake, transport=after(fake, "PATCH", f"{SUBSCRIPTIONS_PATH}/{OWN_ID}", switch_off))(
        ensuring, payload(mailbox_id)
    )

    assert requests(fake) == [*CONNECT, f"renew {OWN_ID}"]
    assert await pending(db) == {}


# --- dry_run and an unset base URL, more ---


async def test_in_dry_run_the_renewal_guard_stores_no_renewal(
    db: Database, graph_credential, tagging: JobContext, fake: FakeGraph, subscriptions: Subscriptions
):
    preview = with_base(job_context(db, graph_credential, mode=IntegrationMode.DRY_RUN))
    mailbox_id = await add_row(
        db, subscription_id=OWN_ID, expires_at=soon(6) - timedelta(minutes=30), client_state=CLIENT_STATE
    )

    await renew(fake)(preview, payload(mailbox_id))

    assert fake.requests == []
    assert await pending(db) == {}


async def test_an_inactive_mailbox_with_a_digest_but_no_base_url_reaches_no_graph_and_is_cleared(
    tagging: JobContext, fake: FakeGraph, subscriptions: Subscriptions
):
    subscriptions.add(ORPHAN_ID)
    mailbox_id = await add_row(tagging.database, active=False, client_state=CLIENT_STATE)

    await ensure(fake)(tagging, payload(mailbox_id))

    assert fake.requests == []
    assert (await row(tagging.database, mailbox_id)).client_state_digest is None


# --- an inactive mailbox the app can no longer reach ---


async def test_an_inactive_mailbox_graph_refuses_is_cleared_without_a_delete(
    ensuring: JobContext, fake: FakeGraph, subscriptions: Subscriptions, restore_logging, capsys
):
    configure_logging(LoggingSettings(level=LogLevel.DEBUG, format=LogFormat.JSON))
    capsys.readouterr()
    subscriptions.add(OWN_ID)
    fake.on("GET", DEFAULT_CALENDAR_PATH, httpx.Response(403, json={"error": {"code": "ErrorAccessDenied"}}))
    mailbox_id = await add_row(
        ensuring.database,
        active=False,
        subscription_id=OWN_ID,
        expires_at=soon(2),
        client_state=CLIENT_STATE,
        delta_link=DELTA_LINK,
        window_start=soon(-3),
        synced_at=soon(-1),
    )

    assert await ensure(fake)(ensuring, payload(mailbox_id)) is None

    assert requests(fake) == CONNECT
    assert list(subscriptions.items) == [OWN_ID]  # ends unrenewed; the routes drop its notifications
    mailbox = await row(ensuring.database, mailbox_id)
    assert (
        mailbox.client_state_digest,
        mailbox.subscription_id,
        mailbox.subscription_expires_at,
        mailbox.delta_link,
        mailbox.delta_window_start,
        mailbox.synced_at,
    ) == (None,) * 6
    lines = [line for line in log_lines(capsys.readouterr().out) if line["event"] == "calendar_mailbox_unreachable"]
    assert [(line["level"], line["mailbox_id"], line["error"], line["status"]) for line in lines] == [
        ("warning", str(mailbox_id), "IdentityCheckError", 403)
    ]


@pytest.mark.parametrize("failure", ["429", "503", "transport", "deadline"])
async def test_an_inactive_mailbox_whose_identity_read_fails_on_its_way_is_left_for_the_retry(
    ensuring: JobContext, fake: FakeGraph, subscriptions: Subscriptions, failure: str
):
    answers: dict[str, object] = {
        "429": httpx.Response(429, json={"error": {"code": "TooManyRequests"}}),
        "503": httpx.Response(503, json={"error": {"code": "ServiceUnavailable"}}),
        "transport": httpx.ConnectError("synthetic"),
    }
    if failure in answers:
        fake.on("GET", DEFAULT_CALENDAR_PATH, answers[failure])  # ty: ignore[invalid-argument-type]
    # The deadline: the block's clock jumps past it once the token was fetched.
    clock = (lambda: 1e6 if fake.requests else 0.0) if failure == "deadline" else time.monotonic
    mailbox_id = await add_row(
        ensuring.database, active=False, subscription_id=OWN_ID, expires_at=soon(2), client_state=CLIENT_STATE
    )

    with pytest.raises(IdentityCheckError):
        await ensure(fake, clock=clock)(ensuring, payload(mailbox_id))

    mailbox = await row(ensuring.database, mailbox_id)
    assert (mailbox.subscription_id, mailbox.client_state_digest) == (OWN_ID, digest(CLIENT_STATE))


def test_the_graph_seam_shows_neither_the_settings_nor_the_address(ensuring: JobContext):
    graph = subscriptions_module._Graph(ensuring, ROW_MAILBOX, None, TokenCache(), asyncio.sleep, time.monotonic)

    assert NOTIFICATION_BASE_URL.removeprefix("https://") not in repr(graph)
    assert ROW_MAILBOX not in repr(graph)


async def test_an_inactive_mailbox_whose_delete_graph_refuses_is_left_for_the_retry(
    ensuring: JobContext, fake: FakeGraph, subscriptions: Subscriptions
):
    """Only a refused identity read means "no longer reachable": a refused delete is no reason to clear the row."""
    fake.on("DELETE", f"{SUBSCRIPTIONS_PATH}/{OWN_ID}", httpx.Response(403, json={"error": {"code": "Forbidden"}}))
    mailbox_id = await add_row(
        ensuring.database, active=False, subscription_id=OWN_ID, expires_at=soon(2), client_state=CLIENT_STATE
    )

    with pytest.raises(IntegrationRejectedError):
        await ensure(fake)(ensuring, payload(mailbox_id))

    assert (await row(ensuring.database, mailbox_id)).subscription_id == OWN_ID
