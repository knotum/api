"""The jobs worker's cycle without a database (calendar-categories spec, P0-2; decision F): what degrades the beat,
what a failed attempt is recorded as, what a stop does, and the watchdog. The queue and the heartbeat are stubbed;
``tests/db/jobs/`` runs them for real.
"""

import asyncio
import json
import uuid
from contextlib import asynccontextmanager
from datetime import timedelta
from functools import partial
from types import SimpleNamespace
from typing import cast
from unittest.mock import ANY, AsyncMock

import httpx
import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.core.db import Database
from app.core.db.models import JobStatus
from app.integrations.alerts import client as alerts_client
from app.integrations.alerts.client import post_alert
from app.integrations.alerts.config import AlertSettings
from app.services.jobs import queue
from app.services.jobs.handler import JobContext
from app.workers import jobs as worker

KIND = "test.kind"
# Timings for the tests that run the loop: a handler may run 100 ms, the loop may go 150 ms without progress, and an
# alert may take 40 ms.
FAST = worker.Cadence(
    poll=timedelta(milliseconds=10),
    beat=timedelta(milliseconds=10),
    handler_timeout=timedelta(milliseconds=100),
    queue_call_timeout=timedelta(milliseconds=50),
    stall_margin=timedelta(milliseconds=50),
    alert_deadline=timedelta(milliseconds=40),
)
ROOMY = worker.Cadence(
    poll=timedelta(milliseconds=10),
    beat=timedelta(milliseconds=10),
    handler_timeout=timedelta(milliseconds=500),
    queue_call_timeout=timedelta(milliseconds=50),
    stall_margin=timedelta(milliseconds=150),
    alert_deadline=timedelta(milliseconds=400),
)
"""For the tests that run a handler or an alert for most of its time on the real event loop: every bound they compare
lies at least 100 ms from the next, so a slow runner does not tip them - ``FAST`` leaves 10 to 60 ms."""


class _StubDatabase:
    def __init__(self) -> None:
        self.sessions = 0

    @asynccontextmanager
    async def session(self, *, write: bool = True):
        self.sessions += 1
        yield object()


class _Throttled(Exception):
    def __init__(self, status: object, retry_after: object = None) -> None:
        super().__init__("synthetic")
        self.status = status
        self.retry_after = retry_after


def _job(*, status: JobStatus = JobStatus.RUNNING) -> queue.ClaimedJob:
    return queue.ClaimedJob(id=uuid.uuid4(), kind=KIND, payload={}, attempts=1, max_attempts=8, status=status)


ALERT_TOKEN = "SyntheticAlertTokenForTestsOnly"
ALERT_URL = f"https://discord.com/api/webhooks/424242424242424242/{ALERT_TOKEN}"


def _context(alerts: AlertSettings) -> JobContext:
    return JobContext(database=cast(Database, _StubDatabase()), settings=cast(Settings, SimpleNamespace(alerts=alerts)))


@pytest.fixture
def context() -> JobContext:
    """Without an alert URL, as the app runs unconfigured."""
    return _context(AlertSettings(_env_file=None, discord_webhook_url=None))


@pytest.fixture
def alerting() -> JobContext:
    return _context(AlertSettings(_env_file=None, discord_webhook_url=SecretStr(ALERT_URL)))


class _Webhook:
    """Stands in for Discord behind an ``httpx.MockTransport``: answers each post with ``answer``, after ``delay``
    seconds, and records it."""

    def __init__(self, answer: httpx.Response | Exception, delay: float = 0) -> None:
        self.posts: list[httpx.Request] = []
        self._answer = answer
        self._delay = delay

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        self.posts.append(request)
        await asyncio.sleep(self._delay)
        if isinstance(self._answer, Exception):
            raise self._answer
        return self._answer


def _webhook(monkeypatch, answer: httpx.Response | Exception | None = None, *, delay: float = 0) -> _Webhook:
    """Route the worker's real ``post_alert`` to a mock transport; Discord answers ``204`` unless ``answer`` says."""
    webhook = _Webhook(httpx.Response(204) if answer is None else answer, delay)
    monkeypatch.setattr(worker, "post_alert", partial(post_alert, transport=httpx.MockTransport(webhook)))
    return webhook


@pytest.fixture
def stub_queue(monkeypatch) -> dict[str, AsyncMock]:
    mocks = {
        "claim": AsyncMock(return_value=_job()),
        "succeed": AsyncMock(return_value=True),
        "fail": AsyncMock(return_value=JobStatus.PENDING),
        "defer": AsyncMock(return_value=True),
    }
    for name, mock in mocks.items():
        monkeypatch.setattr(queue, name, mock)
    return mocks


@pytest.fixture(autouse=True)
def start_jobs(monkeypatch) -> AsyncMock:
    """Stub the start's query - the stub database has no session to read the mailboxes from."""
    mock = AsyncMock(return_value=0)
    monkeypatch.setattr(worker, "ensure_every_mailbox", mock)
    return mock


@pytest.fixture(autouse=True)
def heartbeat(monkeypatch) -> AsyncMock:
    """Stub the heartbeat write - the stub database has no real session to upsert into."""
    mock = AsyncMock()
    monkeypatch.setattr(worker, "record_worker_heartbeat", mock)
    return mock


class _StubLogger:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    def _record(self, event: str, **fields) -> None:
        self.events.append((event, fields))

    info = warning = error = exception = _record

    def named(self, event: str) -> list[dict]:
        return [fields for name, fields in self.events if name == event]


@pytest.fixture
def log(monkeypatch) -> _StubLogger:
    stub = _StubLogger()
    monkeypatch.setattr(worker, "logger", stub)
    return stub


def _handle(monkeypatch, handler) -> None:
    monkeypatch.setitem(worker.HANDLERS, KIND, handler)


async def _swallows_cancellation(release: asyncio.Event) -> None:
    """Wait for ``release``, ignoring every cancellation on the way - a handler that breaks the rules."""
    while not release.is_set():
        try:
            await release.wait()
        except asyncio.CancelledError:
            pass


class _Exits:
    """A stand-in for ``os._exit`` that records the code and returns."""

    def __init__(self) -> None:
        self.codes: list[int] = []
        self.called = asyncio.Event()

    def __call__(self, code: int) -> None:
        self.codes.append(code)
        self.called.set()


def test_the_handler_timeout_lies_below_the_lease_and_the_beat_window_above_the_beat():
    assert worker.HANDLER_TIMEOUT + worker.QUEUE_CALL_TIMEOUT < queue.JOB_LEASE
    assert worker.QUEUE_CALL_TIMEOUT < worker.STALL_MARGIN
    # An alert ends before the watchdog could notice it, and httpx's own timeout of a phase lies within it.
    assert worker.ALERT_DEADLINE < worker.STALL_MARGIN
    assert timedelta(seconds=alerts_client.TIMEOUT_SECONDS) < worker.ALERT_DEADLINE
    assert worker.HEARTBEAT_FRESH_FOR > worker.BEAT_INTERVAL
    assert worker.POLL_INTERVAL == timedelta(seconds=5)


@pytest.mark.parametrize(
    ("error", "label"),
    [
        (RuntimeError("synthetic"), "RuntimeError"),
        (_Throttled(429), "_Throttled 429"),
        (_Throttled(True), "_Throttled"),
        (_Throttled("503"), "_Throttled"),
        (_Throttled(None), "_Throttled"),
    ],
)
def test_the_error_label_is_the_class_and_an_integer_status(error: Exception, label: str):
    assert worker.error_label(error) == label


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("120", timedelta(seconds=120)),
        (" 30 ", timedelta(seconds=30)),
        ("0", timedelta(0)),
        ("9" * 40, queue.RETRY_CAP),
        ("Wed, 21 Oct 2026 07:28:00 GMT", None),
        ("1.5", None),
        ("-5", None),
        ("١٢", None),
        (120, None),
        (None, None),
    ],
)
def test_retry_after_is_read_in_whole_seconds_only(value: object, expected: timedelta | None):
    assert worker.retry_after(_Throttled(503, value)) == expected


async def test_a_failing_claim_degrades_the_beat_and_the_next_clean_cycle_clears_it(context, stub_queue):
    state = worker.WorkerState()
    stub_queue["claim"].side_effect = RuntimeError("db down")

    assert await worker.run_once(context, state) is False
    assert state.degraded is True

    stub_queue["claim"].side_effect = None
    stub_queue["claim"].return_value = None
    assert await worker.run_once(context, state) is False
    assert state.degraded is False


async def test_a_failing_handler_never_degrades_the_beat(context, stub_queue, monkeypatch):
    state = worker.WorkerState(degraded=True)
    _handle(monkeypatch, AsyncMock(side_effect=_Throttled(503, "90")))

    assert await worker.run_once(context, state) is True

    assert state.degraded is False
    assert stub_queue["fail"].await_args.kwargs == {"error": "_Throttled 503", "retry_after": timedelta(seconds=90)}


@pytest.mark.parametrize("call", ["succeed", "fail"])
async def test_a_failing_outcome_degrades_the_beat(context, stub_queue, monkeypatch, call: str):
    state = worker.WorkerState()
    _handle(monkeypatch, AsyncMock(side_effect=None if call == "succeed" else RuntimeError("synthetic")))
    stub_queue[call].side_effect = RuntimeError("db down")

    assert await worker.run_once(context, state) is True
    assert state.degraded is True


async def test_a_job_that_becomes_failed_is_reported_once(context, stub_queue, monkeypatch):
    report = AsyncMock()
    monkeypatch.setattr(worker, "report_failed", report)
    _handle(monkeypatch, AsyncMock(side_effect=_Throttled(500)))
    stub_queue["fail"].return_value = JobStatus.FAILED

    await worker.run_once(context, worker.WorkerState())

    report.assert_awaited_once_with(
        context, stub_queue["claim"].return_value, "_Throttled 500", deadline=worker.ALERT_DEADLINE
    )


async def test_a_job_the_claim_finished_is_reported_and_not_run(context, stub_queue, monkeypatch):
    report = AsyncMock()
    handler = AsyncMock()
    monkeypatch.setattr(worker, "report_failed", report)
    _handle(monkeypatch, handler)
    finished = _job(status=JobStatus.FAILED)
    stub_queue["claim"].return_value = finished

    assert await worker.run_once(context, worker.WorkerState()) is True

    report.assert_awaited_once_with(context, finished, queue.LEASE_EXPIRED, deadline=worker.ALERT_DEADLINE)
    handler.assert_not_awaited()
    for call in ("succeed", "fail", "defer"):
        stub_queue[call].assert_not_awaited()


async def test_a_handler_past_its_timeout_is_a_failed_attempt(context, stub_queue, monkeypatch):
    async def hangs(context, payload):
        await asyncio.Event().wait()

    _handle(monkeypatch, hangs)
    cadence = worker.Cadence(handler_timeout=timedelta(milliseconds=20))

    await asyncio.wait_for(worker.run_once(context, worker.WorkerState(), cadence), timeout=5)

    assert stub_queue["fail"].await_args.kwargs["error"] == "HandlerTimeout"


async def test_a_handler_that_swallows_the_cut_off_and_returns_still_failed(context, stub_queue, monkeypatch):
    async def swallows(context, payload):
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            return

    _handle(monkeypatch, swallows)
    cadence = worker.Cadence(handler_timeout=timedelta(milliseconds=20))

    await asyncio.wait_for(worker.run_once(context, worker.WorkerState(), cadence), timeout=5)

    assert stub_queue["fail"].await_args.kwargs["error"] == "HandlerTimeout"
    stub_queue["succeed"].assert_not_awaited()


@pytest.mark.parametrize(
    ("raised", "label"), [(TimeoutError(), "TimeoutError"), (asyncio.CancelledError(), "CancelledError")]
)
async def test_a_timeout_or_cancellation_the_handler_raises_itself_is_a_failed_attempt(
    context, stub_queue, monkeypatch, raised: BaseException, label: str
):
    _handle(monkeypatch, AsyncMock(side_effect=raised))
    state = worker.WorkerState()

    assert await asyncio.wait_for(worker.run_once(context, state), timeout=5) is True

    assert stub_queue["fail"].await_args.kwargs["error"] == label
    stub_queue["defer"].assert_not_awaited()
    assert state.degraded is False


async def test_a_stop_cancels_the_handler_and_defers_the_job_to_be_due_at_once(context, stub_queue, monkeypatch):
    started, cancelled = asyncio.Event(), asyncio.Event()

    async def hangs(context, payload):
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise

    _handle(monkeypatch, hangs)
    state = worker.WorkerState()
    cycle = asyncio.create_task(worker.run_once(context, state))
    await asyncio.wait_for(started.wait(), timeout=5)
    state.stop.set()

    assert await asyncio.wait_for(cycle, timeout=5) is True
    assert cancelled.is_set()
    stub_queue["defer"].assert_awaited_once_with(ANY, stub_queue["claim"].return_value, delay=timedelta(0))
    stub_queue["fail"].assert_not_awaited()
    stub_queue["succeed"].assert_not_awaited()


async def test_a_job_of_an_unknown_kind_is_deferred_by_the_cap(context, stub_queue):
    stub_queue["claim"].return_value = queue.ClaimedJob(
        id=uuid.uuid4(),
        kind="test.nobody-handles-this",
        payload={},
        attempts=1,
        max_attempts=8,
        status=JobStatus.RUNNING,
    )

    assert await worker.run_once(context, worker.WorkerState()) is True

    assert stub_queue["defer"].await_args.kwargs == {"delay": queue.RETRY_CAP}
    stub_queue["fail"].assert_not_awaited()


async def test_a_failing_report_is_logged_by_its_class_and_never_degrades_the_beat(
    context, stub_queue, monkeypatch, log
):
    def refuses(event: str, **fields) -> None:
        if event == "job_failed":
            raise RuntimeError("synthetic alert failure")
        log._record(event, **fields)

    monkeypatch.setattr(log, "error", refuses)
    _handle(monkeypatch, AsyncMock(side_effect=_Throttled(500)))
    stub_queue["fail"].return_value = JobStatus.FAILED
    state = worker.WorkerState()

    assert await worker.run_once(context, state) is True

    assert state.degraded is False
    assert [fields["error"] for fields in log.named("job_report_failed")] == ["RuntimeError"]
    assert log.named("job_outcome_failed") == []


async def test_a_job_that_becomes_failed_posts_its_kind_id_attempts_and_error_once(alerting, stub_queue, monkeypatch):
    webhook = _webhook(monkeypatch)
    _handle(monkeypatch, AsyncMock(side_effect=_Throttled(500)))
    stub_queue["fail"].return_value = JobStatus.FAILED
    job = stub_queue["claim"].return_value

    assert await worker.run_once(alerting, worker.WorkerState()) is True

    (post,) = webhook.posts
    assert json.loads(post.content) == {
        "content": f"knotum API job failed: {KIND} {job.id} after 1 attempt(s) (_Throttled 500)",
        "allowed_mentions": {"parse": []},
    }


async def test_a_job_the_claim_finished_is_posted_too(alerting, stub_queue, monkeypatch):
    webhook = _webhook(monkeypatch)
    stub_queue["claim"].return_value = _job(status=JobStatus.FAILED)

    await worker.run_once(alerting, worker.WorkerState())

    assert queue.LEASE_EXPIRED in json.loads(webhook.posts[0].content)["content"]


async def test_without_an_alert_url_a_failed_job_is_only_logged(context, stub_queue, monkeypatch, log):
    webhook = _webhook(monkeypatch)
    _handle(monkeypatch, AsyncMock(side_effect=_Throttled(500)))
    stub_queue["fail"].return_value = JobStatus.FAILED

    await worker.run_once(context, worker.WorkerState())

    assert webhook.posts == []
    assert [fields["error"] for fields in log.named("job_failed")] == ["_Throttled 500"]
    assert log.named("job_report_failed") == []


@pytest.mark.parametrize(
    ("answer", "label"),
    [
        (httpx.Response(400), "IntegrationRejectedError"),
        (httpx.Response(429), "IntegrationRejectedError"),
        (httpx.Response(503), "OutcomeUnknownError"),
        (httpx.ReadTimeout("timed out"), "OutcomeUnknownError"),
        (httpx.ConnectError("refused"), "OutcomeUnknownError"),
    ],
)
async def test_a_failing_post_is_logged_by_its_class_and_changes_nothing_about_the_job_or_the_beat(
    alerting, stub_queue, monkeypatch, log, answer, label: str
):
    webhook = _webhook(monkeypatch, answer)
    _handle(monkeypatch, AsyncMock(side_effect=_Throttled(500)))
    stub_queue["fail"].return_value = JobStatus.FAILED
    state = worker.WorkerState()

    assert await worker.run_once(alerting, state) is True

    assert len(webhook.posts) == 1
    stub_queue["fail"].assert_awaited_once()
    stub_queue["succeed"].assert_not_awaited()
    stub_queue["defer"].assert_not_awaited()
    assert state.degraded is False
    assert [fields["error"] for fields in log.named("job_report_failed")] == [label]
    assert log.named("job_outcome_failed") == []
    assert ALERT_TOKEN not in repr(log.events)


# --- a handler that returns a label: the job succeeds, and the label is reported once ---

FINDING = "SyntheticFinding"


async def test_a_returned_label_is_posted_once_after_the_success_is_recorded(alerting, stub_queue, monkeypatch, log):
    order: list[str] = []
    stub_queue["succeed"].side_effect = lambda session, job: order.append("succeed") or True
    webhook = _webhook(monkeypatch)
    monkeypatch.setattr(webhook, "posts", _Recorded(order))
    _handle(monkeypatch, AsyncMock(return_value=FINDING))
    job = stub_queue["claim"].return_value
    state = worker.WorkerState()

    assert await worker.run_once(alerting, state) is True

    assert order == ["succeed", "post"]
    stub_queue["fail"].assert_not_awaited()
    stub_queue["defer"].assert_not_awaited()
    (post,) = webhook.posts
    assert json.loads(post.content) == {
        "content": f"knotum API job reported: {KIND} {job.id} ({FINDING})",
        "allowed_mentions": {"parse": []},
    }
    assert "failed" not in json.loads(post.content)["content"]
    assert log.named("job_reported") == [{"job_id": str(job.id), "kind": KIND, "label": FINDING}]
    assert state.degraded is False


@pytest.mark.parametrize("returned", [None, b"bytes", 42], ids=["none", "bytes", "int"])
async def test_a_handler_without_a_label_posts_nothing(alerting, stub_queue, monkeypatch, log, returned: object):
    webhook = _webhook(monkeypatch)
    _handle(monkeypatch, AsyncMock(return_value=returned))

    assert await worker.run_once(alerting, worker.WorkerState()) is True

    stub_queue["succeed"].assert_awaited_once()
    assert webhook.posts == []
    assert log.named("job_reported") == []


async def test_without_an_alert_url_a_label_is_only_logged(context, stub_queue, monkeypatch, log):
    webhook = _webhook(monkeypatch)
    _handle(monkeypatch, AsyncMock(return_value=FINDING))

    await worker.run_once(context, worker.WorkerState())

    stub_queue["succeed"].assert_awaited_once()
    assert webhook.posts == []
    assert [fields["label"] for fields in log.named("job_reported")] == [FINDING]


@pytest.mark.parametrize(
    ("answer", "label"),
    [(httpx.Response(400), "IntegrationRejectedError"), (httpx.ConnectError("refused"), "OutcomeUnknownError")],
)
async def test_a_failing_post_of_a_label_changes_nothing_about_the_job_or_the_beat(
    alerting, stub_queue, monkeypatch, log, answer, label: str
):
    webhook = _webhook(monkeypatch, answer)
    _handle(monkeypatch, AsyncMock(return_value=FINDING))
    state = worker.WorkerState()

    assert await worker.run_once(alerting, state) is True

    assert len(webhook.posts) == 1
    stub_queue["succeed"].assert_awaited_once()
    stub_queue["fail"].assert_not_awaited()
    stub_queue["defer"].assert_not_awaited()
    assert state.degraded is False
    assert [fields["error"] for fields in log.named("job_report_failed")] == [label]
    assert log.named("job_outcome_failed") == []


async def test_a_label_is_not_posted_when_the_success_cannot_be_recorded(alerting, stub_queue, monkeypatch, log):
    webhook = _webhook(monkeypatch)
    _handle(monkeypatch, AsyncMock(return_value=FINDING))
    stub_queue["succeed"].side_effect = RuntimeError("db down")
    state = worker.WorkerState()

    assert await worker.run_once(alerting, state) is True

    assert webhook.posts == []
    assert state.degraded is True


async def test_a_label_returned_after_the_cut_off_is_a_failed_attempt(alerting, stub_queue, monkeypatch):
    async def swallows(context, payload):
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            return FINDING

    webhook = _webhook(monkeypatch)
    _handle(monkeypatch, swallows)
    cadence = worker.Cadence(handler_timeout=timedelta(milliseconds=20))

    await asyncio.wait_for(worker.run_once(alerting, worker.WorkerState(), cadence), timeout=5)

    assert stub_queue["fail"].await_args.kwargs["error"] == "HandlerTimeout"
    stub_queue["succeed"].assert_not_awaited()
    assert webhook.posts == []


@pytest.mark.parametrize(
    "label",
    [
        "AAMkSyntheticEventId7f3a==",
        "synthetic-lessons-row@example.org",
        "",
        "A" * 5000,
        "Exception Category Changed",
        "exceptionCategoryChanged",
        "ExceptionCategoryChanged\n",
        "Ä" + "x" * 3,
        "A" * 65,
    ],
    ids=["event-id", "address", "empty", "long", "space", "lower-start", "newline", "non-ascii", "65-chars"],
)
async def test_a_label_that_is_no_word_is_refused_never_posted_or_logged_and_the_job_still_succeeds(
    alerting, stub_queue, monkeypatch, log, label: str
):
    webhook = _webhook(monkeypatch)
    _handle(monkeypatch, AsyncMock(return_value=label))
    job = stub_queue["claim"].return_value

    assert await worker.run_once(alerting, worker.WorkerState()) is True

    stub_queue["succeed"].assert_awaited_once()
    stub_queue["fail"].assert_not_awaited()
    assert webhook.posts == []
    assert log.named("job_reported") == []
    assert log.named("job_label_refused") == [{"job_id": str(job.id), "kind": KIND}]
    if label:
        assert label not in repr(log.events)


@pytest.mark.parametrize("label", ["A", "ExceptionCategoryUnchecked", "A" * 64])
async def test_a_label_of_one_word_up_to_64_letters_is_posted(alerting, stub_queue, monkeypatch, log, label: str):
    webhook = _webhook(monkeypatch)
    _handle(monkeypatch, AsyncMock(return_value=label))

    await worker.run_once(alerting, worker.WorkerState())

    assert len(webhook.posts) == 1
    assert log.named("job_label_refused") == []


async def test_a_label_is_reported_once_even_when_another_claim_holds_the_job(alerting, stub_queue, monkeypatch, log):
    """The stale holder's success changes nothing, but its finding stands: the other claim's run reads the effect
    and reports nothing."""
    webhook = _webhook(monkeypatch)
    _handle(monkeypatch, AsyncMock(return_value=FINDING))
    stub_queue["succeed"].return_value = False

    assert await worker.run_once(alerting, worker.WorkerState()) is True

    assert len(webhook.posts) == 1
    assert len(log.named("job_claim_stale")) == 1


async def test_a_labels_alert_past_its_deadline_is_cut_and_never_trips_the_watchdog(
    alerting, stub_queue, monkeypatch, log
):
    limit = (FAST.handler_timeout + FAST.stall_margin).total_seconds()
    webhook = _webhook(monkeypatch, delay=limit * 2)
    _handle(monkeypatch, AsyncMock(return_value=FINDING))
    jobs = iter([_job()])
    stub_queue["claim"].side_effect = lambda session: next(jobs, None)
    state, exits = worker.WorkerState(), _Exits()
    running = asyncio.create_task(worker.run_forever(alerting, state, FAST, exits))

    await asyncio.sleep(limit * 4)
    state.stop.set()
    await asyncio.wait_for(running, timeout=5)

    assert exits.codes == []
    assert log.named("jobs_loop_stalled") == []
    assert len(webhook.posts) == 1
    assert [fields["error"] for fields in log.named("job_report_failed")] == ["TimeoutError"]
    stub_queue["succeed"].assert_awaited_once()


async def test_a_labels_report_starts_from_a_fresh_progress_stamp(alerting, stub_queue, monkeypatch, log):
    """As for a failed job: a handler takes 80 % of its timeout, then the alert its whole deadline."""

    async def long_then_finds(context, payload) -> str:
        await asyncio.sleep(ROOMY.handler_timeout.total_seconds() * 0.8)
        return FINDING

    cadence = ROOMY
    slack = timedelta(milliseconds=100)
    assert (
        cadence.alert_deadline + slack
        < cadence.handler_timeout + cadence.stall_margin
        < cadence.handler_timeout * 0.8 + cadence.alert_deadline - slack
    )
    webhook = _webhook(monkeypatch, delay=1)
    _handle(monkeypatch, long_then_finds)
    jobs = iter([_job()])
    stub_queue["claim"].side_effect = lambda session: next(jobs, None)
    state, exits = worker.WorkerState(), _Exits()
    running = asyncio.create_task(worker.run_forever(alerting, state, cadence, exits))

    await asyncio.sleep((cadence.handler_timeout + cadence.stall_margin).total_seconds() * 3)
    state.stop.set()
    await asyncio.wait_for(running, timeout=5)

    assert exits.codes == []
    assert len(webhook.posts) == 1
    assert [fields["error"] for fields in log.named("job_report_failed")] == ["TimeoutError"]


class _Recorded(list):
    """The webhook's list of posts, noting each post in a shared order."""

    def __init__(self, order: list[str]) -> None:
        super().__init__()
        self._order = order

    def append(self, item) -> None:
        self._order.append("post")
        super().append(item)


@pytest.mark.parametrize("claim_finished", [False, True], ids=["last-attempt", "lease-expired"])
async def test_an_alert_past_its_deadline_is_cut_and_never_trips_the_watchdog(
    alerting, stub_queue, monkeypatch, log, claim_finished: bool
):
    """Discord answers after twice the watchdog's limit: the deadline cuts the post, and the loop keeps its progress."""
    limit = (FAST.handler_timeout + FAST.stall_margin).total_seconds()
    webhook = _webhook(monkeypatch, delay=limit * 2)
    if claim_finished:
        jobs = iter([_job(status=JobStatus.FAILED)])
    else:
        _handle(monkeypatch, AsyncMock(side_effect=_Throttled(500)))
        jobs = iter([_job()])
        stub_queue["fail"].return_value = JobStatus.FAILED
    stub_queue["claim"].side_effect = lambda session: next(jobs, None)
    state, exits = worker.WorkerState(), _Exits()
    degraded: list[bool] = []
    monkeypatch.setattr(
        worker, "beat", AsyncMock(side_effect=lambda context, state, fresh_for: degraded.append(state.degraded))
    )
    running = asyncio.create_task(worker.run_forever(alerting, state, FAST, exits))

    await asyncio.sleep(limit * 4)
    state.stop.set()
    await asyncio.wait_for(running, timeout=5)

    assert exits.codes == []
    assert log.named("jobs_loop_stalled") == []
    assert len(webhook.posts) == 1
    assert [fields["error"] for fields in log.named("job_report_failed")] == ["TimeoutError"]
    assert stub_queue["fail"].await_count == (0 if claim_finished else 1)
    stub_queue["succeed"].assert_not_awaited()
    stub_queue["defer"].assert_not_awaited()
    assert degraded and not any(degraded)


async def test_the_report_starts_from_a_fresh_progress_stamp(alerting, stub_queue, monkeypatch, log):
    """A handler takes 80 % of its timeout, then the alert its whole deadline: each fits the watchdog's limit, both
    together do not - so the outcome must stamp progress before the report starts."""

    async def long_then_fails(context, payload) -> None:
        await asyncio.sleep(ROOMY.handler_timeout.total_seconds() * 0.8)
        raise _Throttled(500)

    cadence = ROOMY
    slack = timedelta(milliseconds=100)
    assert (
        cadence.alert_deadline + slack
        < cadence.handler_timeout + cadence.stall_margin
        < cadence.handler_timeout * 0.8 + cadence.alert_deadline - slack
    )
    webhook = _webhook(monkeypatch, delay=1)
    _handle(monkeypatch, long_then_fails)
    jobs = iter([_job()])
    stub_queue["claim"].side_effect = lambda session: next(jobs, None)
    stub_queue["fail"].return_value = JobStatus.FAILED
    state, exits = worker.WorkerState(), _Exits()
    running = asyncio.create_task(worker.run_forever(alerting, state, cadence, exits))

    await asyncio.sleep((cadence.handler_timeout + cadence.stall_margin).total_seconds() * 3)
    state.stop.set()
    await asyncio.wait_for(running, timeout=5)

    assert exits.codes == []
    assert len(webhook.posts) == 1
    assert [fields["error"] for fields in log.named("job_report_failed")] == ["TimeoutError"]


async def test_a_queue_call_that_hangs_is_a_failing_one_and_the_loop_goes_on(context, stub_queue, log):
    calls = 0

    async def hangs_once(session):
        nonlocal calls
        calls += 1
        if calls == 1:
            await asyncio.Event().wait()
        return None

    stub_queue["claim"].side_effect = hangs_once
    state, exits = worker.WorkerState(), _Exits()
    running = asyncio.create_task(worker.run_forever(context, state, FAST, exits))

    async def looked_again() -> None:
        while calls < 3:
            await asyncio.sleep(0.01)

    await asyncio.wait_for(looked_again(), timeout=5)
    state.stop.set()
    await asyncio.wait_for(running, timeout=5)

    assert len(log.named("job_claim_failed")) == 1
    assert state.degraded is False, "the clean cycles after the hang cleared it"
    assert exits.codes == []


async def test_a_handler_that_ignores_cancellation_past_its_timeout_trips_the_watchdog(
    context, stub_queue, monkeypatch, log
):
    release = asyncio.Event()
    _handle(monkeypatch, lambda context, payload: _swallows_cancellation(release))
    state, exits = worker.WorkerState(), _Exits()
    running = asyncio.create_task(worker.run_forever(context, state, FAST, exits))
    try:
        await asyncio.wait_for(exits.called.wait(), timeout=5)
    finally:
        release.set()
        state.stop.set()
        await asyncio.wait_for(running, timeout=5)

    assert exits.codes == [1]
    (stalled,) = log.named("jobs_loop_stalled")
    assert set(stalled) == {"stalled_s"}
    assert stalled["stalled_s"] > (FAST.handler_timeout + FAST.stall_margin).total_seconds()


@pytest.mark.parametrize("busy", [False, True], ids=["idle", "long-handlers-in-time"])
async def test_a_loop_that_makes_progress_never_trips_the_watchdog(context, stub_queue, monkeypatch, busy: bool):
    if busy:

        async def long(context, payload) -> None:
            # Each job takes 60 % of its timeout - 200 ms short of it, and twice the stall margin alone.
            await asyncio.sleep(ROOMY.handler_timeout.total_seconds() * 0.6)

        _handle(monkeypatch, long)
    else:
        stub_queue["claim"].return_value = None
    state, exits = worker.WorkerState(), _Exits()
    running = asyncio.create_task(worker.run_forever(context, state, ROOMY, exits))

    # Several times the watchdog's limit.
    await asyncio.sleep((ROOMY.handler_timeout + ROOMY.stall_margin).total_seconds() * 4)
    state.stop.set()
    await asyncio.wait_for(running, timeout=5)

    assert exits.codes == []
    if busy:
        assert stub_queue["succeed"].await_count >= 5
        stub_queue["fail"].assert_not_awaited()


async def test_a_beat_task_that_dies_stops_the_worker(context, stub_queue, monkeypatch, log):
    stub_queue["claim"].return_value = None
    monkeypatch.setattr(worker, "beat", AsyncMock(side_effect=RuntimeError("synthetic")))
    state = worker.WorkerState()

    await asyncio.wait_for(worker.run_forever(context, state, FAST, _Exits()), timeout=5)

    assert state.stop.is_set()
    assert log.named("jobs_beat_stopped") == [{"error": "RuntimeError"}]
    assert log.named("jobs_stopped") == [{}]


# --- the start: calendar.ensure_mailbox for every mailbox ---


async def test_a_failing_start_call_is_logged_by_its_class_and_never_raises(context, monkeypatch, log):
    failing = AsyncMock(side_effect=ConnectionRefusedError("synthetic-db-host.example.org refused"))
    monkeypatch.setattr(worker, "ensure_every_mailbox", failing)

    await worker.store_start_jobs(context, FAST)

    failing.assert_awaited_once()
    assert log.events == [("jobs_start_jobs_failed", {"error": "ConnectionRefusedError"})]


async def test_a_start_call_that_hangs_is_cut_at_the_queue_call_timeout(context, monkeypatch, log):
    async def hangs(session: object) -> int:
        await asyncio.sleep(10)
        return 0

    monkeypatch.setattr(worker, "ensure_every_mailbox", hangs)

    await asyncio.wait_for(worker.store_start_jobs(context, FAST), timeout=5)

    assert log.events == [("jobs_start_jobs_failed", {"error": "TimeoutError"})]


async def test_the_start_jobs_are_stored_once_the_beat_runs_and_before_the_first_claim(
    context, stub_queue, monkeypatch, heartbeat
):
    """A slow database at the start never makes the first beat late, and the start's jobs precede every claim."""
    state = worker.WorkerState()
    order: list[str] = []

    async def slow_start(session: object) -> int:
        await asyncio.sleep(0.03)
        order.append(f"start after {heartbeat.await_count} beat(s)")
        return 0

    async def claim(session: object) -> None:
        order.append("claim")
        state.stop.set()

    monkeypatch.setattr(worker, "ensure_every_mailbox", slow_start)
    stub_queue["claim"].side_effect = claim

    await asyncio.wait_for(worker.run_forever(context, state, FAST, _Exits()), timeout=5)

    assert len(order) == 2 and order[1] == "claim"
    assert order[0] != "start after 0 beat(s)"


async def test_the_loop_runs_after_a_failing_start_call(context, stub_queue, monkeypatch, log):
    state = worker.WorkerState()
    monkeypatch.setattr(worker, "ensure_every_mailbox", AsyncMock(side_effect=OSError("synthetic")))

    async def claim(session: object) -> None:
        state.stop.set()

    stub_queue["claim"].side_effect = claim

    await asyncio.wait_for(worker.run_forever(context, state, FAST, _Exits()), timeout=5)

    stub_queue["claim"].assert_awaited_once()
    assert log.named("jobs_start_jobs_failed") == [{"error": "OSError"}]
    assert not state.degraded
