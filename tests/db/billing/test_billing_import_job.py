"""The calendar import as a job (billing spec, SF4-4; decision AE; BIL-27): the handler ``HANDLERS`` registers and
the worker's start, on their own sessions against Postgres, Graph behind ``FakeGraph``'s ``httpx.MockTransport``.

These tests commit - the handler opens its own transactions - so the fixtures clear the jobs, the sync states, the
series' occurrences and the student's lessons before and after. Every name is synthetic.
"""

import asyncio
import datetime as dt
import uuid
from collections.abc import AsyncIterator
from dataclasses import asdict
from functools import partial

import httpx
import pytest
from sqlalchemy import delete, func, select

from app.api.v1.billing.schemas import CalendarImportStatus, SyncStatusResponse
from app.core.config import Settings
from app.core.db import Database
from app.core.db.models import CalendarEvent, Job, JobStatus, Lesson, Party, SyncSource, SyncState
from app.integrations.graph.credential import TokenCache
from app.services.billing import calendar
from app.services.billing.jobs import IMPORT_CALENDAR, IMPORT_INTERVAL, import_calendar_job
from app.services.billing.sync_state import record_sync, sync_status
from app.services.jobs.handler import Handler, JobContext
from app.workers import jobs as worker
from tests.db.billing.calendar_support import (
    MAX,
    NOW,
    answer_view,
    fixture_events,
    graph_settings,
    new_student,
    reader,
    snapshot,
)
from tests.db.billing.charge_support import CHARGING
from tests.integrations.graph.fake_graph import VIEW_PATH, Credential, FakeGraph

pytestmark = pytest.mark.db

SERIES = [event["id"] for event in fixture_events("g2-series-first-read")]
EARLIER = NOW - dt.timedelta(hours=1)
# Decision AE's window: 28 Berlin days back to 63 ahead, their Berlin midnights in UTC. 2026-12-15T12:00Z is 13:00 on
# 15 Dec in Berlin; 2026-12-15T23:30Z is 00:30 on 16 Dec there, a day later than in UTC.
WINDOW = ("2026-11-16T23:00:00Z", "2027-02-16T23:00:00Z")
WINDOW_AFTER_BERLIN_MIDNIGHT = ("2026-11-17T23:00:00Z", "2027-02-17T23:00:00Z")
UNAVAILABLE = httpx.Response(503, json={"error": {"code": "ServiceUnavailable"}})


@pytest.fixture(scope="module")
def credential() -> Credential:
    return Credential.generate()


@pytest.fixture
def fake() -> FakeGraph:
    return FakeGraph()


async def _clear(db: Database) -> None:
    async with db.session() as cleanup:
        await cleanup.execute(delete(Job))
        await cleanup.execute(delete(SyncState))


@pytest.fixture
async def context(db: Database, credential: Credential) -> AsyncIterator[JobContext]:
    """The worker's context with the lesson calendar configured on the synthetic tenant."""
    await _clear(db)
    try:
        settings = Settings(_env_file=None).model_copy(update={"graph": graph_settings(credential)})
        yield JobContext(database=db, settings=settings)
    finally:
        await _clear(db)


@pytest.fixture
async def student(db: Database) -> AsyncIterator[uuid.UUID]:
    """A committed synthetic student; afterwards the series' occurrences, its lessons and the party are removed."""
    async with db.session() as setup:
        student_id = await new_student(setup, MAX)
    try:
        yield student_id
    finally:
        async with db.session() as cleanup:
            await cleanup.execute(delete(Lesson).where(Lesson.student_party_id == student_id))
            await cleanup.execute(delete(CalendarEvent).where(CalendarEvent.external_id.in_(SERIES)))
            await cleanup.execute(delete(Party).where(Party.id == student_id))


def _handler(fake: FakeGraph, now: dt.datetime = NOW) -> Handler:
    """``import_calendar_job`` on the fake's transport, at ``now``."""
    return partial(
        import_calendar_job, transport=fake.transport, tokens=TokenCache(), sleep=fake.sleep, now=lambda: now
    )


def _unconfigured(context: JobContext, unset: str) -> JobContext:
    graph = context.settings.graph.model_copy(update={unset: None})
    return JobContext(database=context.database, settings=context.settings.model_copy(update={"graph": graph}))


async def _imports(db: Database) -> list[Job]:
    async with db.session(write=False) as session:
        return list(await session.scalars(select(Job).where(Job.kind == IMPORT_CALENDAR)))


async def _state(db: Database) -> SyncState | None:
    async with db.session(write=False) as session:
        return await session.get(SyncState, SyncSource.CALENDAR_IMPORT)


async def _status(db: Database) -> CalendarImportStatus:
    """The import's entry as ``GET /sync-status`` answers it."""
    async with db.session(write=False) as session:
        return SyncStatusResponse.from_model(await sync_status(session)).calendar_import


async def _rows(db: Database) -> list[tuple[str, str, str]]:
    """The lessons and occurrences, byte for byte (``snapshot``) - the sync state left out."""
    async with db.session(write=False) as session:
        return [row for row in await snapshot(session) if row[0] != "sync"]


async def _db_now(db: Database) -> dt.datetime:
    async with db.session(write=False) as session:
        return (await session.execute(select(func.now()))).scalar_one()


def _counts(**changed: int) -> dict[str, int]:
    keys = ("occurrences", "lessons_created", "lessons_updated", "lessons_removed", "changed", "unassigned", "deleted")
    return {key: changed.get(key, 0) for key in keys}


@pytest.mark.parametrize(
    ("now", "window"),
    [(NOW, WINDOW), (dt.datetime(2026, 12, 15, 23, 30, tzinfo=dt.UTC), WINDOW_AFTER_BERLIN_MIDNIGHT)],
)
async def test_a_run_imports_the_window_around_today_and_stores_exactly_one_successor(
    context: JobContext, fake: FakeGraph, student: uuid.UUID, now: dt.datetime, window: tuple[str, str]
):
    """A second run - a repeated job - stores its lessons and its successor no second time; today is Berlin's."""
    assert worker.HANDLERS[IMPORT_CALENDAR] is import_calendar_job
    db = context.database
    answer_view(fake, fixture_events("g2-series-first-read"))
    before = await _db_now(db)

    assert await _handler(fake, now - dt.timedelta(minutes=1))(context, {}) is None
    assert await _handler(fake, now)(context, {}) is None
    after = await _db_now(db)

    views = {
        (request.url.params["startDateTime"], request.url.params["endDateTime"])
        for request in fake.requests
        if request.url.path == VIEW_PATH
    }
    assert views == {window}
    (successor,) = await _imports(db)
    assert (successor.status, successor.payload, successor.dedupe_key) == (JobStatus.PENDING, {}, "lesson-calendar")
    assert before + IMPORT_INTERVAL <= successor.available_at <= after + IMPORT_INTERVAL
    state = await _state(db)
    assert state is not None
    assert (state.succeeded_at, state.attempted_at, state.failure, state.counts) == (
        now,
        now,
        None,
        _counts(occurrences=3),
    )
    assert len([row for row in await _rows(db) if row[0] == "lesson"]) == 3


@pytest.mark.parametrize(
    ("runs_before", "reported"),
    [
        ([], True),
        (["fails"], False),
        (["succeeds"], True),
        (["succeeds", "fails"], False),
        (["fails", "succeeds"], True),
    ],
)
async def test_a_calendar_that_cannot_be_read_is_recorded_reported_once_per_outage_and_followed_by_a_successor(
    context: JobContext, fake: FakeGraph, student: uuid.UUID, runs_before: list[str], reported: bool
):
    """No failed job, no lesson changed; the failure keeps the last success and its counts. Only an outage's first
    failing run reports, also when no run ever succeeded; a success re-arms the report."""
    db = context.database
    succeeded = None
    for hours, outcome in enumerate(runs_before):
        ran_at = EARLIER - dt.timedelta(hours=len(runs_before) - hours)
        if outcome == "succeeds":
            answer_view(fake, fixture_events("g2-series-first-read"))
            succeeded = ran_at
        else:
            fake.on("GET", VIEW_PATH, UNAVAILABLE)
        await _handler(fake, ran_at)(context, {})
    fake.on("GET", VIEW_PATH, UNAVAILABLE)
    rows = await _rows(db)

    label = await _handler(fake)(context, {})

    assert label == ("CalendarImportFailing" if reported else None)
    assert await _rows(db) == rows
    status = await _status(db)
    assert (status.succeeded_at, status.attempted_at, status.failure) == (succeeded, NOW, "calendar_unavailable")
    counts = None if status.counts is None else status.counts.model_dump()
    assert counts == (None if succeeded is None else _counts(occurrences=3, lessons_created=3))
    assert [job.status for job in await _imports(db)] == [JobStatus.PENDING]


@pytest.mark.parametrize(("unset", "stored"), [(None, 1), ("mailbox", 0), ("calendar_name", 0)])
async def test_the_start_stores_one_import_due_at_once_only_while_the_lesson_calendar_is_configured(
    context: JobContext, unset: str | None, stored: int
):
    started = context if unset is None else _unconfigured(context, unset)

    await worker.store_start_jobs(started)
    await worker.store_start_jobs(started)

    imports, now = await _imports(context.database), await _db_now(context.database)
    assert len(imports) == stored
    assert all(job.available_at <= now for job in imports)


@pytest.mark.parametrize("unset", ["mailbox", "calendar_name"])
async def test_a_stored_import_without_the_lesson_calendar_ends_without_a_successor_or_a_read(
    context: JobContext, fake: FakeGraph, unset: str
):
    label = await _handler(fake)(_unconfigured(context, unset), {})

    assert (label, fake.requests, await _imports(context.database), await _state(context.database)) == (
        None,
        [],
        [],
        None,
    )


async def test_a_run_beside_the_route_waits_for_it_and_changes_nothing_twice(
    context: JobContext, fake: FakeGraph, student: uuid.UUID
):
    """The route's import holds the calendar's lock uncommitted; the job's run waits, then finds every lesson."""
    db = context.database
    answer_view(fake, fixture_events("g2-series-first-read"))
    route = db.session_factory()
    try:
        counts = await calendar.import_calendar(
            route,
            reader(fake, context.settings.graph),
            first_day=dt.date(2026, 11, 23),
            last_day=dt.date(2026, 12, 13),
            now=EARLIER,
            charging=CHARGING,
        )
        await record_sync(route, SyncSource.CALENDAR_IMPORT, now=EARLIER, counts=asdict(counts))
        job = asyncio.create_task(_handler(fake)(context, {}))
        await asyncio.sleep(0.5)
        assert not job.done(), "the job's run waits for the route's"

        await route.commit()
        assert await asyncio.wait_for(job, timeout=10) is None
    finally:
        await route.close()

    assert len([row for row in await _rows(db) if row[0] == "lesson"]) == 3
    state = await _state(db)
    assert state is not None
    assert (state.succeeded_at, state.counts) == (NOW, _counts(occurrences=3))
    assert len(await _imports(db)) == 1
