"""``calendar.ensure_mailbox`` and ``calendar.renew_subscription`` through the jobs worker (calendar-categories spec,
P0-10): the jobs the worker stores at its start, a mailbox added through ``create_mailbox`` run end to end - ensure,
sync, tag - and the lifecycle notifications that renew or re-create its subscription, all on ``run_once`` against the
real queue with the handlers ``HANDLERS`` registers, Graph behind ``FakeGraph``'s ``httpx.MockTransport``.

Every value is synthetic; no log line or ``last_error`` may hold an address, a subscription id, a ``clientState`` or
a URL.
"""

import json
import uuid
from datetime import timedelta
from functools import partial

import httpx
import pytest
from sqlalchemy import func, select, update

from app.core.db import Database
from app.core.db.models import Job, JobStatus, Mailbox
from app.core.logging import LogFormat, LoggingSettings, LogLevel, configure_logging
from app.integrations.graph.credential import TokenCache
from app.services.calendar import jobs
from app.services.calendar import subscriptions as subscriptions_module
from app.services.calendar.mailboxes import create_mailbox
from app.services.calendar.notifications import accept_lifecycle, accept_notifications
from app.services.calendar.subscriptions import ensure_mailbox, renew_subscription
from app.services.calendar.sync import sync
from app.services.calendar.tagging import tag_event
from app.services.jobs import queue
from app.services.jobs.handler import JobContext
from app.workers import jobs as worker
from tests.db.calendar.subscription_support import (
    CATEGORIES,
    CREATE,
    FOREIGN_URLS,
    IDENTITY,
    ORPHAN_ID,
    OTHER_MAILBOX,
    Subscriptions,
    add_row,
    db_now,
    digest,
    ensure,
    pending,
    renew,
    requests,
    row,
    with_base,
)
from tests.db.calendar.tagging_support import WRITTEN, written
from tests.integrations.graph.fake_graph import (
    DELTA_PATH,
    EVENT_ID,
    EVENTS_PATH,
    GRAPH_HOST,
    MASTER_CATEGORIES_PATH,
    ROW_MAILBOX,
    SUBJECT,
    SUBSCRIPTIONS_PATH,
    FakeGraph,
    collection,
    graph_event,
)

pytestmark = pytest.mark.db

FIRST_LINK = f"https://{GRAPH_HOST}{DELTA_PATH}?$deltatoken=SyntheticWorkerTokenA1"
NEXT_LINK = f"https://{GRAPH_HOST}{DELTA_PATH}?$deltatoken=SyntheticWorkerTokenB2"
CREATED, RECREATED = "synthetic-created-1", "synthetic-created-2"


@pytest.fixture
def ensuring(tagging: JobContext) -> JobContext:
    return with_base(tagging)


@pytest.fixture
def subscriptions(fake: FakeGraph) -> Subscriptions:
    fake.on("GET", MASTER_CATEGORIES_PATH, collection(CATEGORIES))
    fake.on("POST", MASTER_CATEGORIES_PATH, httpx.Response(201, json={"id": "synthetic-category"}))
    return Subscriptions(fake)


@pytest.fixture
def registered(monkeypatch, fake: FakeGraph) -> None:
    """The handlers ``HANDLERS`` holds for the calendar's four kinds, on the fake's transport with one token cache."""
    assert worker.HANDLERS[jobs.ENSURE_MAILBOX] is ensure_mailbox
    assert worker.HANDLERS[jobs.RENEW_SUBSCRIPTION] is renew_subscription
    tokens = TokenCache()
    bound = {
        jobs.ENSURE_MAILBOX: ensure(fake, tokens),
        jobs.RENEW_SUBSCRIPTION: renew(fake, tokens),
        jobs.SYNC: partial(sync, transport=fake.transport, tokens=tokens, sleep=fake.sleep),
        jobs.TAG_EVENT: partial(tag_event, transport=fake.transport, tokens=tokens, sleep=fake.sleep),
    }
    for kind, handler in bound.items():
        monkeypatch.setitem(worker.HANDLERS, kind, handler)


async def drain(context: JobContext) -> int:
    """Run the worker's cycle until no job is due; returns how many it worked."""
    state = worker.WorkerState()
    for worked in range(50):
        if not await worker.run_once(context, state):
            return worked
    raise AssertionError("the queue did not drain")


async def tag_jobs_due(db: Database) -> None:
    """Make the pending ``calendar.tag_event`` jobs due now, as their debounce would a few seconds later."""
    async with db.session() as session:
        pending_tags = (Job.kind == jobs.TAG_EVENT) & (Job.status == JobStatus.PENDING)
        await session.execute(update(Job).where(pending_tags).values(available_at=func.now()))


async def all_jobs(db: Database) -> list[Job]:
    async with db.session(write=False) as session:
        return list(await session.scalars(select(Job).order_by(Job.created_at)))


# --- the start ---


async def test_the_worker_stores_ensure_for_every_mailbox_at_its_start_once(ensuring: JobContext):
    db = ensuring.database
    active = await add_row(db)
    inactive = await add_row(db, active=False, address=OTHER_MAILBOX)

    await worker.store_start_jobs(ensuring)
    await worker.store_start_jobs(ensuring)

    found = await all_jobs(db)
    assert {(job.kind, job.status, job.dedupe_key) for job in found} == {
        (jobs.ENSURE_MAILBOX, JobStatus.PENDING, str(active)),
        (jobs.ENSURE_MAILBOX, JobStatus.PENDING, str(inactive)),
    }
    assert len(found) == 2


async def test_many_mailboxes_are_stored_chunk_by_chunk_in_the_one_transaction(ensuring: JobContext, monkeypatch):
    monkeypatch.setattr(subscriptions_module, "ENQUEUE_CHUNK", 2)
    sizes: list[int] = []
    enqueue_many = queue.enqueue_many

    async def counted(session, kind, new_jobs, **kwargs):
        sizes.append(len(new_jobs))
        return await enqueue_many(session, kind, new_jobs, **kwargs)

    monkeypatch.setattr(subscriptions_module.queue, "enqueue_many", counted)
    db = ensuring.database
    mailbox_ids = {await add_row(db, address=f"synthetic-chunk-{n}@example.org") for n in range(5)}

    async with db.session() as session:
        assert await subscriptions_module.ensure_every_mailbox(session) == 5

    assert sizes == [2, 2, 1]

    found = await all_jobs(db)
    assert {(job.kind, job.dedupe_key) for job in found} == {(jobs.ENSURE_MAILBOX, str(id_)) for id_ in mailbox_ids}
    assert len(found) == 5


async def test_without_mailboxes_the_start_stores_nothing(ensuring: JobContext):
    await worker.store_start_jobs(ensuring)

    assert await all_jobs(ensuring.database) == []


# --- end to end ---


async def test_a_mailbox_added_through_the_service_is_subscribed_synced_and_its_event_tagged(
    ensuring: JobContext, fake: FakeGraph, subscriptions: Subscriptions, registered
):
    db = ensuring.database
    fake.on(
        "GET",
        DELTA_PATH,
        collection([graph_event()], delta_link=FIRST_LINK),
        collection([graph_event(categories=["Teams"])], delta_link=NEXT_LINK),
    )
    fake.on("PATCH", f"{EVENTS_PATH}/{EVENT_ID}", WRITTEN)
    async with db.session() as session:
        mailbox_id = (await create_mailbox(session, address=ROW_MAILBOX)).id

    assert await drain(ensuring) == 2  # ensure, sync
    await tag_jobs_due(db)  # the sync's tag job is debounced as a notification's (decision D)
    assert await drain(ensuring) == 1  # tag

    assert list(subscriptions.items) == [CREATED]
    assert written(fake) == [{"categories": ["Teams"]}]
    mailbox = await row(db, mailbox_id)
    assert (mailbox.subscription_id, mailbox.delta_link) == (CREATED, FIRST_LINK)
    finished = {job.kind: job.status for job in await all_jobs(db) if job.status is not JobStatus.PENDING}
    assert finished == {
        jobs.ENSURE_MAILBOX: JobStatus.SUCCEEDED,
        jobs.SYNC: JobStatus.SUCCEEDED,
        jobs.TAG_EVENT: JobStatus.SUCCEEDED,
    }
    renewal = (await pending(db))[jobs.RENEW_SUBSCRIPTION]
    assert abs(renewal.available_at - (await db_now(db) + timedelta(days=3))) < timedelta(minutes=1)

    # A change notification of the new subscription is attributed: its `clientState` is the one the row digests.
    (client_state,) = subscriptions.client_states
    assert mailbox.client_state_digest == digest(client_state)
    async with db.session() as session:
        change = {"subscriptionId": CREATED, "clientState": client_state, "resourceData": {"id": EVENT_ID}}
        await accept_notifications(session, [change])
    assert jobs.TAG_EVENT in await pending(db)


async def test_reauthorization_renews_and_a_removed_subscription_is_created_again_and_synced(
    ensuring: JobContext, fake: FakeGraph, subscriptions: Subscriptions, registered
):
    db = ensuring.database
    fake.on(
        "GET",
        DELTA_PATH,
        collection([], delta_link=FIRST_LINK),
        collection([graph_event(categories=["Teams"])], delta_link=NEXT_LINK),
    )
    async with db.session() as session:
        mailbox_id = (await create_mailbox(session, address=ROW_MAILBOX)).id
    await drain(ensuring)
    (client_state,) = subscriptions.client_states

    def lifecycle(event: str, subscription_id: str, state: str) -> dict:
        return {"subscriptionId": subscription_id, "clientState": state, "lifecycleEvent": event}

    # `reauthorizationRequired` a day before the end: the renewal waiting for later is pulled forward and sent.
    async with db.session() as session:
        await session.execute(
            update(Mailbox)
            .where(Mailbox.id == mailbox_id)
            .values(subscription_expires_at=func.now() + timedelta(days=1))
        )
        await accept_lifecycle(session, [lifecycle("reauthorizationRequired", CREATED, client_state)])
    fake.requests.clear()

    assert await drain(ensuring) == 1

    assert requests(fake) == [IDENTITY, f"renew {CREATED}"]
    expires_at = (await row(db, mailbox_id)).subscription_expires_at
    assert expires_at is not None
    assert abs(expires_at - (await db_now(db) + timedelta(days=6))) < timedelta(minutes=1)

    # `subscriptionRemoved`: Graph dropped it; ensure creates a new one, and the sync reads what was missed.
    subscriptions.items.pop(CREATED)
    async with db.session() as session:
        await accept_lifecycle(session, [lifecycle("subscriptionRemoved", CREATED, client_state)])
    fake.requests.clear()

    await drain(ensuring)

    assert CREATE in requests(fake)
    assert any(request.url.path == DELTA_PATH for request in fake.requests)
    assert list(subscriptions.items) == [RECREATED]
    mailbox = await row(db, mailbox_id)
    assert (mailbox.subscription_id, mailbox.client_state_digest) == (RECREATED, digest(subscriptions.client_states[1]))
    assert mailbox.delta_link == NEXT_LINK
    assert {job.status for job in await all_jobs(db) if job.kind != jobs.RENEW_SUBSCRIPTION} == {JobStatus.SUCCEEDED}


# --- logs and last_error ---


async def test_no_log_line_or_last_error_holds_an_address_a_subscription_id_a_client_state_or_a_url(
    ensuring: JobContext, fake: FakeGraph, subscriptions: Subscriptions, registered, restore_logging, capsys, caplog
):
    configure_logging(LoggingSettings(level=LogLevel.DEBUG, format=LogFormat.JSON))
    capsys.readouterr()
    db = ensuring.database
    subscriptions.add(ORPHAN_ID)
    subscriptions.add("synthetic-foreign-0c3", notification_url=FOREIGN_URLS["look-alike-host"])
    fake.on("GET", MASTER_CATEGORIES_PATH, collection(CATEGORIES[:2]))

    def arrives_then_fails(request: httpx.Request) -> httpx.Response:
        subscriptions.create(request)
        raise httpx.ReadError(f"synthetic: lost the answer for {ROW_MAILBOX}")

    fake.on("POST", SUBSCRIPTIONS_PATH, arrives_then_fails, subscriptions.create)
    fake.on("GET", DELTA_PATH, collection([graph_event()], delta_link=FIRST_LINK))
    fake.on("PATCH", f"{EVENTS_PATH}/{EVENT_ID}", WRITTEN)
    mailbox_id = await add_row(db)
    await worker.store_start_jobs(ensuring)

    assert await worker.run_once(ensuring, worker.WorkerState()) is True
    (failed,) = await all_jobs(db)
    assert (failed.status, failed.last_error) == (JobStatus.PENDING, "OutcomeUnknownError")
    async with db.session() as session:
        await session.execute(update(Job).values(available_at=func.now()))
    await drain(ensuring)

    assert list(subscriptions.items) == ["synthetic-foreign-0c3", "synthetic-created-2"]
    assert (await row(db, mailbox_id)).subscription_id == "synthetic-created-2"
    output = capsys.readouterr().out
    events = {json.loads(line)["event"] for line in output.splitlines()}
    assert {"calendar_mailbox_ensured", "calendar_subscriptions_left", "calendar_category_created"} <= events
    private = [
        ROW_MAILBOX,
        SUBJECT,
        EVENT_ID,
        ORPHAN_ID,
        "synthetic-foreign-0c3",
        "synthetic-created-1",
        "synthetic-created-2",
        "knotum.example.org",
        "SyntheticWorkerTokenA1",
        *subscriptions.client_states,
        *(digest(state).hex() for state in subscriptions.client_states),
    ]
    last_errors = [job.last_error or "" for job in await all_jobs(db)]
    for text_ in (output, caplog.text, *last_errors):
        for value in private:
            assert value not in text_
    assert str(mailbox_id) in output


async def test_a_handler_s_failure_for_an_unknown_mailbox_never_names_it(ensuring: JobContext, registered):
    """A payload of the right shape for a mailbox that is gone succeeds and names only the id."""
    async with ensuring.database.session() as session:
        await queue.enqueue_many(session, jobs.ENSURE_MAILBOX, [jobs.mailbox_job(uuid.uuid4())])

    assert await drain(ensuring) == 1
    (job,) = await all_jobs(ensuring.database)
    assert (job.status, job.last_error) == (JobStatus.SUCCEEDED, None)
