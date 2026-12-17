"""Billing's jobs (billing spec, "The import as a job", decision AE, and "``Abgesagt`` in the calendar", decision AD;
ADR 0011): the calendar import runs in the jobs worker without a person asking, and a recorded late cancellation or
no-show gets ``Abgesagt`` on its appointment.

``IMPORT_CALENDAR`` imports the window of decision AE - ``IMPORT_DAYS_BEFORE`` Berlin days back to
``IMPORT_DAYS_AFTER`` ahead, today included - and, in the transaction of its result, stores its successor due
``IMPORT_INTERVAL`` later; the worker's start stores it once (``store_import``). One pending import at a time: the
payload is empty and the key fixed. ``import_calendar`` is idempotent and takes its advisory lock, so a run beside
the route, or a repeated job, changes nothing twice.

A calendar that cannot be read is no failed job: the run records the failure's code in ``billing.sync_state`` in a
session of its own, stores the successor and reports ``CalendarImportFailing`` once per outage - on the first failing
run, after a success or when no run ever succeeded; the next success ends the outage. The report is at most once: a
crash between the commit and the post loses it, and the outage then shows only on the screen. A database error
raises as in any handler; the queue retries it, and the next start stores the import again. Without
``GRAPH__MAILBOX`` and ``GRAPH__CALENDAR_NAME`` the start stores no import, and a stored one ends without a
successor. The import only reads, so ``GRAPH__MODE`` changes nothing here.

``MARK_CANCELLED_CATEGORY`` (stored by ``record_cancellation`` in ``lessons.py``) is billing's one write to the lesson
calendar. ``mark_cancelled_category`` reads first and finds its own effect (ADR 0011, point 4): the lesson in a session
closed before the first Graph call - it stops if the lesson is gone, no longer ``cancelled`` or has no occurrence -
then the event's categories through billing's lesson-calendar client; it stops if the event is gone or already
carries ``Abgesagt``, else sends the categories it read plus ``Abgesagt`` once. A repeat reads again, so it never
writes twice; the integration's errors propagate for the worker's retry, and a write with an unknown outcome is
reconciled by the retry's read. After its write it stores the occurrence as cancelled if the cancellation
was taken back meanwhile (``abgesagt_written``). In ``dry_run`` the planned write is logged, and nothing is sent or
stored. The ``If-Match`` the read's etag could carry waits for calendar-categories' SP-2.

A log line names the job's kind and counts, or the lesson's id; never a title, a name, an event id or the mailbox.
"""

import asyncio
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.principal import PrincipalType
from app.core.config import Settings
from app.core.db.models import CalendarEvent, Lesson, LessonStatus, SyncFailure, SyncSource
from app.core.logging import get_logger
from app.integrations.graph.client import Clock, GraphClient, Sleep
from app.integrations.graph.config import GraphSettings
from app.integrations.graph.credential import TOKENS, TokenCache
from app.integrations.transport import InnerTransport
from app.services.jobs import queue
from app.services.jobs.handler import JobContext

from .berlin import berlin_day
from .calendar import graph_calendar, import_calendar
from .calendar_rules import LATE_CANCELLATION_CATEGORY, carries_category
from .errors import CalendarUnavailableError
from .lessons import MARK_CANCELLED_CATEGORY, abgesagt_written
from .prepaid import Charging
from .sync_state import record_sync

IMPORT_CALENDAR = "billing.import_calendar"
IMPORT_KEY = "lesson-calendar"
"""The one key of ``IMPORT_CALENDAR``: one pending import at a time."""
IMPORT_INTERVAL = timedelta(minutes=15)
"""How long after a run its successor is due: the screens' "Abgeglichen"."""
IMPORT_DAYS_BEFORE = 28
IMPORT_DAYS_AFTER = 63
"""Decision AE: the window reaches this many Berlin days back and ahead of today - 92 days with today, the import
route's own bound - so late corrections are seen."""
CALENDAR_IMPORT_FAILING = "CalendarImportFailing"
"""The finding of an outage's first failing run (``REPORT_LABEL`` in ``app/workers/jobs.py``)."""

type Now = Callable[[], datetime]

logger = get_logger(__name__)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def lesson_calendar_configured(settings: GraphSettings) -> bool:
    """Whether billing's lesson calendar is named: the mailbox and the calendar's name are both set."""
    return settings.mailbox is not None and settings.calendar_name is not None


async def store_import(session: AsyncSession, settings: Settings, *, delay: timedelta = timedelta(0)) -> bool:
    """Store the next ``IMPORT_CALENDAR``, due after ``delay``, in the caller's transaction - only while the lesson
    calendar is configured; returns whether it stored one. A pending import is pulled forward, never stored twice."""
    if not lesson_calendar_configured(settings.graph):
        return False
    await queue.enqueue_many(session, IMPORT_CALENDAR, [queue.NewJob({}, dedupe_key=IMPORT_KEY)], delay=delay)
    return True


async def import_calendar_job(
    context: JobContext,
    payload: Mapping[str, Any],
    *,
    transport: InnerTransport | None = None,
    tokens: TokenCache = TOKENS,
    sleep: Sleep = asyncio.sleep,
    clock: Clock = time.monotonic,
    now: Now = _utc_now,
) -> str | None:
    """Work one ``billing.import_calendar`` job: import decision AE's window and store the successor, recording the
    run in ``billing.sync_state``. The payload is empty. ``transport``, ``tokens``, ``sleep``, ``clock`` and ``now``
    are for tests.

    The calendar is read before the import's first statement, so no transaction is open during the Graph call."""
    settings = context.settings
    if not lesson_calendar_configured(settings.graph):
        logger.info("billing_import_not_configured", kind=IMPORT_CALENDAR)
        return None
    read = graph_calendar(settings.graph, transport=transport, tokens=tokens, sleep=sleep, clock=clock)
    started = now()
    today = berlin_day(started)
    try:
        async with context.database.session() as session:
            counts = await import_calendar(
                session,
                read,
                first_day=today - timedelta(days=IMPORT_DAYS_BEFORE),
                last_day=today + timedelta(days=IMPORT_DAYS_AFTER),
                now=started,
                # The job acts as the application, named by its kind. The import makes no lesson billable, so it
                # never charges one and this principal is never stored today.
                charging=Charging(
                    settings.billing.default_rate_cents_per_hour, PrincipalType.APPLICATION, IMPORT_CALENDAR
                ),
            )
            await record_sync(session, SyncSource.CALENDAR_IMPORT, now=started, counts=asdict(counts))
            await store_import(session, settings, delay=IMPORT_INTERVAL)
    except CalendarUnavailableError as exc:
        # The import's transaction rolled back: the failure and the successor go in a session of their own.
        async with context.database.session() as session:
            outage_starts = await record_sync(
                session, SyncSource.CALENDAR_IMPORT, now=started, failure=SyncFailure.CALENDAR_UNAVAILABLE
            )
            await store_import(session, settings, delay=IMPORT_INTERVAL)
        logger.warning("billing_import_failed", kind=IMPORT_CALENDAR, error=type(exc).__name__)
        return CALENDAR_IMPORT_FAILING if outage_starts else None
    return None


async def mark_cancelled_category(
    context: JobContext,
    payload: Mapping[str, Any],
    *,
    transport: InnerTransport | None = None,
    tokens: TokenCache = TOKENS,
    sleep: Sleep = asyncio.sleep,
    clock: Clock = time.monotonic,
) -> None:
    """Work one ``billing.mark_cancelled_category`` job: add ``Abgesagt`` to the appointment of a lesson recorded
    ``cancelled``, keeping its other categories. ``transport``, ``tokens``, ``sleep`` and ``clock`` are for tests
    (``httpx.MockTransport``). A payload whose shape is not the one ``record_cancellation`` stores fails the attempt
    before any database or Graph call."""
    lesson_id = _lesson_id(payload)
    settings = context.settings
    event_id = await _occurrence_of_cancelled(context, lesson_id)
    if event_id is None:
        return
    async with GraphClient.connect(
        settings.graph, transport=transport, tokens=tokens, sleep=sleep, clock=clock
    ) as client:
        found = await client.lesson_event_categories(event_id)
        if found is None or carries_category(found.categories, LATE_CANCELLATION_CATEGORY):
            _left(lesson_id, "event_gone" if found is None else "already_marked")
            return
        # The PATCH replaces the whole list: the categories just read, plus `Abgesagt` once.
        planned = await client.set_lesson_event_categories(event_id, [*found.categories, LATE_CANCELLATION_CATEGORY])
    if planned is not None:
        # The planned request is never logged: its URL holds the mailbox and the event id.
        logger.info("billing_cancellation_mark_planned", kind=MARK_CANCELLED_CATEGORY, lesson_id=str(lesson_id))
        return
    async with context.database.session() as session:
        await abgesagt_written(session, lesson_id)
    logger.info("billing_cancellation_marked", kind=MARK_CANCELLED_CATEGORY, lesson_id=str(lesson_id))


def _lesson_id(payload: object) -> uuid.UUID:
    """The lesson's id of a payload as ``record_cancellation`` stores it; ``TypeError`` or ``ValueError`` otherwise. No
    message repeats the payload."""
    if not isinstance(payload, Mapping) or not isinstance(lesson_id := payload.get("lesson_id"), str):
        raise TypeError(f"a {MARK_CANCELLED_CATEGORY} payload holds its lesson_id as a string")
    try:
        return uuid.UUID(lesson_id)
    except ValueError:
        raise ValueError(f"a {MARK_CANCELLED_CATEGORY} payload holds a lesson_id that is no UUID") from None


async def _occurrence_of_cancelled(context: JobContext, lesson_id: uuid.UUID) -> str | None:
    """Graph's id of the lesson's occurrence, read in a session closed before the caller reaches Graph - ``None`` when
    there is nothing to mark: the lesson calendar is not configured, the lesson is gone, no longer ``cancelled`` or has
    no occurrence."""
    if not lesson_calendar_configured(context.settings.graph):
        _left(lesson_id, "not_configured")
        return None
    async with context.database.session(write=False) as session:
        row = (
            await session.execute(
                select(Lesson.status, CalendarEvent.external_id)
                .outerjoin(CalendarEvent, CalendarEvent.id == Lesson.calendar_event_id)
                .where(Lesson.id == lesson_id)
            )
        ).one_or_none()
    if row is None or row.status is not LessonStatus.CANCELLED or row.external_id is None:
        _left(
            lesson_id,
            "lesson_gone"
            if row is None
            else "not_cancelled"
            if row.status is not LessonStatus.CANCELLED
            else "no_occurrence",
        )
        return None
    return row.external_id


def _left(lesson_id: uuid.UUID, reason: str) -> None:
    logger.info("billing_cancellation_mark_left", kind=MARK_CANCELLED_CATEGORY, lesson_id=str(lesson_id), reason=reason)
