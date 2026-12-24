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

``REFRESH_INVOICES`` (billing spec, "Payment state", decision AH; M17, ADR 0013) does what
``POST /invoices/{invoice_id}/refresh`` does (``refresh_invoice`` in ``invoice_actions.py``), once a day and for up to
``REFRESH_BATCH`` invoices a run: those in state ``created``, and those ``issued`` whose display state is not ``paid``,
that no refresh attempted since the last ``REFRESH_AT`` - never tried first, then the oldest attempt, so an invoice that
keeps failing never starves the others. It connects to sevDesk once - the identity check - and commits each invoice on
its own: a ``404`` flags ``sevdesk_missing``; any other failure of one invoice - a read sevDesk refuses, or one that
cannot be stored - is rolled back, counted and stores nothing but ``refresh_attempted_at``, so it never ends the chain.
Only a database that cannot take that stamp raises, and the queue retries the run. It never reconciles, discards,
marks cancelled or voids: those stay a person's (PD7). Like the route's refresh it posts an issued top-up's credit,
once (M23), as the application named ``REFRESH_INVOICES``. It stops taking invoices ``REFRESH_TIME_LEFT`` before
``HANDLER_TIMEOUT`` and, in its last transaction, records the run in ``billing.sync_state`` and stores its successor:
at once while due invoices are left, else at the next ``REFRESH_AT``.
The queue keeps no schedule (ADR 0011, point 1): the daily time is the due time of the successor the handler stores.
A run fails - recorded, and reported once per outage as ``InvoiceRefreshFailing`` - only when the identity check fails
or every invoice it tried failed. Without ``SEVDESK__TOKEN``, or in ``SEVDESK__MODE=fake``, the start stores no refresh,
and a stored one ends without a successor.

A log line names the job's kind and counts, or the lesson's or the invoice's id, and an error only by its class; never
a title, a name, an event id or the mailbox.
"""

import asyncio
import time
import uuid
from collections.abc import Callable, Mapping
from contextlib import nullcontext
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from datetime import time as wall_time
from enum import Enum, auto
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.principal import PrincipalType
from app.core.config import Settings
from app.core.db import Database
from app.core.db.models import CalendarEvent, Invoice, InvoiceState, Lesson, LessonStatus, SyncFailure, SyncSource
from app.core.logging import get_logger
from app.integrations.config import IntegrationMode
from app.integrations.graph.client import Clock, GraphClient, Sleep
from app.integrations.graph.config import GraphSettings
from app.integrations.graph.credential import TOKENS, TokenCache
from app.integrations.sevdesk.config import SevdeskSettings
from app.integrations.transport import InnerTransport
from app.services.jobs import queue
from app.services.jobs.handler import HANDLER_TIMEOUT, JobContext

from .berlin import BILLING_TIME_ZONE, berlin_day
from .calendar import graph_calendar, import_calendar
from .calendar_rules import LATE_CANCELLATION_CATEGORY, carries_category
from .errors import (
    CalendarUnavailableError,
    InvoiceNotFoundError,
    InvoiceStateError,
    SevdeskRefusedError,
    SevdeskUnavailableError,
)
from .invoice_actions import refresh_invoice
from .lessons import MARK_CANCELLED_CATEGORY, abgesagt_written
from .payment_state import DisplayState, display_state_expression
from .prepaid import Charging
from .sevdesk import SevdeskApi, SevdeskConnect, sevdesk_connect, translated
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

REFRESH_INVOICES = "billing.refresh_invoices"
REFRESH_KEY = "invoice-refresh"
"""The one key of ``REFRESH_INVOICES``: one pending refresh at a time."""
REFRESH_AT = wall_time(9)
"""When the refresh is due each day, Berlin wall time: after sevDesk's morning bank sync (M17). Tuning it is a code
change."""
REFRESH_BATCH = 50
"""The most invoices one run reads; the rest wait for the successor it stores at once."""
REFRESH_TIME_LEFT = timedelta(minutes=3)
"""How long before ``HANDLER_TIMEOUT`` a run stops taking invoices: one invoice's two reads at the transport's
timeout, so the run commits what it read and stores its successor before the worker cuts it off."""
INVOICE_REFRESH_FAILING = "InvoiceRefreshFailing"
"""The finding of an outage's first failing refresh run (``REPORT_LABEL`` in ``app/workers/jobs.py``)."""
_REFRESHABLE = (InvoiceState.CREATED, InvoiceState.ISSUED)
_SEVDESK_FAILURES = (SevdeskRefusedError, SevdeskUnavailableError)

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


@dataclass(frozen=True, slots=True)
class RefreshCounts:
    """What a refresh run did, as ``billing.sync_state`` stores it with a success: counts only."""

    refreshed: int = 0
    """Invoices read and stored."""
    missing: int = 0
    """Invoices sevDesk answered ``404`` for: flagged ``sevdesk_missing``."""
    failed: int = 0
    """Invoices whose read failed or did not parse: nothing stored but the attempt."""


class _Outcome(Enum):
    REFRESHED = auto()
    MISSING = auto()
    FAILED = auto()
    LEFT = auto()
    """No longer ``created`` or ``issued`` when its turn came: a person acted on it meanwhile."""


def sevdesk_refresh_configured(settings: SevdeskSettings) -> bool:
    """Whether the scheduled refresh reads sevDesk: a token is set, and the mode is not the in-process fake."""
    return settings.token is not None and settings.mode is not IntegrationMode.FAKE


def last_refresh_at(now: datetime) -> datetime:
    """The latest ``REFRESH_AT`` at or before ``now``, in UTC: an invoice attempted since is not due."""
    day = berlin_day(now)
    today = datetime.combine(day, REFRESH_AT, tzinfo=BILLING_TIME_ZONE)
    if today > now:
        today = datetime.combine(day - timedelta(days=1), REFRESH_AT, tzinfo=BILLING_TIME_ZONE)
    return today.astimezone(UTC)


def next_refresh_at(now: datetime) -> datetime:
    """The first ``REFRESH_AT`` after ``now``, in UTC - a Berlin wall time, so 24 hours apart but around a change of
    daylight saving time."""
    following = datetime.combine(berlin_day(last_refresh_at(now)) + timedelta(days=1), REFRESH_AT, BILLING_TIME_ZONE)
    return following.astimezone(UTC)


async def store_refresh(session: AsyncSession, settings: Settings, *, delay: timedelta) -> bool:
    """Store the next ``REFRESH_INVOICES``, due after ``delay``, in the caller's transaction - only while the refresh
    reads sevDesk (``sevdesk_refresh_configured``); returns whether it stored one. A pending refresh keeps an earlier
    due time and is never stored twice."""
    if not sevdesk_refresh_configured(settings.sevdesk):
        return False
    await queue.enqueue(session, REFRESH_INVOICES, {}, dedupe_key=REFRESH_KEY, delay=delay)
    return True


def until_next_refresh(now: datetime) -> timedelta:
    """How long after ``now`` the next ``REFRESH_AT`` is: the delay of a refresh due then."""
    return next_refresh_at(now) - now


async def refresh_invoices_job(
    context: JobContext,
    payload: Mapping[str, Any],
    *,
    transport: InnerTransport | None = None,
    now: Now = _utc_now,
    clock: Clock = time.monotonic,
    batch: int = REFRESH_BATCH,
) -> str | None:
    """Work one ``billing.refresh_invoices`` job: refresh the due invoices, record the run and store its successor, as
    the module says. The payload is empty. ``transport``, ``now``, ``clock`` and ``batch`` are for tests.

    sevDesk is read with no transaction open but the one invoice's own, which locks its row as the route does."""
    settings = context.settings
    if not sevdesk_refresh_configured(settings.sevdesk):
        logger.info("billing_refresh_not_configured", kind=REFRESH_INVOICES)
        return None
    started, began = now(), clock()
    tally = dict.fromkeys(_Outcome, 0)
    failure: type[Exception] | None = None
    left_over = False
    try:
        async with (
            translated("invoice_refresh_connect"),
            sevdesk_connect(settings.sevdesk, transport=transport)() as api,
        ):
            due = await _due(context.database, started, limit=batch + 1)
            left_over = len(due) > batch
            for invoice_id in due[:batch]:
                if clock() - began >= (HANDLER_TIMEOUT - REFRESH_TIME_LEFT).total_seconds():
                    left_over = True
                    break
                outcome, error = await _refresh_one(context.database, _reusing(api), invoice_id, now=started)
                tally[outcome] += 1
                failure = error or failure
    except _SEVDESK_FAILURES as exc:
        # The identity check failed: nothing was read. An invoice's failure is caught per invoice and never lands here.
        failure = type(exc)
    else:
        tried = tally[_Outcome.REFRESHED] + tally[_Outcome.MISSING] + tally[_Outcome.FAILED]
        if not tried or tally[_Outcome.FAILED] < tried:
            failure = None
    counts = RefreshCounts(tally[_Outcome.REFRESHED], tally[_Outcome.MISSING], tally[_Outcome.FAILED])
    delay = timedelta(0) if left_over else max(timedelta(0), next_refresh_at(started) - now())
    async with context.database.session() as session:
        outage_starts = await record_sync(
            session,
            SyncSource.INVOICE_REFRESH,
            now=started,
            counts=None if failure is not None else asdict(counts),
            failure=None if failure is None else _sync_failure(failure),
        )
        await store_refresh(session, settings, delay=delay)
    logger.info(
        "billing_refresh_ran",
        kind=REFRESH_INVOICES,
        **asdict(counts),
        left_over=left_over,
        failed_run=failure is not None,
    )
    if failure is not None:
        logger.warning("billing_refresh_failed", kind=REFRESH_INVOICES, error=failure.__name__)
        return INVOICE_REFRESH_FAILING if outage_starts else None
    return None


def _sync_failure(error: type[Exception]) -> SyncFailure:
    """The code of a failing refresh run: ``sevdesk_refused`` when the configuration or the account could not be
    confirmed, else ``sevdesk_unavailable`` - a read that failed, or an answer billing cannot store; the log names the
    class."""
    if issubclass(error, SevdeskRefusedError):
        return SyncFailure.SEVDESK_REFUSED
    return SyncFailure.SEVDESK_UNAVAILABLE


def _reusing(api: SevdeskApi) -> SevdeskConnect:
    """The run's one confirmed client, handed to each invoice's refresh: one identity check per run."""
    return lambda: nullcontext(api)


async def _due(database: Database, now: datetime, *, limit: int) -> list[uuid.UUID]:
    """The ids of up to ``limit`` invoices due at ``now``: ``created``, or ``issued`` and not ``paid``, with a sevDesk
    id, and no attempt since the last ``REFRESH_AT`` - never tried first, then the oldest attempt, then by id."""
    since = last_refresh_at(now)
    async with database.session(write=False) as session:
        return list(
            await session.scalars(
                select(Invoice.id)
                .where(
                    Invoice.state.in_(_REFRESHABLE),
                    Invoice.sevdesk_invoice_id.is_not(None),
                    display_state_expression(berlin_day(now)) != DisplayState.PAID.value,
                    Invoice.refresh_attempted_at.is_(None) | (Invoice.refresh_attempted_at < since),
                )
                .order_by(Invoice.refresh_attempted_at.asc().nulls_first(), Invoice.id)
                .limit(limit)
            )
        )


async def _refresh_one(
    database: Database, connect: SevdeskConnect, invoice_id: uuid.UUID, *, now: datetime
) -> tuple[_Outcome, type[Exception] | None]:
    """Refresh one invoice in a transaction of its own. Any failure of the invoice - a read sevDesk refuses, or one
    that cannot be stored - rolls back to the savepoint, stores nothing but ``refresh_attempted_at`` and answers its
    error's class, so the next run tries the others first. A ``CancelledError`` - the worker's cut-off - is no
    ``Exception`` and propagates; so does a stamp that fails, a database that is down: the queue retries the run."""
    async with database.session() as session:
        try:
            async with session.begin_nested():
                # The job acts as the application, named by its kind: the principal of a top-up's credit (M23).
                refreshed = await refresh_invoice(
                    session,
                    connect,
                    invoice_id,
                    now=now,
                    principal_type=PrincipalType.APPLICATION,
                    principal_id=REFRESH_INVOICES,
                )
        except InvoiceStateError, InvoiceNotFoundError:
            return _Outcome.LEFT, None
        except Exception as exc:
            await session.execute(update(Invoice).where(Invoice.id == invoice_id).values(refresh_attempted_at=now))
            logger.warning("billing_refresh_invoice_failed", invoice_id=str(invoice_id), error=type(exc).__name__)
            return _Outcome.FAILED, type(exc)
    return (_Outcome.MISSING if refreshed.missing else _Outcome.REFRESHED), None
