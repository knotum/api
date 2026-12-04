"""``calendar.tag_event`` through the jobs worker (calendar-categories spec, P0-9; decisions D, E, I and P; ADR 0011,
points 4 and 7): ``run_once`` against the real queue with the handler ``HANDLERS`` registers, Graph behind
``FakeGraph``'s ``httpx.MockTransport`` - its transport is the one seam bound for the test - and Discord behind one.

Every time is asserted against the database's clock, read before and after the cycle.
"""

import json
import uuid
from collections.abc import Sequence
from datetime import datetime, timedelta
from functools import partial

import httpx
import pytest
import structlog
from sqlalchemy import func, select, update

from app.core.db import Database
from app.core.db.models import Job, JobStatus, Mailbox
from app.core.logging import LogFormat, LoggingSettings, LogLevel, configure_logging
from app.integrations.alerts.client import post_alert
from app.integrations.graph.credential import TokenCache
from app.services.calendar import jobs
from app.services.calendar.notifications import accept_notifications, client_state_digest
from app.services.calendar.tagging import tag_event
from app.services.jobs import queue
from app.services.jobs.handler import JobContext
from app.workers import jobs as worker
from tests.db.calendar.tagging_support import (
    ALERT_URL,
    CONNECT,
    EVENT_PATH,
    EXPANDED,
    IDENTITY,
    PRIVATE,
    READ,
    WRITE,
    WRITTEN,
    add_mailbox,
    calls,
    handler,
    job_context,
    master,
    single,
    written,
)
from tests.integrations.graph.fake_graph import EVENT_ID, EVENTS_PATH, FakeGraph, graph_event

pytestmark = pytest.mark.db

STATE = "synthetic-tagging-client-state"


@pytest.fixture
def registered(monkeypatch, fake: FakeGraph) -> None:
    """The handler ``HANDLERS`` holds for the kind, on the fake's transport with one token cache for the test."""
    assert worker.HANDLERS[jobs.TAG_EVENT] is tag_event
    monkeypatch.setitem(worker.HANDLERS, jobs.TAG_EVENT, handler(fake, TokenCache()))


async def _store(db: Database, mailbox_id: uuid.UUID, event_ids: Sequence[str] = (EVENT_ID,)) -> None:
    """Store the jobs due at once, as the notification route stores them once their debounce passed."""
    async with db.session() as session:
        await queue.enqueue_many(session, jobs.TAG_EVENT, [jobs.event_job(mailbox_id, id_) for id_ in event_ids])


async def _jobs(db: Database) -> list[Job]:
    async with db.session(write=False) as session:
        return list(await session.scalars(select(Job).order_by(Job.created_at)))


async def _now(db: Database) -> datetime:
    async with db.session(write=False) as session:
        return (await session.execute(select(func.now()))).scalar_one()


async def _make_due(db: Database) -> None:
    async with db.session() as session:
        await session.execute(update(Job).where(Job.status == JobStatus.PENDING).values(available_at=func.now()))


async def _drain(context: JobContext, limit: int = 200) -> int:
    worked = 0
    state = worker.WorkerState()
    while await worker.run_once(context, state):
        worked += 1
        assert worked <= limit
    return worked


class _Webhook:
    def __init__(self, answer: httpx.Response | Exception) -> None:
        self.posts: list[httpx.Request] = []
        self._answer = answer

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.posts.append(request)
        if isinstance(self._answer, Exception):
            raise self._answer
        return self._answer


def _webhook(monkeypatch, answer: httpx.Response | Exception | None = None) -> _Webhook:
    webhook = _Webhook(httpx.Response(204) if answer is None else answer)
    monkeypatch.setattr(worker, "post_alert", partial(post_alert, transport=httpx.MockTransport(webhook)))
    return webhook


# --- end to end ---


async def test_a_stored_job_ends_succeeded_and_the_event_has_its_category(
    tagging: JobContext, fake: FakeGraph, registered
):
    fake.on("GET", EVENT_PATH, single())
    fake.on("PATCH", EVENT_PATH, WRITTEN)
    await _store(tagging.database, await add_mailbox(tagging.database))

    assert await _drain(tagging) == 1

    ((status, attempts, last_error),) = [
        (job.status, job.attempts, job.last_error) for job in await _jobs(tagging.database)
    ]
    assert (status, attempts, last_error) == (JobStatus.SUCCEEDED, 1, None)
    assert calls(fake) == [*CONNECT, READ, WRITE]
    assert written(fake) == [{"categories": ["Teams"]}]


async def test_a_storm_of_notifications_costs_one_read_and_one_write_per_event(
    tagging: JobContext, fake: FakeGraph, registered
):
    """Twenty events moved in a row, each named by several notifications in several requests (goal 6)."""
    db = tagging.database
    async with db.session() as session:
        mailbox = Mailbox(
            address="synthetic-lessons-row@example.org",
            subscription_id=f"subscription-{uuid.uuid4()}",
            client_state_digest=client_state_digest(STATE),
        )
        session.add(mailbox)
        await session.flush()
        mailbox_id, subscription_id = mailbox.id, mailbox.subscription_id
    event_ids = [f"AAMkSyntheticStormEvent{number:02d}==" for number in range(20)]
    for event_id in event_ids:
        fake.on("GET", f"{EVENTS_PATH}/{event_id}", httpx.Response(200, json=graph_event(id=event_id)))
        fake.on("PATCH", f"{EVENTS_PATH}/{event_id}", WRITTEN)

    def change(event_id: str) -> dict[str, object]:
        return {
            "subscriptionId": subscription_id,
            "clientState": STATE,
            "changeType": "updated",
            "resourceData": {"@odata.type": "#Microsoft.Graph.Event", "id": event_id},
        }

    for _ in range(3):
        async with db.session() as session:
            await accept_notifications(session, [change(event_id) for event_id in event_ids])
    async with db.session() as session:
        await accept_notifications(session, [change(event_id) for event_id in reversed(event_ids)])
    await _make_due(db)

    assert await _drain(tagging) == 20

    stored = await _jobs(db)
    assert len(stored) == 20
    assert {job.status for job in stored} == {JobStatus.SUCCEEDED}
    assert {job.payload["mailbox_id"] for job in stored} == {str(mailbox_id)}
    for event_id in event_ids:
        path = f"{EVENTS_PATH}/{event_id}"
        assert calls(fake, path).count(READ) == 1
        assert calls(fake, path).count(WRITE) == 1


# --- decision E: the retries of a write ---


async def test_a_throttled_write_fails_the_attempt_and_the_job_waits_out_its_retry_after(
    tagging: JobContext, fake: FakeGraph, registered
):
    fake.on("GET", EVENT_PATH, single())
    fake.on("PATCH", EVENT_PATH, httpx.Response(429, headers={"Retry-After": "600"}))
    await _store(tagging.database, await add_mailbox(tagging.database))

    before = await _now(tagging.database)
    assert await worker.run_once(tagging, worker.WorkerState()) is True
    after = await _now(tagging.database)

    (job,) = await _jobs(tagging.database)
    assert (job.status, job.attempts, job.last_error) == (JobStatus.PENDING, 1, "IntegrationRejectedError 429")
    assert before + timedelta(seconds=600) <= job.available_at <= after + timedelta(seconds=600)
    assert calls(fake) == [*CONNECT, READ, WRITE]


@pytest.mark.parametrize(
    ("again", "writes"),
    [(single(categories=["Teams"]), 0), (single(), 1)],
    ids=["arrived", "lost"],
)
async def test_a_write_whose_outcome_is_unknown_is_retried_and_the_retry_reads_first(
    tagging: JobContext, fake: FakeGraph, registered, again: httpx.Response, writes: int
):
    fake.on("GET", EVENT_PATH, single(), again)
    fake.on("PATCH", EVENT_PATH, httpx.Response(503), WRITTEN)
    await _store(tagging.database, await add_mailbox(tagging.database))

    assert await worker.run_once(tagging, worker.WorkerState()) is True
    (job,) = await _jobs(tagging.database)
    assert (job.status, job.attempts) == (JobStatus.PENDING, 1)
    assert job.last_error is not None and job.last_error.startswith("OutcomeUnknownError")

    await _make_due(tagging.database)
    assert await worker.run_once(tagging, worker.WorkerState()) is True

    (job,) = await _jobs(tagging.database)
    assert (job.status, job.attempts) == (JobStatus.SUCCEEDED, 2)
    assert calls(fake) == [*CONNECT, READ, WRITE, IDENTITY, READ, *[WRITE] * writes]
    assert written(fake) == [{"categories": ["Teams"]}] * (1 + writes)


# --- decision P through the worker: one report, the job succeeded ---


async def test_a_changed_exception_is_reported_once_while_the_job_succeeds(
    db, graph_credential, tagging: JobContext, fake: FakeGraph, registered, monkeypatch, restore_logging, capsys
):
    configure_logging(LoggingSettings(level=LogLevel.DEBUG, format=LogFormat.JSON))
    capsys.readouterr()
    webhook = _webhook(monkeypatch)
    context = job_context(db, graph_credential, alert_url=ALERT_URL)
    fake.on(
        "GET",
        EVENT_PATH,
        master(),
        master(exceptions={"AAMkSyntheticExceptionA==": ["Abgesagt"]}),
        master(categories=["Teams"], exceptions={"AAMkSyntheticExceptionA==": ["Teams"]}),
    )
    fake.on("PATCH", EVENT_PATH, WRITTEN)
    await _store(db, await add_mailbox(db))

    assert await _drain(context) == 1

    (job,) = await _jobs(db)
    assert (job.status, job.attempts, job.last_error) == (JobStatus.SUCCEEDED, 1, None)
    assert calls(fake) == [*CONNECT, READ, EXPANDED, WRITE, EXPANDED]
    (post,) = webhook.posts
    alert = json.loads(post.content)["content"]
    assert alert == f"knotum API job reported: calendar.tag_event {job.id} (ExceptionCategoryChanged)"
    output = capsys.readouterr().out
    # The handler's lines carry the job's id, bound for the handler's own task only.
    lines = [json.loads(line) for line in output.splitlines()]
    (tagged,) = [line for line in lines if line["event"] == "calendar_event_tagged"]
    assert tagged["job_id"] == str(job.id)
    assert "job_id" not in structlog.contextvars.get_contextvars()
    for private in (*PRIVATE, "AAMkSyntheticExceptionA==", "Abgesagt"):
        assert private not in alert
        assert private not in output


async def test_a_failing_alert_changes_nothing_about_the_job(
    db, graph_credential, tagging: JobContext, fake: FakeGraph, registered, monkeypatch
):
    webhook = _webhook(monkeypatch, httpx.ConnectError("synthetic"))
    context = job_context(db, graph_credential, alert_url=ALERT_URL)
    fake.on(
        "GET",
        EVENT_PATH,
        master(),
        master(exceptions={"AAMkSyntheticExceptionA==": ["Abgesagt"]}),
        master(categories=["Teams"], exceptions={}),
    )
    fake.on("PATCH", EVENT_PATH, WRITTEN)
    await _store(db, await add_mailbox(db))
    state = worker.WorkerState()

    assert await worker.run_once(context, state) is True
    assert await worker.run_once(context, state) is False

    (job,) = await _jobs(db)
    assert (job.status, job.attempts, job.last_error) == (JobStatus.SUCCEEDED, 1, None)
    assert len(webhook.posts) == 1
    assert state.degraded is False
    assert len(written(fake)) == 1


async def test_a_job_without_a_finding_posts_nothing(
    db, graph_credential, tagging: JobContext, fake: FakeGraph, registered, monkeypatch
):
    webhook = _webhook(monkeypatch)
    context = job_context(db, graph_credential, alert_url=ALERT_URL)
    exceptions = {"AAMkSyntheticExceptionA==": ["Abgesagt"]}
    fake.on(
        "GET", EVENT_PATH, master(), master(exceptions=exceptions), master(categories=["Teams"], exceptions=exceptions)
    )
    fake.on("PATCH", EVENT_PATH, WRITTEN)
    await _store(db, await add_mailbox(db))

    assert await _drain(context) == 1

    (job,) = await _jobs(db)
    assert job.status is JobStatus.SUCCEEDED
    assert webhook.posts == []


# --- what a failed attempt stores and reports ---


async def test_no_last_error_or_alert_names_the_event_the_address_a_subject_or_a_location(
    db, graph_credential, tagging: JobContext, fake: FakeGraph, registered, monkeypatch, restore_logging, capsys
):
    """Every attempt fails until the job is ``failed``: what it stores, logs and posts names none of it."""
    configure_logging(LoggingSettings(level=LogLevel.DEBUG, format=LogFormat.JSON))
    capsys.readouterr()
    webhook = _webhook(monkeypatch)
    context = job_context(db, graph_credential, alert_url=ALERT_URL)
    fake.on("GET", EVENT_PATH, single(location={"displayName": "+49 170 0000000"}))
    fake.on("PATCH", EVENT_PATH, httpx.Response(503, json={"error": {"code": "x", "message": f"bad {EVENT_ID}"}}))
    mailbox_id = await add_mailbox(db)
    async with db.session() as session:
        await queue.enqueue(session, jobs.TAG_EVENT, jobs.event_job(mailbox_id, EVENT_ID).payload, max_attempts=2)

    for _ in range(2):
        await _make_due(db)
        assert await worker.run_once(context, worker.WorkerState()) is True

    (job,) = await _jobs(db)
    assert job.status is JobStatus.FAILED
    assert job.last_error is not None and job.last_error.startswith("OutcomeUnknownError")
    (post,) = webhook.posts
    alert = json.loads(post.content)["content"]
    assert alert.startswith(f"knotum API job failed: {jobs.TAG_EVENT} {job.id}")
    output = capsys.readouterr().out
    for text in (job.last_error, alert, output):
        for private in (*PRIVATE, "+49 170 0000000"):
            assert private not in text
