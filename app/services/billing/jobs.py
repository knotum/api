"""Billing's jobs (billing spec, "The import as a job", decision AE; ADR 0011): the calendar import runs in the jobs
worker without a person asking.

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

A log line names the job's kind and counts; never a title, a name or the mailbox.
"""

import asyncio
import time
from collections.abc import Callable, Mapping
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db.models import SyncFailure, SyncSource
from app.core.logging import get_logger
from app.integrations.graph.client import Clock, Sleep
from app.integrations.graph.config import GraphSettings
from app.integrations.graph.credential import TOKENS, TokenCache
from app.integrations.transport import InnerTransport
from app.services.jobs import queue
from app.services.jobs.handler import JobContext

from .calendar import graph_calendar, import_calendar
from .errors import CalendarUnavailableError
from .lessons import BILLING_TIME_ZONE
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
    today = started.astimezone(BILLING_TIME_ZONE).date()
    try:
        async with context.database.session() as session:
            counts = await import_calendar(
                session,
                read,
                first_day=today - timedelta(days=IMPORT_DAYS_BEFORE),
                last_day=today + timedelta(days=IMPORT_DAYS_AFTER),
                now=started,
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
