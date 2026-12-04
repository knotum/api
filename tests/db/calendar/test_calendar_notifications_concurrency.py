"""Graph's routes across real transactions (calendar-categories spec, P0-6; decision D): every request runs on the
app's own session - one transaction, committed before the answer - and storms arrive concurrently.

These tests commit, so they cannot run on the rolled-back ``session`` fixture; the fixture clears ``calendar.mailbox``
and ``system.job`` before and after, as the other concurrency tests do. All data is synthetic.
"""

import asyncio
import random
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, func, select

from app.core.db import Database
from app.core.db.models import Job, JobStatus, Mailbox
from app.main import app
from app.services.calendar import jobs
from app.services.calendar.notifications import client_state_digest

pytestmark = pytest.mark.db

STATE = "synthetic-client-state"


@pytest.fixture
async def graph(db: Database) -> AsyncIterator[AsyncClient]:
    """A client of Graph's routes on the app's real session dependency, against the test database."""
    async with db.session() as cleanup:
        await cleanup.execute(delete(Job))
        await cleanup.execute(delete(Mailbox))
    app.state.database = db
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://testserver/graph"
        ) as client:
            yield client
    finally:
        del app.state.database
        async with db.session() as cleanup:
            await cleanup.execute(delete(Job))
            await cleanup.execute(delete(Mailbox))


async def _mailbox(db: Database) -> Mailbox:
    async with db.session() as session:
        mailbox = Mailbox(
            address=f"lessons.{uuid.uuid4().hex[:8]}@example.org",
            subscription_id=f"subscription-{uuid.uuid4()}",
            client_state_digest=client_state_digest(STATE),
        )
        session.add(mailbox)
    return mailbox


def _change(mailbox: Mailbox, event_id: str) -> dict[str, Any]:
    return {"subscriptionId": mailbox.subscription_id, "clientState": STATE, "resourceData": {"id": event_id}}


async def test_fifty_concurrent_requests_for_one_event_store_one_job_within_the_bounds(
    db: Database, graph: AsyncClient
):
    mailbox = await _mailbox(db)

    responses = await asyncio.gather(*[
        graph.post("/notifications", json={"value": [_change(mailbox, "AAMkSyntheticEvent==")]}) for _ in range(50)
    ])

    assert {response.status_code for response in responses} == {202}
    async with db.session(write=False) as check:
        stored = (await check.execute(select(Job.kind, Job.status, Job.available_at - Job.created_at))).all()
    assert len(stored) == 1
    kind, status, delay = stored[0]
    assert (kind, status) == (jobs.TAG_EVENT, JobStatus.PENDING)
    assert jobs.TAG_DELAY <= delay <= jobs.TAG_MAX_DELAY


async def test_concurrent_requests_naming_overlapping_events_in_any_order_never_deadlock(
    db: Database, graph: AsyncClient
):
    """Each request names the same forty events of two mailboxes in its own order; the rows of every insert go in
    in key order, so the requests wait for each other instead of deadlocking into a 500."""
    mailboxes = [await _mailbox(db), await _mailbox(db)]
    pairs = [(mailbox, f"AAMkEvent{n:03d}==") for mailbox in mailboxes for n in range(20)]
    shuffler = random.Random(6)

    for _ in range(2):
        bodies = [
            {"value": [_change(mailbox, event) for mailbox, event in shuffler.sample(pairs, len(pairs))]}
            for _ in range(12)
        ]
        responses = await asyncio.gather(*[graph.post("/notifications", json=body) for body in bodies])
        assert {response.status_code for response in responses} == {202}

    async with db.session(write=False) as check:
        stored = await check.scalar(select(func.count()).select_from(Job).where(Job.status == JobStatus.PENDING))
    assert stored == len(pairs)
