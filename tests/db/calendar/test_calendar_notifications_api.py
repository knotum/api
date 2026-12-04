"""The routes Microsoft Graph calls (calendar-categories spec, P0-6; decisions D, L and X), on Postgres.

``now()`` stands still within the test's transaction, so every due time is asserted exactly; a notification that
came earlier is set up by moving the stored times back. Every id, address and ``clientState`` is synthetic.
"""

import json
import uuid
from collections.abc import AsyncIterator, Iterator
from datetime import timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db.models import Job, JobStatus, Mailbox
from app.core.logging import LogFormat, LoggingSettings, LogLevel, configure_logging
from app.services.calendar import jobs
from app.services.calendar.notifications import MAX_EVENT_ID_LENGTH, client_state_digest
from app.services.jobs import queue

pytestmark = pytest.mark.db

STATE = "synthetic-client-state"
EVENT = "AAMkSyntheticEventId=="


@pytest.fixture(autouse=True)
async def empty_queue(session: AsyncSession) -> AsyncIterator[None]:
    """A claim takes any due job: clear the rows other tests committed, inside the transaction that rolls back."""
    await session.execute(delete(Job))
    yield


async def _mailbox(
    session: AsyncSession, *, active: bool = True, state: str | None = STATE, address: str | None = None
) -> Mailbox:
    """A mailbox with a subscription whose ``clientState`` is ``state`` (``None``: no digest stored)."""
    mailbox = Mailbox(
        address=address or f"lessons.{uuid.uuid4().hex[:8]}@example.org",
        active=active,
        subscription_id=f"subscription-{uuid.uuid4()}",
        client_state_digest=None if state is None else client_state_digest(state),
    )
    session.add(mailbox)
    await session.flush()
    return mailbox


def _change(mailbox: Mailbox, event_id: Any = EVENT, **fields: Any) -> dict[str, Any]:
    return {
        "subscriptionId": mailbox.subscription_id,
        "clientState": STATE,
        "changeType": "updated",
        "resource": "Users/someone-else@example.org/Events/elsewhere",
        "resourceData": {"@odata.type": "#Microsoft.Graph.Event", "id": event_id},
        **fields,
    }


def _lifecycle(mailbox: Mailbox, event: str, **fields: Any) -> dict[str, Any]:
    return {"subscriptionId": mailbox.subscription_id, "clientState": STATE, "lifecycleEvent": event, **fields}


async def _notify(graph: AsyncClient, *notifications: Any, route: str = "/notifications") -> None:
    # Escaped to ASCII as Graph sends it: a lone surrogate travels as `\ud800`.
    body = json.dumps({"value": list(notifications)})
    response = await graph.post(route, content=body, headers={"content-type": "application/json"})
    assert response.status_code == 202, response.text
    assert response.content == b""


async def _jobs(session: AsyncSession) -> list[tuple[str, str | None, dict[str, Any]]]:
    rows = await session.execute(
        select(Job.kind, Job.dedupe_key, Job.payload).order_by(Job.kind, Job.dedupe_key, Job.status)
    )
    return [tuple(row) for row in rows]


def _tag(mailbox: Mailbox, event_id: str = EVENT) -> tuple[str, str, dict[str, Any]]:
    return jobs.TAG_EVENT, f"{mailbox.id}:{event_id}", {"mailbox_id": str(mailbox.id), "event_id": event_id}


def _mailbox_job(kind: str, mailbox: Mailbox) -> tuple[str, str, dict[str, Any]]:
    return kind, str(mailbox.id), {"mailbox_id": str(mailbox.id)}


async def _delays(session: AsyncSession) -> list[tuple[timedelta, timedelta]]:
    """Each job's due time after now and after it was first stored."""
    rows = await session.execute(
        select(Job.available_at - func.now(), Job.available_at - Job.created_at).order_by(Job.created_at)
    )
    return [tuple(row) for row in rows]


# --- attribution: what counts ---


async def test_a_change_notification_stores_one_debounced_tag_job(graph: AsyncClient, session: AsyncSession):
    mailbox = await _mailbox(session)

    await _notify(graph, _change(mailbox))

    assert await _jobs(session) == [_tag(mailbox)]
    assert await _delays(session) == [(jobs.TAG_DELAY, jobs.TAG_DELAY)]


@pytest.mark.parametrize(
    ("setup", "notification"),
    [
        ("unknown-subscription", {"subscriptionId": "subscription-unknown"}),
        # Postgres takes no NUL and asyncpg encodes no lone surrogate: either in the `IN` list would be a 500.
        ("nul-subscription", {"subscriptionId": "subscription\x00unknown"}),
        ("control-subscription", {"subscriptionId": "subscription\nunknown"}),
        ("surrogate-subscription", {"subscriptionId": "subscription\ud800unknown"}),
        ("wrong-state", {"clientState": "another-client-state"}),
        ("missing-state", {"clientState": None}),
        ("state-of-another-mailbox", {}),
        ("inactive", {}),
        ("no-digest", {}),
    ],
)
@pytest.mark.parametrize("route", ["/notifications", "/lifecycle"])
async def test_a_notification_that_cannot_be_attributed_stores_nothing_and_is_still_202(
    graph: AsyncClient, session: AsyncSession, setup: str, notification: dict[str, Any], route: str
):
    mailbox = await _mailbox(
        session,
        active=setup != "inactive",
        state={"no-digest": None, "state-of-another-mailbox": "the-other-state"}.get(setup, STATE),
    )
    body = _change(mailbox) if route == "/notifications" else _lifecycle(mailbox, "missed")
    body |= notification
    if body["clientState"] is None:
        del body["clientState"]

    await _notify(graph, body, route=route)

    assert await _jobs(session) == []


async def test_the_mailbox_comes_from_the_subscription_never_from_the_resource(
    graph: AsyncClient, session: AsyncSession
):
    mailbox, other = await _mailbox(session), await _mailbox(session)

    await _notify(graph, _change(mailbox, resource=f"Users/{other.address}/Events/{EVENT}"))

    assert await _jobs(session) == [_tag(mailbox)]


# --- bursts: decision D ---


async def test_fifty_notifications_for_one_event_in_one_request_store_one_job(
    graph: AsyncClient, session: AsyncSession
):
    mailbox = await _mailbox(session)

    await _notify(graph, *[_change(mailbox)] * 50)

    assert await _jobs(session) == [_tag(mailbox)]


async def test_fifty_requests_a_second_apart_store_one_job_due_after_the_last(
    graph: AsyncClient, session: AsyncSession
):
    """``now()`` stands still here, so each request is made a second after the one before by moving the stored times
    back a second: the due time moves with every request, to ``TAG_DELAY`` after the last one."""
    mailbox = await _mailbox(session)
    second = timedelta(seconds=1)

    for _ in range(50):
        await session.execute(
            update(Job).values(created_at=Job.created_at - second, available_at=Job.available_at - second)
        )
        await _notify(graph, _change(mailbox))
        assert await _delays(session) == [(jobs.TAG_DELAY, jobs.TAG_DELAY + (await _age(session)))]

    assert await _jobs(session) == [_tag(mailbox)]
    assert await _age(session) == 49 * second


async def _age(session: AsyncSession) -> timedelta:
    """How long ago the one job was first stored."""
    return (await session.execute(select(func.now() - Job.created_at))).scalar_one()


async def test_a_notification_while_the_job_runs_stores_exactly_one_more(graph: AsyncClient, session: AsyncSession):
    mailbox = await _mailbox(session)
    await _notify(graph, _change(mailbox))
    await session.execute(update(Job).values(available_at=func.now()))
    claimed = await queue.claim(session)
    assert claimed is not None and claimed.runnable

    for _ in range(3):
        await _notify(graph, _change(mailbox))

    statuses = await session.scalars(select(Job.status).order_by(Job.status))
    assert list(statuses) == [JobStatus.PENDING, JobStatus.RUNNING]
    assert await _jobs(session) == [_tag(mailbox)] * 2


async def test_the_debounce_never_pushes_a_job_past_the_max_delay_from_its_first_notification(
    graph: AsyncClient, session: AsyncSession
):
    mailbox = await _mailbox(session)
    await _notify(graph, _change(mailbox))
    earlier = jobs.TAG_MAX_DELAY - timedelta(seconds=5)
    await session.execute(
        update(Job).values(created_at=Job.created_at - earlier, available_at=Job.available_at - earlier)
    )

    for _ in range(3):
        await _notify(graph, _change(mailbox))

    assert await _delays(session) == [(timedelta(seconds=5), jobs.TAG_MAX_DELAY)]


# --- one request, many mailboxes and events ---


@pytest.mark.parametrize(
    "event_id",
    ["", "a\x00b", "a\ud800b", "a\nb", "x" * (MAX_EVENT_ID_LENGTH + 1), 42, None, ["list"]],
    ids=["empty", "nul", "surrogate", "newline", "too-long", "number", "null", "list"],
)
async def test_a_mixed_request_reads_once_writes_once_and_drops_only_the_bad_notification(
    graph: AsyncClient, session: AsyncSession, statements: list[str], event_id: Any
):
    first, second, inactive = await _mailbox(session), await _mailbox(session), await _mailbox(session, active=False)
    longest = "y" * MAX_EVENT_ID_LENGTH
    statements.clear()

    await _notify(
        graph,
        _change(first),
        _change(first, "AAMkSecondEvent=="),
        _change(second),
        _change(first, event_id),
        _change(first),
        _change(second, longest),
        _change(inactive),
        {"subscriptionId": first.subscription_id, "clientState": STATE},
        "not an object",
    )
    _assert_one_read_and_one_write(statements)

    assert sorted(await _jobs(session)) == sorted([
        _tag(first),
        _tag(first, "AAMkSecondEvent=="),
        _tag(second),
        _tag(second, longest),
    ])


def _assert_one_read_and_one_write(statements: list[str]) -> None:
    """The request read every subscription in one query and stored every job in one statement."""
    reads = [statement for statement in statements if statement.startswith("SELECT")]
    writes = [statement for statement in statements if statement.startswith("INSERT")]
    assert len(reads) == 1 and "FROM calendar.mailbox" in reads[0]
    assert len(writes) == 1 and writes[0].startswith("INSERT INTO system.job")


async def test_one_event_id_in_two_mailboxes_is_two_jobs(graph: AsyncClient, session: AsyncSession):
    first, second = await _mailbox(session), await _mailbox(session)

    await _notify(graph, _change(first), _change(second))

    assert sorted(await _jobs(session)) == sorted([_tag(first), _tag(second)])


async def test_a_request_without_an_attributable_notification_writes_nothing(
    graph: AsyncClient, session: AsyncSession, statements: list[str]
):
    statements.clear()

    await _notify(graph)
    await _notify(graph, {"clientState": STATE, "resourceData": {"id": EVENT}})

    assert [statement for statement in statements if statement.startswith(("SELECT", "INSERT"))] == []


# --- lifecycle notifications ---


@pytest.mark.parametrize(
    ("event", "kinds"),
    [
        ("reauthorizationRequired", [jobs.RENEW_SUBSCRIPTION]),
        ("subscriptionRemoved", [jobs.ENSURE_MAILBOX, jobs.SYNC]),
        ("missed", [jobs.SYNC]),
        ("someFutureEvent", []),
    ],
)
async def test_each_lifecycle_event_stores_the_jobs_of_the_design_table(
    graph: AsyncClient, session: AsyncSession, event: str, kinds: list[str]
):
    mailbox = await _mailbox(session)

    await _notify(graph, _lifecycle(mailbox, event), route="/lifecycle")

    assert await _jobs(session) == sorted(_mailbox_job(kind, mailbox) for kind in kinds)
    assert {delay for delay, _ in await _delays(session)} <= {timedelta(0)}


async def test_a_lifecycle_request_stores_all_its_jobs_in_one_statement(
    graph: AsyncClient, session: AsyncSession, statements: list[str]
):
    first, second = await _mailbox(session), await _mailbox(session)
    statements.clear()

    await _notify(
        graph,
        _lifecycle(first, "subscriptionRemoved"),
        _lifecycle(first, "missed"),
        _lifecycle(second, "reauthorizationRequired"),
        _lifecycle(second, "missed"),
        _lifecycle(second, "missed"),
        _change(second),
        route="/lifecycle",
    )
    _assert_one_read_and_one_write(statements)

    assert sorted(await _jobs(session)) == sorted([
        _mailbox_job(jobs.ENSURE_MAILBOX, first),
        _mailbox_job(jobs.SYNC, first),
        _mailbox_job(jobs.RENEW_SUBSCRIPTION, second),
        _mailbox_job(jobs.SYNC, second),
    ])


@pytest.mark.parametrize(
    ("event", "kind"),
    [("reauthorizationRequired", jobs.RENEW_SUBSCRIPTION), ("missed", jobs.SYNC), ("subscriptionRemoved", jobs.SYNC)],
)
async def test_a_lifecycle_event_pulls_a_pending_job_of_its_kind_forward_to_now(
    graph: AsyncClient, session: AsyncSession, event: str, kind: str
):
    """``calendar.ensure_mailbox`` leaves the next renewal pending days ahead: Graph's ask must not wait for it."""
    mailbox = await _mailbox(session)
    await queue.enqueue_many(session, kind, [jobs.mailbox_job(mailbox.id)], delay=timedelta(days=3))

    await _notify(graph, _lifecycle(mailbox, event), route="/lifecycle")

    due = await session.scalar(select(Job.available_at - func.now()).where(Job.kind == kind))
    assert due == timedelta(0)


async def test_a_lifecycle_event_leaves_a_pending_job_in_backoff_alone(graph: AsyncClient, session: AsyncSession):
    mailbox = await _mailbox(session)
    await queue.enqueue_many(session, jobs.RENEW_SUBSCRIPTION, [jobs.mailbox_job(mailbox.id)])
    claimed = await queue.claim(session)
    assert claimed is not None
    await queue.fail(session, claimed, error="Synthetic", retry_after=timedelta(minutes=30))

    await _notify(graph, _lifecycle(mailbox, "reauthorizationRequired"), route="/lifecycle")

    stored = await session.execute(select(Job.attempts, Job.available_at - func.now()))
    assert [tuple(row) for row in stored] == [(1, timedelta(minutes=30))]


async def test_a_change_notification_on_the_lifecycle_route_and_back_stores_nothing(
    graph: AsyncClient, session: AsyncSession
):
    mailbox = await _mailbox(session)

    await _notify(graph, _change(mailbox), route="/lifecycle")
    await _notify(graph, _lifecycle(mailbox, "missed"), route="/notifications")

    assert await _jobs(session) == []


# --- a failing write ---


async def _refuse_inserts(session: AsyncSession) -> None:
    """Every insert into ``system.job`` raises in the database, until the test's transaction rolls back."""
    await session.execute(
        text(
            "CREATE FUNCTION system.refuse_job() RETURNS trigger LANGUAGE plpgsql AS "
            "$$ BEGIN RAISE EXCEPTION 'synthetic refusal'; END $$"
        )
    )
    await session.execute(
        text("CREATE TRIGGER refuse_job BEFORE INSERT ON system.job FOR EACH ROW EXECUTE FUNCTION system.refuse_job()")
    )


@pytest.fixture
async def refusing_insert(session: AsyncSession) -> None:
    await _refuse_inserts(session)


@pytest.mark.parametrize(
    ("route", "notification"),
    [
        ("/notifications", lambda mailbox: _change(mailbox)),
        ("/lifecycle", lambda mailbox: _lifecycle(mailbox, "missed")),
    ],
)
async def test_a_failing_insert_answers_5xx(
    graph: AsyncClient, session: AsyncSession, refusing_insert: None, route: str, notification: Any
):
    mailbox = await _mailbox(session)

    response = await graph.post(route, json={"value": [notification(mailbox)]})

    assert response.status_code == 500
    assert response.json()["code"] == "internal_error"
    assert await _jobs(session) == []


# --- secrecy ---


@pytest.fixture
def restore_logging() -> Iterator[None]:
    yield
    configure_logging(LoggingSettings())


async def test_no_answer_or_log_line_holds_a_client_state_an_event_id_or_an_address(
    graph: AsyncClient, session: AsyncSession, restore_logging, capsys, caplog
):
    """Accepted, dropped, refused and failing requests: no answer and no log line repeats a ``clientState``, an
    event id, a subscription id or an address - only the validation answer echoes its token, by design."""
    configure_logging(LoggingSettings(level=LogLevel.DEBUG, format=LogFormat.JSON))
    capsys.readouterr()
    mailbox = await _mailbox(session, state="quokka-state", address="lessons.quokka@example.org")
    mailbox.subscription_id = "quokka-subscription"
    await session.flush()
    good = _change(mailbox, "quokka-event", clientState="quokka-state")
    requests = [
        ("/notifications", {"value": [good, {**good, "clientState": "quokka-wrong"}]}),
        ("/notifications", {"value": [{**good, "subscriptionId": "quokka-unknown"}, _change(mailbox, "quokka\x00")]}),
        ("/lifecycle", {"value": [_lifecycle(mailbox, "quokkaEvent", clientState="quokka-state")]}),
        ("/notifications?validationToken=quokka%0A", {"value": [good]}),
        ("/notifications?validationToken=" + "quokka" * 1000, {"value": [good]}),
    ]
    responses = [await graph.post(route, json=body) for route, body in requests]
    responses.append(await graph.post("/lifecycle", json={"value": [good] * 1001}))
    await _refuse_inserts(session)
    responses.append(await graph.post("/notifications", json={"value": [good]}))
    output = capsys.readouterr().out

    assert [response.status_code for response in responses] == [202, 202, 202, 422, 422, 422, 500]
    assert output.count("http_request") >= len(responses)
    assert "graph_notifications_dropped" in output
    for logged in (output, caplog.text, *(response.text for response in responses)):
        assert "quokka" not in logged.casefold()
