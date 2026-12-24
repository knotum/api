"""The scheduled refresh (billing spec, "Payment state"; SF6-5; BIL-27, BIL-33) and the worker's start, against
Postgres and ``FakeSevdesk``'s ``httpx.MockTransport``, at a fixed ``now`` and a counting ``clock`` - never a real one.
The handler commits each invoice, so the fixture clears the jobs, the sync states and the student's rows. Every name is
synthetic."""

import datetime as dt
import itertools
import uuid
from collections.abc import AsyncIterator
from functools import partial
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import delete, func, select, update

from app.core.config import Settings
from app.core.db import Database
from app.core.db.models import (
    Invoice,
    InvoiceKind,
    InvoiceState,
    Job,
    JobStatus,
    Lesson,
    LessonCharge,
    LessonStatus,
    Party,
    PreferredMeetingTool,
    PrepaidAccount,
    PrepaidEntry,
    PrepaidEntryKind,
    SyncFailure,
    SyncSource,
    SyncState,
)
from app.integrations.config import IntegrationAccount, IntegrationMode
from app.integrations.sevdesk.config import SevdeskSettings
from app.services.billing import lessons
from app.services.billing.jobs import REFRESH_INVOICES, refresh_invoices_job
from app.services.billing.sync_state import record_sync
from app.services.crm import persons
from app.services.crm.inputs import StudentRoleData
from app.services.jobs import queue
from app.services.jobs.handler import JobContext
from app.workers import jobs as worker
from tests.db.billing.charge_support import CHARGING, charge
from tests.integrations.sevdesk.fake_sevdesk import ACCOUNT_ID, TOKEN, FakeSevdesk, objects, page, recorded_object

pytestmark = pytest.mark.db

NOW = dt.datetime(2026, 12, 17, 9, tzinfo=dt.UTC)
"""10:00 in Berlin: the last ``REFRESH_AT`` was 08:00Z today, the next is 08:00Z tomorrow."""
SINCE = dt.datetime(2026, 12, 17, 8, tzinfo=dt.UTC)
TO_NEXT = dt.timedelta(hours=23)
FAILING = httpx.Response(500, json={"error": {"message": "synthetic"}})


def _sevdesk(**fields: Any) -> SevdeskSettings:
    settings = SevdeskSettings(
        _env_file=None, account=IntegrationAccount.TRIAL, token=SecretStr(TOKEN), expected_account_id=ACCOUNT_ID
    )
    return settings.model_copy(update=fields)


async def _clear(db: Database, student: uuid.UUID | None = None) -> None:
    async with db.session() as cleanup:
        await cleanup.execute(delete(Job))
        await cleanup.execute(delete(SyncState))
        if student is not None:
            accounts = select(PrepaidAccount.id).where(PrepaidAccount.payer_party_id == student)
            await cleanup.execute(delete(PrepaidEntry).where(PrepaidEntry.prepaid_account_id.in_(accounts)))
            await cleanup.execute(delete(LessonCharge).where(LessonCharge.student_party_id == student))
            await cleanup.execute(delete(Invoice).where(Invoice.payer_party_id == student))
            await cleanup.execute(delete(Lesson).where(Lesson.student_party_id == student))
            await cleanup.execute(delete(PrepaidAccount).where(PrepaidAccount.payer_party_id == student))
            await cleanup.execute(delete(Party).where(Party.id == student))


@pytest.fixture
async def student(db: Database) -> AsyncIterator[uuid.UUID]:
    """A committed synthetic student who pays for itself; afterwards its invoices, jobs and sync states are gone."""
    await _clear(db)
    role = StudentRoleData(preferred_meeting_tool=PreferredMeetingTool.DISCORD)
    async with db.session() as setup:
        student_id = (await persons.create_person(setup, firstname="Rita", lastname="Refresh", student=role)).id
    try:
        yield student_id
    finally:
        await _clear(db, student_id)


@pytest.fixture
def context(db: Database) -> JobContext:
    return JobContext(database=db, settings=Settings(_env_file=None).model_copy(update={"sevdesk": _sevdesk()}))


@pytest.fixture
def fake() -> FakeSevdesk:
    fake = FakeSevdesk()
    fake.on("GET", "/Invoice", page([]))  # a reconcile would find no draft and fail the invoice
    return fake


async def _invoices(db: Database, student: uuid.UUID, **cases: dict[str, Any]) -> dict[str, uuid.UUID]:
    """One invoice per case, each charging a held lesson: a draft with sevDesk id 9001, 9002, ... in the cases' order
    unless the case says otherwise."""
    found: dict[str, uuid.UUID] = {}
    async with db.session() as setup:
        for n, (name, fields) in enumerate(cases.items()):
            lesson = await lessons.create_lesson(
                setup,
                student_id=student,
                subject="Mathe",
                starts_at=NOW - dt.timedelta(days=n + 1),
                minutes=60,
                status=LessonStatus.HELD,
                charging=CHARGING,
            )
            invoice_id = (await charge(setup, lesson.id)).invoice_id
            assert invoice_id is not None
            values = {"sevdesk_invoice_id": str(9001 + n), **fields}
            await setup.execute(update(Invoice).where(Invoice.id == invoice_id).values(**values))
            found[name] = invoice_id
    return found


def _answering(fake: FakeSevdesk, cases: dict[str, uuid.UUID]) -> None:
    """sevDesk answers each id with a draft as ``read-back-28``, without positions."""
    for sevdesk_id in range(9001, 9001 + len(cases)):
        fake.on("GET", f"/Invoice/{sevdesk_id}", objects([recorded_object("read-back-28") | {"id": str(sevdesk_id)}]))
        fake.on("GET", f"/Invoice/{sevdesk_id}/getPositions", objects([]))


def _run(context: JobContext, fake: FakeSevdesk, now: dt.datetime = NOW, **kwargs: Any) -> Any:
    return partial(refresh_invoices_job, transport=fake.transport, now=lambda: now, **kwargs)(context, {})


def _read(fake: FakeSevdesk, cases: dict[str, uuid.UUID]) -> list[str]:
    """The cases whose invoice the runs read, in order."""
    return [list(cases)[int(path[13:]) - 9001] for path in fake.sent() if path.count("/") == 2 and "/Invoice/" in path]


async def _rows(db: Database, student: uuid.UUID) -> dict[uuid.UUID, tuple[Any, ...]]:
    """Each invoice: state, flag, attempt, last read and active charges."""
    async with db.session(write=False) as session:
        rows = await session.execute(
            select(
                Invoice.id,
                Invoice.state,
                Invoice.sevdesk_missing,
                Invoice.refresh_attempted_at,
                Invoice.refreshed_at,
                select(func.count())
                .where(LessonCharge.invoice_id == Invoice.id, LessonCharge.voided_at.is_(None))
                .scalar_subquery(),
            ).where(Invoice.payer_party_id == student)
        )
        return {row[0]: tuple(row[1:]) for row in rows}


async def _successors(db: Database) -> list[tuple[JobStatus, dt.timedelta]]:
    async with db.session(write=False) as session:
        jobs = await session.scalars(select(Job).where(Job.kind == REFRESH_INVOICES))
        return [(job.status, job.available_at - job.created_at) for job in jobs]


async def _sync(db: Database) -> tuple[Any, ...] | None:
    async with db.session(write=False) as session:
        state = await session.get(SyncState, SyncSource.INVOICE_REFRESH)
        return None if state is None else (state.succeeded_at, state.failure, state.counts)


async def test_a_run_reads_the_batch_never_tried_first_then_the_oldest_attempt_and_nothing_a_person_decides(
    context: JobContext, fake: FakeSevdesk, student: uuid.UUID
):
    """BIL-33, PD7: an invoice attempted since the last ``REFRESH_AT``, a paid one and a final one are not due; an
    ``unknown`` one is never read, reconciled or failed, though a reconcile would find no draft."""
    assert worker.HANDLERS[REFRESH_INVOICES] is refresh_invoices_job
    db = context.database
    cases = await _invoices(
        db,
        student,
        oldest=dict(refresh_attempted_at=SINCE - dt.timedelta(days=2)),
        older=dict(refresh_attempted_at=SINCE - dt.timedelta(minutes=1)),
        never=dict(),
        attempted_since=dict(refresh_attempted_at=SINCE),
        paid=dict(state=InvoiceState.ISSUED, sevdesk_status=1000, sevdesk_paid_cents=3000, sevdesk_gross_cents=3000)
        | dict(due_on=dt.date(2026, 12, 1)),
        unknown=dict(state=InvoiceState.UNKNOWN, sevdesk_invoice_id=None, created_at=func.now() - dt.timedelta(days=1)),
        discarded=dict(state=InvoiceState.DISCARDED),
    )
    _answering(fake, cases)
    before = await _rows(db, student)

    assert await _run(context, fake, batch=2) is None
    first = _read(fake, cases)
    assert await _run(context, fake, batch=2) is None

    assert (first, _read(fake, cases)[len(first) :]) == (["never", "oldest"], ["older"])
    assert {path for path in fake.sent() if not path.startswith("GET /Invoice/")} == {"GET /SevClient"}
    after = await _rows(db, student)
    untouched = ("attempted_since", "paid", "unknown", "discarded")
    assert [after[cases[name]] for name in untouched] == [before[cases[name]] for name in untouched]


def _counting(*readings: float) -> Any:
    """A monotonic clock that reads ``readings``, then the last one for ever."""
    return itertools.chain(readings, itertools.repeat(readings[-1])).__next__


EARLIER = NOW - dt.timedelta(days=1)
SPRING = dt.datetime(2027, 3, 27, 9, tzinfo=dt.UTC)
"""10:00 in Berlin the day before the clocks go forward: the next 09:00 is 22 hours later."""
AUTUMN = dt.datetime(2026, 10, 24, 8, tzinfo=dt.UTC)
"""10:00 in Berlin the day before the clocks go back: the next 09:00 is 24 hours later."""
OTHER_ACCOUNT = objects([{"id": str(ACCOUNT_ID + 1), "objectName": "SevClient", "name": "x"}])
UNSTORABLE = objects([recorded_object("read-back-28") | {"id": "9001", "status": "200", "timeToPay": "99999999"}])
"""A ``timeToPay`` that overflows ``due_on``."""
ZERO, H22, H24 = dt.timedelta(0), dt.timedelta(hours=22), dt.timedelta(hours=24)
REFUSED, UNAVAILABLE, REPORTED = "sevdesk_refused", "sevdesk_unavailable", "InvoiceRefreshFailing"
# due invoices, now, kwargs, sevDesk, the run before, invoices read, successor's delay, failure, label
RUNS: dict[str, tuple[Any, ...]] = {
    "due invoices left at the batch": (3, NOW, {"batch": 2}, "answers", None, 2, ZERO, None, None),
    "due invoices left at the timeout": (2, NOW, {"clock": _counting(0, 0, 1e6)}, "answers", None, 1, ZERO, None, None),
    "every due invoice reached": (2, NOW, {}, "answers", None, 2, TO_NEXT, None, None),
    "across the spring change": (1, SPRING, {}, "answers", None, 1, H22, None, None),
    "across the autumn change": (1, AUTUMN, {}, "answers", None, 1, H24, None, None),
    "a failed identity check on the first run": (2, NOW, {}, "another account", None, 0, TO_NEXT, REFUSED, REPORTED),
    "the first run failed, and so does the next": (1, NOW, {}, "fails", "first failed", 1, TO_NEXT, UNAVAILABLE, None),
    "a failed identity check after a success": (2, NOW, {}, "another account", "ok", 0, TO_NEXT, REFUSED, REPORTED),
    "every read failed after a success": (2, NOW, {}, "fails", "ok", 2, TO_NEXT, UNAVAILABLE, REPORTED),
    "every read failed after a recovery": (1, NOW, {}, "fails", "recovered", 1, TO_NEXT, UNAVAILABLE, REPORTED),
    "no read could be stored": (1, NOW, {}, "cannot be stored", "ok", 1, TO_NEXT, UNAVAILABLE, REPORTED),
    "every read failed while failing": (1, NOW, {}, "fails", "failing", 1, TO_NEXT, UNAVAILABLE, None),
    "nothing due while failing": (0, NOW, {}, "fails", "failing", 0, TO_NEXT, None, None),
}


@pytest.mark.parametrize("run", RUNS.values(), ids=RUNS)
async def test_a_run_records_itself_and_stores_one_successor_at_once_while_due_invoices_are_left_else_at_refresh_at(
    context: JobContext, fake: FakeSevdesk, student: uuid.UUID, run: tuple[Any, ...]
):
    """BIL-27: the next ``REFRESH_AT`` is 09:00 Berlin wall time, daylight saving included - the queue holds no
    schedule. A run fails only on the identity check or when every read it tried failed, and reports an outage's
    first failing run, the very first run included; a success re-arms the report."""
    due, now, kwargs, sevdesk, previous, read, delay, failure, label = run
    db = context.database
    async with db.session() as session:
        for failed in {None: [], "ok": [0], "failing": [0, 1], "first failed": [1], "recovered": [1, 0]}[previous]:
            before = SyncFailure.SEVDESK_UNAVAILABLE if failed else None
            await record_sync(session, SyncSource.INVOICE_REFRESH, now=EARLIER, failure=before)
    cases = await _invoices(db, student, **{f"due {n}": {} for n in range(due)})
    _answering(fake, cases)
    if sevdesk == "another account":
        fake.on("GET", "/SevClient", OTHER_ACCOUNT)
    failing = {"fails": FAILING, "cannot be stored": UNSTORABLE}.get(sevdesk)
    if failing is not None:
        for sevdesk_id in range(9001, 9001 + due):
            fake.on("GET", f"/Invoice/{sevdesk_id}", failing)

    assert await _run(context, fake, now, **kwargs) == label

    assert len(_read(fake, cases)) == read
    assert await _successors(db) == [(JobStatus.PENDING, delay)]
    state = await _sync(db)
    assert state is not None and state[1] == failure


@pytest.mark.parametrize(
    ("state", "answer", "missing"),
    [
        (InvoiceState.CREATED, httpx.Response(404, json={"error": {"message": "synthetic"}}), True),
        (InvoiceState.ISSUED, httpx.Response(404, json={"error": {"message": "synthetic"}}), True),
        (InvoiceState.CREATED, httpx.Response(401, json={"message": "synthetic"}), False),
        (InvoiceState.ISSUED, FAILING, False),
        (InvoiceState.CREATED, httpx.ConnectError("synthetic: the read failed"), False),
        (InvoiceState.ISSUED, UNSTORABLE, False),
    ],
    ids=[
        "404 on a draft",
        "404 on an issued invoice",
        "401",
        "5xx",
        "a lost connection",
        "a read that cannot be stored",
    ],
)
async def test_each_invoice_commits_on_its_own_and_a_404_only_flags_it(
    context: JobContext,
    fake: FakeSevdesk,
    student: uuid.UUID,
    state: InvoiceState,
    answer: httpx.Response | Exception,
    missing: bool,
):
    """BIL-27, BIL-33, money rule 13: the failing invoice is tried first and the other is still refreshed, its flag
    cleared; neither changes state or a charge, a failure stores nothing but the attempt, and the run succeeds."""
    db = context.database
    older = SINCE - dt.timedelta(days=1)
    other = dict(refresh_attempted_at=older, sevdesk_missing=True)
    cases = await _invoices(db, student, failing=dict(state=state), other=other)
    _answering(fake, cases)
    fake.on("GET", "/Invoice/9001", answer)

    assert await _run(context, fake) is None

    rows = await _rows(db, student)
    assert rows[cases["failing"]] == (state, missing, NOW, None, 1)
    assert rows[cases["other"]] == (InvoiceState.CREATED, False, NOW, NOW, 1)
    assert fake.sent() == fake.sent("GET")
    counts = {"refreshed": 1, "missing": int(missing), "failed": int(not missing)}
    assert await _sync(db) == (NOW, None, counts)


@pytest.mark.parametrize(
    ("sevdesk", "pending", "stored"),
    [
        ({}, None, TO_NEXT),
        ({}, dt.timedelta(0), dt.timedelta(0)),
        ({"token": None}, None, None),
        ({"mode": IntegrationMode.FAKE}, None, None),
    ],
    ids=["a token", "a pending refresh due earlier", "no token", "the fake mode"],
)
async def test_the_start_stores_the_refresh_due_at_the_next_refresh_at_only_while_sevdesk_is_read(
    context: JobContext,
    fake: FakeSevdesk,
    student: uuid.UUID,
    sevdesk: dict[str, Any],
    pending: dt.timedelta | None,
    stored: dt.timedelta | None,
):
    """A restart runs no read early; without a token or in the fake mode a stored refresh ends without a read or a
    successor."""
    started = JobContext(context.database, context.settings.model_copy(update={"sevdesk": _sevdesk(**sevdesk)}))
    if pending is not None:
        async with context.database.session() as session:
            await queue.enqueue(session, REFRESH_INVOICES, {}, dedupe_key="invoice-refresh", delay=pending)

    await worker.store_start_jobs(started, now=lambda: NOW)
    successors = await _successors(context.database)
    if stored is None:
        await _invoices(context.database, student, due={})
        before = await _rows(context.database, student)
        assert (await _run(started, fake), fake.sent(), await _successors(context.database)) == (None, [], [])
        assert (await _rows(context.database, student), await _sync(context.database)) == (before, None)

    assert successors == ([] if stored is None else [(JobStatus.PENDING, stored)])


async def test_a_run_posts_an_issued_topups_credit_once_and_voids_no_entry(
    context: JobContext, fake: FakeSevdesk, student: uuid.UUID
):
    """BIL-33, M23: the job's refresh posts a top-up's credit at issue as the route's does - once, as the application
    named by the job's kind - and the next day's run posts nothing and leaves every entry as it was."""
    db = context.database
    async with db.session() as setup:
        account = PrepaidAccount(payer_party_id=student, opened_on=dt.date(2026, 1, 1))
        setup.add(account)
        await setup.flush()
        topup = Invoice(
            payer_party_id=student,
            state=InvoiceState.CREATED,
            kind=InvoiceKind.TOPUP,
            prepaid_account_id=account.id,
            sevdesk_contact_id="1",
            sevdesk_invoice_id="9001",
            invoice_date=dt.date(2026, 12, 10),
            delivery_from=dt.date(2026, 12, 10),
            head_text="Synthetic head",
            foot_text="Synthetic foot",
            total_cents=3000,
            principal_type="application",
            principal_id="operator",
        )
        adjustment = PrepaidEntry(
            prepaid_account_id=account.id,
            kind=PrepaidEntryKind.ADJUSTMENT,
            amount_cents=-500,
            effective_on=dt.date(2026, 12, 1),
            note="Synthetic correction",
            principal_type="application",
            principal_id="operator",
        )
        setup.add_all([topup, adjustment])
    issued = recorded_object("read-back-28") | {"id": "9001", "status": "200", "sumNet": "30", "sumGross": "30"}
    fake.on("GET", "/Invoice/9001", objects([issued]))
    fake.on("GET", "/Invoice/9001/getPositions", objects([]))

    for day in range(2):
        assert await _run(context, fake, now=NOW + dt.timedelta(days=day)) is None

    assert _read(fake, {"topup": topup.id}) == ["topup", "topup"]
    async with db.session(write=False) as session:
        entries = await session.execute(
            select(PrepaidEntry.kind, PrepaidEntry.amount_cents, PrepaidEntry.voided_at, PrepaidEntry.principal_id)
            .where(PrepaidEntry.prepaid_account_id == account.id)
            .order_by(PrepaidEntry.created_at)
        )
        assert [tuple(entry) for entry in entries] == [
            (PrepaidEntryKind.ADJUSTMENT, -500, None, "operator"),
            (PrepaidEntryKind.TOPUP, 3000, None, REFRESH_INVOICES),
        ]
