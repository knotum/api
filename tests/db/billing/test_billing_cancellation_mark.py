"""`Abgesagt` in the calendar (billing spec, SF2-7; decision AD; BIL-26, CAL-7, CAL-8, CAL-18): the job a recorded
`cancelled` lesson stores, and its handler on its own sessions against Postgres, with Graph behind ``FakeGraph``'s
``httpx.MockTransport`` - ``live`` there reaches no network (ADR 0011, point 8).

The handler tests commit, so their fixture clears the jobs, the lesson, its occurrence and the student afterwards.
Every name and id is synthetic.
"""

import datetime as dt
import json
import uuid
from collections.abc import AsyncIterator
from functools import partial

import httpx
import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import Database
from app.core.db.models import CalendarEvent, CancellationKind, Job, Lesson, LessonStatus, Party
from app.core.logging import LogFormat, LoggingSettings, LogLevel, configure_logging
from app.integrations.config import IntegrationMode
from app.integrations.errors import OutcomeUnknownError
from app.integrations.graph.credential import TokenCache
from app.services.billing import lessons
from app.services.billing.calendar import ImportCounts, import_calendar
from app.services.billing.jobs import MARK_CANCELLED_CATEGORY, mark_cancelled_category
from app.services.jobs.handler import JobContext
from app.workers import jobs as worker
from tests.db.billing.calendar_support import MAX, NOW, answer_view, graph_settings, new_student, reader
from tests.db.billing.calendar_support import graph_event as view_event
from tests.db.billing.charge_support import CHARGING
from tests.integrations.graph.fake_graph import CALENDAR_ID, MAILBOX, SUBJECT, Credential, FakeGraph, graph_event

pytestmark = pytest.mark.db

EVENT_ID = "AAMkSyntheticLessonOccurrence9c2e=="
EVENT_PATH = f"/v1.0/users/{MAILBOX}/calendars/{CALENDAR_ID}/events/{EVENT_ID}"
START = dt.datetime(2026, 12, 2, 15, tzinfo=dt.UTC)
MARKED = httpx.Response(200, json=graph_event(id=EVENT_ID, categories=["Teams", "Abgesagt"]))


def _event(*categories: str) -> httpx.Response:
    return httpx.Response(200, json=graph_event(id=EVENT_ID, categories=list(categories)))


async def _lesson(session: AsyncSession, student: uuid.UUID, *, with_occurrence: bool = True) -> uuid.UUID:
    """A planned lesson, linked to an occurrence of the lesson calendar unless added by hand."""
    event_id = None
    if with_occurrence:
        event = CalendarEvent(
            external_id=EVENT_ID,
            starts_at=START,
            ends_at=START + dt.timedelta(hours=1),
            cancelled=False,
            last_seen_at=NOW,
        )
        session.add(event)
        await session.flush()
        event_id = event.id
    lesson = await lessons.create_lesson(
        session,
        student_id=student,
        subject="Mathe",
        starts_at=START,
        minutes=60,
        calendar_event_id=event_id,
        charging=CHARGING,
    )
    return lesson.id


async def _cancel(session: AsyncSession, lesson_id: uuid.UUID, status: LessonStatus = LessonStatus.CANCELLED) -> None:
    await lessons.record_cancellation(
        session, lesson_id, kind=CancellationKind.FAMILY, status=status, billable=False, charging=CHARGING
    )


async def _marks(session: AsyncSession) -> list[Job]:
    return list(await session.scalars(select(Job).where(Job.kind == MARK_CANCELLED_CATEGORY)))


@pytest.mark.parametrize(
    ("status", "with_occurrence", "stored"),
    [(LessonStatus.CANCELLED, True, 1), (LessonStatus.NOT_HELD, True, 0), (LessonStatus.CANCELLED, False, 0)],
    ids=["cancelled", "not-held", "added-by-hand"],
)
async def test_only_a_recorded_cancelled_lesson_with_an_occurrence_stores_one_job(
    session: AsyncSession, status: LessonStatus, with_occurrence: bool, stored: int
):
    lesson_id = await _lesson(session, await new_student(session, MAX), with_occurrence=with_occurrence)

    await _cancel(session, lesson_id, status)
    await _cancel(session, lesson_id, status)

    jobs = await _marks(session)
    assert [(job.payload, job.dedupe_key) for job in jobs] == [({"lesson_id": str(lesson_id)}, str(lesson_id))] * stored


# --- the handler ---


@pytest.fixture(scope="module")
def credential() -> Credential:
    return Credential.generate()


@pytest.fixture
def fake() -> FakeGraph:
    return FakeGraph()


@pytest.fixture
async def cancelled(db: Database) -> AsyncIterator[uuid.UUID]:
    """A committed `cancelled` lesson with its occurrence, its job stored; everything goes afterwards."""
    async with db.session() as setup:
        student = await new_student(setup, MAX)
        lesson_id = await _lesson(setup, student)
        await _cancel(setup, lesson_id)
    try:
        yield lesson_id
    finally:
        async with db.session() as cleanup:
            await cleanup.execute(delete(Job).where(Job.kind == MARK_CANCELLED_CATEGORY))
            await cleanup.execute(delete(Lesson).where(Lesson.id == lesson_id))
            await cleanup.execute(delete(CalendarEvent).where(CalendarEvent.external_id == EVENT_ID))
            await cleanup.execute(delete(Party).where(Party.id == student))


def _context(db: Database, credential: Credential, mode: IntegrationMode = IntegrationMode.LIVE) -> JobContext:
    graph = graph_settings(credential).model_copy(update={"mode": mode})
    return JobContext(database=db, settings=Settings(_env_file=None).model_copy(update={"graph": graph}))


async def _run(
    context: JobContext, fake: FakeGraph, lesson_id: uuid.UUID, transport: httpx.MockTransport | None = None
) -> None:
    assert worker.HANDLERS[MARK_CANCELLED_CATEGORY] is mark_cancelled_category
    handler = partial(
        mark_cancelled_category, transport=transport or fake.transport, tokens=TokenCache(), sleep=fake.sleep
    )
    assert await handler(context, {"lesson_id": str(lesson_id)}) is None


def _sent(fake: FakeGraph) -> list[tuple[str, object]]:
    """The requests to the occurrence's path: a read by its `$select`, a write by its body."""
    return [
        (request.method, request.url.params.get("$select") or json.loads(request.content))
        for request in fake.requests
        if request.url.path == EVENT_PATH
    ]


async def test_the_job_adds_abgesagt_once_and_keeps_the_other_categories(
    db: Database, credential: Credential, fake: FakeGraph, cancelled: uuid.UUID
):
    fake.on("GET", EVENT_PATH, _event("Teams"), MARKED)
    fake.on("PATCH", EVENT_PATH, MARKED)

    await _run(_context(db, credential), fake, cancelled)
    await _run(_context(db, credential), fake, cancelled)

    assert _sent(fake) == [
        ("GET", "categories"),
        ("PATCH", {"categories": ["Teams", "Abgesagt"]}),
        ("GET", "categories"),
    ]
    assert "If-Match" not in next(request for request in fake.requests if request.method == "PATCH").headers


@pytest.mark.parametrize("case", ["already-marked", "event-gone", "no-longer-cancelled"])
async def test_the_job_sends_nothing_when_the_category_is_there_the_event_is_gone_or_the_lesson_not_cancelled(
    db: Database, credential: Credential, fake: FakeGraph, cancelled: uuid.UUID, case: str
):
    """`Abgesagt` is found as the import reads it: casefolded and stripped."""
    answers = {"already-marked": _event(" abgesagt"), "event-gone": httpx.Response(404, json={})}
    fake.on("GET", EVENT_PATH, answers.get(case, _event()))
    if case == "no-longer-cancelled":
        async with db.session() as session:
            await lessons.update_lesson(session, cancelled, status=LessonStatus.HELD, decided=True, charging=CHARGING)

    await _run(_context(db, credential), fake, cancelled)

    assert _sent(fake) == ([] if case == "no-longer-cancelled" else [("GET", "categories")])


async def test_a_write_with_an_unknown_outcome_raises_once_and_the_retry_reads_first_and_writes_nothing(
    db: Database, credential: Credential, fake: FakeGraph, cancelled: uuid.UUID
):
    fake.on("GET", EVENT_PATH, _event(), MARKED)
    fake.on("PATCH", EVENT_PATH, httpx.Response(503, json={"error": {"code": "ServiceUnavailable"}}))

    with pytest.raises(OutcomeUnknownError):
        await _run(_context(db, credential), fake, cancelled)
    await _run(_context(db, credential), fake, cancelled)

    assert _sent(fake) == [("GET", "categories"), ("PATCH", {"categories": ["Abgesagt"]}), ("GET", "categories")]


@pytest.mark.parametrize("taken_back", ["after the job", "with an import, during the job's write"])
async def test_a_cancellation_taken_back_before_the_next_import_is_flagged_and_not_cancelled_again(
    db: Database, credential: Credential, fake: FakeGraph, cancelled: uuid.UUID, taken_back: str
):
    """The import first reads `Abgesagt` once the lesson is `planned` again - also when an import already found the
    calendar without it, because the write was still under way."""
    context = _context(db, credential)
    read = reader(fake, context.settings.graph)
    fake.on("GET", EVENT_PATH, _event())
    fake.on("PATCH", EVENT_PATH, MARKED)

    async def take_back() -> None:
        async with db.session() as session:
            await lessons.update_lesson(
                session, cancelled, status=LessonStatus.PLANNED, decided=True, charging=CHARGING
            )

    async def import_with(*categories: str) -> ImportCounts:
        answer_view(fake, [view_event(EVENT_ID, "Mathe mit Max Mustermann", START, categories=categories)])
        async with db.session() as session:
            return await import_calendar(
                session, read, first_day=START.date(), last_day=START.date(), now=NOW, charging=CHARGING
            )

    async def answer(request: httpx.Request) -> httpx.Response:
        if request.method == "PATCH" and taken_back != "after the job":
            await take_back()
            await import_with()
        return await fake.transport.handle_async_request(request)

    await _run(context, fake, cancelled, transport=httpx.MockTransport(answer))
    if taken_back == "after the job":
        await take_back()
    counts = await import_with("Abgesagt")

    assert (counts.changed, counts.lessons_updated) == (1, 0)
    async with db.session(write=False) as session:
        assert (await session.get_one(Lesson, cancelled)).status is LessonStatus.PLANNED


async def test_in_dry_run_nothing_is_sent_or_stored_and_the_planned_write_is_logged_without_an_id_or_title(
    db: Database, credential: Credential, fake: FakeGraph, cancelled: uuid.UUID, restore_logging, capsys, caplog
):
    configure_logging(LoggingSettings(level=LogLevel.DEBUG, format=LogFormat.JSON))
    capsys.readouterr()
    fake.on("GET", EVENT_PATH, _event("Teams"))
    async with db.session(write=False) as session:
        jobs_before = [(job.id, job.status) for job in await session.scalars(select(Job))]

    await _run(_context(db, credential, IntegrationMode.DRY_RUN), fake, cancelled)

    assert _sent(fake) == [("GET", "categories")]
    async with db.session(write=False) as session:
        assert [(job.id, job.status) for job in await session.scalars(select(Job))] == jobs_before
    output = capsys.readouterr().out
    (planned,) = [line for line in map(json.loads, output.splitlines()) if line["event"].startswith("billing_")]
    assert (planned["event"], planned["kind"], planned["lesson_id"]) == (
        "billing_cancellation_mark_planned",
        MARK_CANCELLED_CATEGORY,
        str(cancelled),
    )
    for text in (output, caplog.text):
        for private in (EVENT_ID, CALENDAR_ID, MAILBOX, SUBJECT, "PlannedRequest"):
            assert private not in text


@pytest.fixture
def restore_logging():
    yield
    configure_logging(LoggingSettings())
