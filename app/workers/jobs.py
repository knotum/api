"""The knotum API's jobs worker (calendar-categories spec, P0-2; decisions F and G; ADR 0011).

Started as the compose service ``jobs`` (same image as the app, its own entrypoint, the DB connection) via
``python -m app.workers.jobs``. It works one job at a time: ``run_once`` claims a due job, runs the handler of its kind
from ``HANDLERS`` and records the outcome. After a job it looks again at once, so a burst drains without waiting;
idle, it looks every ``POLL_INTERVAL``. A task of its own beats for ``/health`` every ``BEAT_INTERVAL``, independent of
a handler that awaits - it relies on handlers never blocking the event loop.

Every queue call commits in a short transaction of its own, under ``QUEUE_CALL_TIMEOUT``, apart from anything a
handler writes: the claim commits before the handler starts, ``succeed``, ``fail`` and ``defer`` afterwards. A handler
that stores a job of its own kind and key thus stores a twin of the job it works, never a row of the failing job's
transaction.

A line names a job by its id and kind. A handler's error is logged and stored by its class and status only - its
message, its traceback and the payload may carry what the logs exclude.

**Reports.** A handler that succeeds with a finding returns its label (decision P: ``ExceptionCategoryChanged``,
``ExceptionCategoryUnchecked``; the sync's ``UnusableEventIds``; billing's ``CalendarImportFailing`` and
``InvoiceRefreshFailing``). The worker
records the success first and then posts the label once, through the same guarded path as a failed job's report
(``report_finding``, ``report_failed``): the worker stays the one place that posts an alert, and an alert carries a
job's kind, id and a label, nothing of the job's data (ADR 0011, point 7). A label must be a word of
``REPORT_LABEL``; any other text is refused (``job_label_refused``), never posted or logged.
The report is at most once: a stop, a crash, a ``HandlerTimeout`` or a ``succeed`` that fails before it leaves the
finding unreported.

**Start.** Once its beat task runs and before its first claim, the worker stores ``calendar.ensure_mailbox`` for every
mailbox, ``billing.import_calendar`` while the lesson calendar is configured, and ``billing.refresh_invoices`` due at
the next ``REFRESH_AT`` while sevDesk is (``store_start_jobs``): a subscription that ran out while it was down is
created again, and the import's and the refresh's chains start again - a pending refresh keeps an earlier time, so a
restart reads nothing early. A slow database at the
start thus never makes the first beat late; a failing call is logged by its class and the loop starts all the same.

While a handler runs, its log lines carry the job's id (``job_id``, bound with structlog's context variables in the
handler's own task) - nothing of the payload.

**Watchdog.** The loop stamps its progress at the start of every cycle, after the claim, once the outcome of a job
that is reported is recorded - before its report, which ``ALERT_DEADLINE`` bounds - and after every job. When no
stamp came for longer than a handler may run plus ``STALL_MARGIN`` - a handler that ignores cancellation, a call that
hangs past every timeout - the beat task logs ``jobs_loop_stalled`` and ends the process at once with ``os._exit(1)``;
compose starts it again, and the job is claimed again after its lease. A stalled loop is no reason to degrade the
beat: ``/health`` would take the API down with it (decision F). And no graceful exit: a handler that ignores
cancellation would hang the shutdown as well.

On SIGTERM or SIGINT the worker takes no new job and cancels the running handler; the job is deferred to be due at
once, its attempt taken back - the stop is no failure of the job, and a handler is safe to repeat. A worker killed
before it could defer leaves the job to its lease.
"""

import asyncio
import os
import re
import signal
import time
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession
from structlog import contextvars

from app.core.config import get_settings
from app.core.db import Database
from app.core.db.models import JobStatus, WorkerCycleStatus
from app.core.logging import configure_logging, get_logger
from app.integrations.alerts.client import post_alert
from app.services.billing.jobs import (
    IMPORT_CALENDAR,
    MARK_CANCELLED_CATEGORY,
    REFRESH_INVOICES,
    import_calendar_job,
    mark_cancelled_category,
    refresh_invoices_job,
    store_import,
    store_refresh,
    until_next_refresh,
)
from app.services.calendar.jobs import ENSURE_MAILBOX, RENEW_SUBSCRIPTION, SYNC, TAG_EVENT
from app.services.calendar.subscriptions import ensure_every_mailbox, ensure_mailbox, renew_subscription
from app.services.calendar.sync import sync
from app.services.calendar.tagging import tag_event
from app.services.jobs import queue
from app.services.jobs.handler import HANDLER_TIMEOUT, Handler, JobContext
from app.services.system import WorkerName, record_worker_heartbeat

POLL_INTERVAL = timedelta(seconds=5)
BEAT_INTERVAL = timedelta(seconds=15)
# A few beats, so one slow or missed beat does not flip the worker to unhealthy.
HEARTBEAT_FRESH_FOR = BEAT_INTERVAL * 3
# A queue call is a few short statements; one that takes longer hangs, and counts as a failing one.
QUEUE_CALL_TIMEOUT = timedelta(seconds=30)
# How much longer than a handler may run the loop may go without progress before the watchdog ends the process.
STALL_MARGIN = timedelta(minutes=1)
# The longest a job's alert may take in total - httpx bounds each phase only. Below the stall margin, so a
# report never trips the watchdog.
ALERT_DEADLINE = timedelta(seconds=20)

# Kind -> the handler that works it. A kind registers its handler here; a job of a kind without one waits (decision G).
HANDLERS: dict[str, Handler] = {
    TAG_EVENT: tag_event,
    SYNC: sync,
    ENSURE_MAILBOX: ensure_mailbox,
    RENEW_SUBSCRIPTION: renew_subscription,
    IMPORT_CALENDAR: import_calendar_job,
    MARK_CANCELLED_CATEGORY: mark_cancelled_category,
    REFRESH_INVOICES: refresh_invoices_job,
}

logger = get_logger(__name__)

_WHOLE_SECONDS = re.compile(r"[0-9]+", re.ASCII)
REPORT_LABEL = re.compile(r"[A-Z][A-Za-z]{0,63}", re.ASCII)
"""What a handler's label must fully match to be reported: one word - never an id, an address or a sentence."""


class HandlerTimeout(Exception):
    """The worker cut a handler off at ``HANDLER_TIMEOUT`` - told apart from a ``TimeoutError`` the handler raises."""


@dataclass(frozen=True, slots=True)
class Cadence:
    """The worker's timings; tests pass shorter ones."""

    poll: timedelta = POLL_INTERVAL
    beat: timedelta = BEAT_INTERVAL
    fresh_for: timedelta = HEARTBEAT_FRESH_FOR
    handler_timeout: timedelta = HANDLER_TIMEOUT
    queue_call_timeout: timedelta = QUEUE_CALL_TIMEOUT
    stall_margin: timedelta = STALL_MARGIN
    alert_deadline: timedelta = ALERT_DEADLINE


CADENCE = Cadence()


class _Stopped:
    """The outcome of a handler the stop cancelled."""


_STOPPED = _Stopped()


@dataclass(slots=True)
class WorkerState:
    """What the job loop shares with the beat task: whether the queue is in trouble, when the loop last made progress
    (``time.monotonic()``), and the stop signal."""

    stop: asyncio.Event = field(default_factory=asyncio.Event)
    degraded: bool = False
    progressed_at: float = field(default_factory=time.monotonic)

    def progress(self) -> None:
        self.progressed_at = time.monotonic()


async def run_once(context: JobContext, state: WorkerState, cadence: Cadence = CADENCE) -> bool:
    """Claim one due job, run its handler and record the outcome; ``True`` if a job was claimed, so the caller looks
    again at once.

    Only a failing queue call - the database is in trouble - marks the beat ``DEGRADED``, and the next clean cycle
    clears it. A failing handler never does: it is the job's failure, recorded on the job.
    """
    state.progress()
    try:
        async with _queue_session(context, cadence) as session:
            job = await queue.claim(session)
    except Exception:
        logger.exception("job_claim_failed")
        state.degraded = True
        return False
    state.progress()
    if job is None:
        state.degraded = False
        return False
    try:
        await _work(context, state, job, cadence)
    except Exception:
        logger.exception("job_outcome_failed", job_id=str(job.id), kind=job.kind)
        state.degraded = True
    else:
        state.degraded = False
    state.progress()
    return True


@asynccontextmanager
async def _queue_session(context: JobContext, cadence: Cadence) -> AsyncGenerator[AsyncSession]:
    """One queue call's transaction, bounded by ``queue_call_timeout``: a call that hangs fails as ``TimeoutError``."""
    async with asyncio.timeout(cadence.queue_call_timeout.total_seconds()):
        async with context.database.session() as session:
            yield session


async def _work(context: JobContext, state: WorkerState, job: queue.ClaimedJob, cadence: Cadence) -> None:
    if not job.runnable:
        state.progress()  # the claim recorded the outcome
        await report_failed(context, job, queue.LEASE_EXPIRED, deadline=cadence.alert_deadline)
        return
    handler = HANDLERS.get(job.kind)
    if handler is None:
        # Decision G: not an attempt - a newer deploy may know the kind.
        logger.warning("job_kind_unknown", job_id=str(job.id), kind=job.kind)
        async with _queue_session(context, cadence) as session:
            await queue.defer(session, job, delay=queue.RETRY_CAP)
        return
    started = time.perf_counter()
    outcome = await _run_handler(handler, context, job, cadence.handler_timeout, state.stop)
    fields = {
        "job_id": str(job.id),
        "kind": job.kind,
        "attempts": job.attempts,
        "duration_ms": round((time.perf_counter() - started) * 1000, 2),
    }
    if isinstance(outcome, _Stopped):
        async with _queue_session(context, cadence) as session:
            held = await queue.defer(session, job, delay=timedelta(0))
        logger.info("job_interrupted", **fields)
    elif outcome is None or isinstance(outcome, str):
        async with _queue_session(context, cadence) as session:
            held = await queue.succeed(session, job)
        logger.info("job_succeeded", **fields)
        if outcome is not None and REPORT_LABEL.fullmatch(outcome) is None:
            logger.warning("job_label_refused", job_id=str(job.id), kind=job.kind)
        elif outcome is not None:
            # Reported even when another claim holds the job: its run finds the effect and reports nothing.
            state.progress()  # the outcome is recorded; the report is no part of it
            await report_finding(context, job, outcome, deadline=cadence.alert_deadline)
    else:
        error = error_label(outcome)
        async with _queue_session(context, cadence) as session:
            status = await queue.fail(session, job, error=error, retry_after=retry_after(outcome))
        held = status is not None
        logger.warning(
            "job_attempt_failed", **fields, error=error, next_status=None if status is None else status.value
        )
        if status is JobStatus.FAILED:
            state.progress()  # the outcome is recorded; the report is no part of it
            await report_failed(context, job, error, deadline=cadence.alert_deadline)
    if not held:
        # Another claim took the job after its lease: the outcome is that claim's to record.
        logger.warning("job_claim_stale", job_id=str(job.id), kind=job.kind, attempts=job.attempts)


async def _run_handler(
    handler: Handler, context: JobContext, job: queue.ClaimedJob, timeout: timedelta, stop: asyncio.Event
) -> BaseException | _Stopped | str | None:
    """Run the handler under ``timeout`` until it ends or the worker stops: the label it returned - ``None`` without
    one, as for any return value that is no ``str`` - the exception it raised (``HandlerTimeout`` past the timeout,
    even if it swallowed the cut-off), or ``_STOPPED`` when the worker cancelled it for the stop. A
    ``CancelledError`` the handler raises itself is an exception like any other.

    The exception is returned, not handled here: what the caller raises next carries no context of it.
    """

    async def call() -> str | None:
        deadline = asyncio.timeout(timeout.total_seconds())
        label = None
        try:
            async with deadline:
                # In the handler's own task: the binding ends with it and never reaches the worker's lines.
                with contextvars.bound_contextvars(job_id=str(job.id)):
                    label = await handler(context, job.payload)
        except TimeoutError:
            if not deadline.expired():
                raise
        if deadline.expired():
            raise HandlerTimeout
        return label if isinstance(label, str) else None

    task = asyncio.create_task(call())
    stopping = asyncio.create_task(stop.wait())
    try:
        await asyncio.wait((task, stopping), return_when=asyncio.FIRST_COMPLETED)
    finally:
        stopping.cancel()
        stopped = not task.done()
        if stopped:
            task.cancel()
            await asyncio.wait((task,))
    if stopped:
        if not task.cancelled():
            task.exception()  # retrieved, not recorded: the stop decides the outcome
        return _STOPPED
    if task.cancelled():
        return asyncio.CancelledError()
    if (error := task.exception()) is not None:
        return error
    return task.result()


def error_label(error: BaseException) -> str:
    """The ``last_error`` of a failed attempt: the exception's class, and the HTTP status it carries - never its
    message, which may repeat payload content."""
    status = getattr(error, "status", None)
    if isinstance(status, int) and not isinstance(status, bool):
        return f"{type(error).__name__} {status}"
    return type(error).__name__


def retry_after(error: BaseException) -> timedelta | None:
    """A ``retry_after`` the exception carries in whole seconds - the integration errors keep the ``Retry-After``
    header as sent - capped at ``RETRY_CAP``; ``None`` for anything else, such as an HTTP date."""
    value = getattr(error, "retry_after", None)
    if isinstance(value, str) and _WHOLE_SECONDS.fullmatch(value.strip()):
        cap = int(queue.RETRY_CAP.total_seconds())
        return timedelta(seconds=min(int(value.strip()), cap))
    return None


def alert_text(job: queue.ClaimedJob, error: str) -> str:
    """The alert of a failed job: its kind, id, attempts and error label - nothing else (decision I)."""
    return f"knotum API job failed: {job.kind} {job.id} after {job.attempts} attempt(s) ({error})"


def report_text(job: queue.ClaimedJob, label: str) -> str:
    """The alert of a job that succeeded with a finding: its kind, id and the handler's label - nothing else."""
    return f"knotum API job reported: {job.kind} {job.id} ({label})"


async def report_failed(
    context: JobContext, job: queue.ClaimedJob, error: str, *, deadline: timedelta = ALERT_DEADLINE
) -> None:
    """A job became ``failed``: it will not run again (decision I). Logged, and posted once with ``post_alert`` -
    which sends nothing without ``ALERTS__DISCORD_WEBHOOK_URL`` - within ``deadline``. Never raises: a failing report
    is logged by its class, is never repeated, changes nothing about the job and never degrades the beat."""
    await _report(
        context,
        job,
        alert_text(job, error),
        deadline,
        lambda: logger.error("job_failed", job_id=str(job.id), kind=job.kind, attempts=job.attempts, error=error),
    )


async def report_finding(
    context: JobContext, job: queue.ClaimedJob, label: str, *, deadline: timedelta = ALERT_DEADLINE
) -> None:
    """A job succeeded, and its handler returned the label of a finding (decision P). Logged, and posted once as
    ``report_failed`` posts - never raising, never repeated, within ``deadline`` - after the success is recorded."""
    await _report(
        context,
        job,
        report_text(job, label),
        deadline,
        lambda: logger.warning("job_reported", job_id=str(job.id), kind=job.kind, label=label),
    )


async def _report(
    context: JobContext, job: queue.ClaimedJob, text: str, deadline: timedelta, log: Callable[[], object]
) -> None:
    try:
        log()
        async with asyncio.timeout(deadline.total_seconds()):
            await post_alert(context.settings.alerts, text)
    except Exception as exc:
        # Never `logger.exception` here: with console logging and locals shown, the traceback would print the webhook
        # URL that `write` holds in its `path` local.
        logger.error("job_report_failed", job_id=str(job.id), kind=job.kind, error=type(exc).__name__)


async def beat(context: JobContext, state: WorkerState, fresh_for: timedelta) -> None:
    """Beat once for ``/health``, in its own transaction; a failing beat is logged, never raised."""
    try:
        async with context.database.session() as session:
            await record_worker_heartbeat(
                session,
                worker_name=WorkerName.JOBS,
                status=WorkerCycleStatus.DEGRADED if state.degraded else WorkerCycleStatus.OK,
                fresh_for=fresh_for,
            )
    except Exception:
        logger.exception("jobs_heartbeat_failed")


async def beat_forever(
    context: JobContext,
    state: WorkerState,
    cadence: Cadence = CADENCE,
    exit_process: Callable[[int], object] = os._exit,
) -> None:
    """Decision F: beat every ``cadence.beat`` until the stop, independent of a handler that awaits; and watch the
    loop - one without progress for longer than a handler may run plus ``cadence.stall_margin`` ends the process."""
    limit = (cadence.handler_timeout + cadence.stall_margin).total_seconds()
    while not state.stop.is_set():
        stalled = time.monotonic() - state.progressed_at
        if stalled > limit:
            logger.error("jobs_loop_stalled", stalled_s=round(stalled, 1))
            exit_process(1)
            state.stop.set()  # only reached when ``exit_process`` returns, as a test's does
            return
        await beat(context, state, cadence.fresh_for)
        await _wait(state.stop, cadence.beat)


async def run_forever(
    context: JobContext,
    state: WorkerState,
    cadence: Cadence = CADENCE,
    exit_process: Callable[[int], object] = os._exit,
) -> None:
    """Work jobs until ``state.stop`` is set: a claimed job is followed by the next look at once, an idle look by
    ``cadence.poll``. The beat runs as a task of its own and ends with the loop; a beat task that ends on its own
    stops the loop, so the process never runs on without its beat."""
    state.progress()
    beating = asyncio.create_task(beat_forever(context, state, cadence, exit_process))
    beating.add_done_callback(lambda task: _beat_ended(task, state))
    logger.info("jobs_started", poll_s=cadence.poll.total_seconds(), beat_s=cadence.beat.total_seconds())
    try:
        await store_start_jobs(context, cadence)
        while not state.stop.is_set():
            try:
                worked = await run_once(context, state, cadence)
            except Exception:
                # A backstop: run_once handles its failures itself, so one bad cycle never ends the loop.
                logger.exception("jobs_cycle_failed")
                state.degraded, worked = True, False
            if not worked:
                await _wait(state.stop, cadence.poll)
    finally:
        state.stop.set()
        await asyncio.wait((beating,))
        if not beating.cancelled():
            beating.exception()  # retrieved: ``_beat_ended`` logged it
        logger.info("jobs_stopped")


def _beat_ended(task: asyncio.Task[None], state: WorkerState) -> None:
    """A beat task that raised, was cancelled or returned before the stop: log it and stop the loop."""
    if task.cancelled():
        error: str | None = "CancelledError"
    elif (exc := task.exception()) is not None:
        error = type(exc).__name__
    elif state.stop.is_set():
        return
    else:
        error = None
    logger.error("jobs_beat_stopped", error=error)
    state.stop.set()


async def _wait(stop: asyncio.Event, interval: timedelta) -> None:
    """Wait ``interval``, or less once the stop is set."""
    try:
        await asyncio.wait_for(stop.wait(), timeout=interval.total_seconds())
    except TimeoutError:
        pass


async def store_start_jobs(
    context: JobContext, cadence: Cadence = CADENCE, now: Callable[[], datetime] = lambda: datetime.now(UTC)
) -> None:
    """Store ``calendar.ensure_mailbox`` for every mailbox, active or not, ``billing.import_calendar`` while the
    lesson calendar is configured and ``billing.refresh_invoices`` due at the next ``REFRESH_AT`` after ``now`` while
    sevDesk is, once at the worker's start - after its beat task started, before its first claim - in one transaction
    under ``queue_call_timeout``: a subscription that ran out while the worker was down is created again, and an import
    or refresh chain a database error ended starts again. Never raises: a failure is logged by its class, and the loop
    starts all the same - the mailbox routes and the lifecycle notifications store their job too, and the next start
    tries again. It degrades no beat."""
    try:
        async with _queue_session(context, cadence) as session:
            mailboxes = await ensure_every_mailbox(session)
            imports = await store_import(session, context.settings)
            refreshes = await store_refresh(session, context.settings, delay=until_next_refresh(now()))
    except Exception as exc:
        logger.error("jobs_start_jobs_failed", error=type(exc).__name__)
        return
    logger.info("jobs_start_jobs_stored", kind=ENSURE_MAILBOX, mailboxes=mailboxes)
    if imports:
        logger.info("jobs_start_jobs_stored", kind=IMPORT_CALENDAR)
    if refreshes:
        logger.info("jobs_start_jobs_stored", kind=REFRESH_INVOICES)


async def _serve() -> None:
    settings = get_settings()
    database = Database.from_url(str(settings.db.url))
    state = WorkerState()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, state.stop.set)
        except NotImplementedError:  # pragma: no cover - signal handlers unavailable (e.g. Windows)
            pass
    context = JobContext(database=database, settings=settings)
    try:
        await run_forever(context, state)
    finally:
        await database.dispose()


def main() -> None:
    configure_logging(get_settings().logging)
    asyncio.run(_serve())


if __name__ == "__main__":
    main()
