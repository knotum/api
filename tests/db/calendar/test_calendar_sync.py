"""The ``calendar.sync`` handler (calendar-categories spec, P0-11; decisions C, D, Q, R and V) on Postgres, against
Microsoft Graph behind ``FakeGraph``'s ``httpx.MockTransport``: which round it reads, which candidates it stores as
``calendar.tag_event`` jobs, and when it keeps the delta state - asserted on the requests the fake saw and on the rows.
The last sections run it through the jobs worker with the handlers ``HANDLERS`` registers.

Every value is synthetic; the ids, the tokens of the links, the address, the subject and the location are easy to find
in a log line or a ``last_error``, and the tests assert that none is.
"""

import asyncio
import json
import time
import uuid
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any

import httpx
import pytest
from sqlalchemy import delete, func, select, text, update

from app.core.db import Database
from app.core.db.models import Job, JobStatus, Mailbox
from app.core.logging import LogFormat, LoggingSettings, LogLevel, configure_logging
from app.integrations.alerts.client import post_alert
from app.integrations.config import IntegrationMode
from app.integrations.errors import (
    IdentityCheckError,
    IntegrationRejectedError,
    IntegrationUnavailableError,
    UnexpectedResponseError,
)
from app.integrations.graph.credential import TokenCache
from app.services.calendar import jobs
from app.services.calendar import sync as sync_module
from app.services.calendar.sync import UNUSABLE_EVENT_IDS, sync, window_expired
from app.services.calendar.tagging import tag_event
from app.services.jobs import queue
from app.services.jobs.handler import Handler, JobContext
from app.workers import jobs as worker
from tests.db.calendar.tagging_support import ALERT_URL, WRITTEN, add_mailbox, job_context, written
from tests.integrations.graph.fake_graph import (
    DEFAULT_CALENDAR_PATH,
    DELTA_LINK,
    DELTA_PATH,
    DELTA_TOKEN,
    EVENT_ID,
    EVENTS_PATH,
    GRAPH_HOST,
    LOCATION,
    LOGIN_HOST,
    NEXT_LINK,
    ROW_MAILBOX,
    SKIP_TOKEN,
    SUBJECT,
    FakeGraph,
    collection,
    default_calendar,
    graph_event,
    removed,
)

pytestmark = pytest.mark.db

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
WINDOW = {"startDateTime": "2026-11-23T12:00:00Z", "endDateTime": "2027-11-30T12:00:00Z"}
NEW_TOKEN = "SyntheticDeltaTokenNextR8"
NEW_LINK = f"https://{GRAPH_HOST}{DELTA_PATH}?$deltatoken={NEW_TOKEN}"
CORRUPT_TOKEN = "SyntheticCorruptTokenK2"
CORRUPT_LINK = f"https://elsewhere.example.org{DELTA_PATH}?$deltatoken={CORRUPT_TOKEN}"
RECENT = NOW - timedelta(days=8)
"""The window start of a stored round that is continued: a round begun a day ago."""
ROUND_AT_MAX_AGE = NOW - jobs.SYNC_WINDOW_MAX_AGE - jobs.SYNC_WINDOW_BEFORE
"""The window start of a round begun exactly ``SYNC_WINDOW_MAX_AGE`` ago."""

UNTAGGED = EVENT_ID
TAGGED = "AAMkSyntheticSyncTagged=="
NO_RULE = "AAMkSyntheticSyncNoRule=="
NO_CATEGORIES = "AAMkSyntheticSyncNoCategories=="
NO_SUBJECT = "AAMkSyntheticSyncNoSubject=="
MASTER_A = "AAMkSyntheticSyncMasterA=="
MASTER_B = "AAMkSyntheticSyncMasterB=="
OCCURRENCE_IDS = ("AAMkSyntheticSyncOccurrenceA1==", "AAMkSyntheticSyncOccurrenceA2==", "AAMkSyntheticSyncExceptionA==")
STAFF_MEETING = "Synthetic staff meeting"

PRIVATE = (
    UNTAGGED,
    TAGGED,
    NO_RULE,
    NO_CATEGORIES,
    NO_SUBJECT,
    MASTER_A,
    MASTER_B,
    *OCCURRENCE_IDS,
    ROW_MAILBOX,
    SUBJECT,
    LOCATION,
    STAFF_MEETING,
    DELTA_TOKEN,
    SKIP_TOKEN,
    NEW_TOKEN,
    CORRUPT_TOKEN,
    "elsewhere.example.org",
)
"""What no log line or ``last_error`` may hold."""

# The requests of a run, by name (`requests`); a delta read that continues a round is named by its URL.
TOKEN, IDENTITY, NEW = "token", "identity", "new round"


def occurrence(event_id: str, master_id: str | None, type_: str = "occurrence") -> dict[str, Any]:
    """An occurrence or an exception as the delta may return it: few properties, maybe no master."""
    item: dict[str, Any] = {"@odata.type": "#microsoft.graph.event", "id": event_id, "type": type_}
    if master_id is not None:
        item["seriesMasterId"] = master_id
    return item


ROUND = [
    graph_event(id=UNTAGGED),
    graph_event(id=TAGGED, categories=["Discord"]),
    graph_event(id=NO_RULE, subject=STAFF_MEETING),
    graph_event(id=NO_CATEGORIES, categories=...),
    graph_event(id=NO_SUBJECT, subject=...),
    occurrence(OCCURRENCE_IDS[0], MASTER_A),
    occurrence(OCCURRENCE_IDS[1], MASTER_A),
    occurrence(OCCURRENCE_IDS[2], MASTER_A, "exception"),
    graph_event(id=MASTER_B, type="seriesMaster"),
    occurrence("AAMkSyntheticSyncOccurrenceB1==", MASTER_B),
    occurrence("AAMkSyntheticSyncOrphan==", None),
    removed("AAMkSyntheticSyncRemoved=="),
]
"""A round of every kind of item, with the candidates ``CANDIDATES``."""
CANDIDATES = {UNTAGGED, NO_CATEGORIES, NO_SUBJECT, MASTER_A, MASTER_B}


def handler(
    fake: FakeGraph,
    *,
    transport: httpx.MockTransport | None = None,
    tokens: TokenCache | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> Handler:
    """``sync`` on the fake's transport at ``NOW`` - what ``HANDLERS`` holds, with the tests' seams bound."""
    return partial(
        sync,
        transport=transport or fake.transport,
        tokens=tokens or TokenCache(),
        sleep=fake.sleep,
        clock=clock,
        now=lambda: NOW,
    )


def before_delta(fake: FakeGraph, action: Callable[[], Awaitable[None]]) -> httpx.MockTransport:
    """The fake's transport, running ``action`` - while the handler waits for Graph - before each delta read."""

    async def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == DELTA_PATH:
            await action()
        return fake(request)

    return httpx.MockTransport(handle)


def requests(fake: FakeGraph) -> list[str]:
    named = []
    for request in fake.requests:
        if request.url.host == LOGIN_HOST:
            named.append(TOKEN)
        elif request.url.path == DEFAULT_CALENDAR_PATH:
            named.append(IDENTITY)
        elif request.url.path == DELTA_PATH and "startDateTime" in request.url.params:
            assert dict(request.url.params) == WINDOW
            named.append(NEW)
        elif request.url.path == DELTA_PATH:
            named.append(str(request.url))
        else:
            named.append(f"{request.method} {request.url.path}")
    return named


def payload(mailbox_id: uuid.UUID) -> dict[str, Any]:
    return jobs.mailbox_job(mailbox_id).payload


async def set_state(
    db: Database, mailbox_id: uuid.UUID, link: str | None = DELTA_LINK, window_start: datetime | None = RECENT
) -> datetime:
    """Store a round's delta state as an earlier run left it; returns its ``synced_at``."""
    synced_at = NOW - timedelta(days=60)
    async with db.session() as session:
        await session.execute(
            update(Mailbox)
            .where(Mailbox.id == mailbox_id)
            .values(delta_link=link, delta_window_start=window_start, synced_at=synced_at)
        )
    return synced_at


async def state(db: Database, mailbox_id: uuid.UUID) -> tuple[str | None, datetime | None, datetime | None]:
    async with db.session(write=False) as session:
        mailbox = await session.get(Mailbox, mailbox_id)
        assert mailbox is not None
        return mailbox.delta_link, mailbox.delta_window_start, mailbox.synced_at


async def tag_jobs(db: Database) -> list[Job]:
    async with db.session(write=False) as session:
        return list(await session.scalars(select(Job).where(Job.kind == jobs.TAG_EVENT)))


async def candidates(db: Database, mailbox_id: uuid.UUID) -> set[str]:
    """The event ids of the pending ``calendar.tag_event`` jobs, each asserted due and keyed as ``event_job``."""
    found = await tag_jobs(db)
    for job in found:
        assert job.status is JobStatus.PENDING
        assert job.payload["mailbox_id"] == str(mailbox_id)
        assert job.dedupe_key == jobs.event_job(mailbox_id, job.payload["event_id"]).dedupe_key
    assert len({job.payload["event_id"] for job in found}) == len(found)
    return {job.payload["event_id"] for job in found}


async def db_now(db: Database) -> datetime:
    async with db.session(write=False) as session:
        return (await session.execute(select(func.now()))).scalar_one()


# --- decision Q: the first round and the next ---


async def test_a_first_round_asks_for_the_window_and_stores_one_job_per_candidate_and_the_delta_state(
    tagging: JobContext, fake: FakeGraph
):
    fake.on("GET", DELTA_PATH, collection(ROUND, delta_link=NEW_LINK))
    mailbox_id = await add_mailbox(tagging.database)

    before = await db_now(tagging.database)
    assert await handler(fake)(tagging, payload(mailbox_id)) is None
    after = await db_now(tagging.database)

    assert requests(fake) == [TOKEN, IDENTITY, NEW]
    assert await candidates(tagging.database, mailbox_id) == CANDIDATES
    for job in await tag_jobs(tagging.database):
        # Decision D: debounced as a notification's job, never due at once.
        assert before + jobs.TAG_DELAY <= job.available_at <= after + jobs.TAG_DELAY
    link, window_start, synced_at = await state(tagging.database, mailbox_id)
    assert (link, window_start) == (NEW_LINK, NOW - timedelta(days=7))
    assert synced_at is not None and before <= synced_at <= after


async def test_the_pages_of_a_round_are_one_round(tagging: JobContext, fake: FakeGraph):
    fake.on(
        "GET",
        DELTA_PATH,
        collection(ROUND[:6], next_link=NEXT_LINK),
        collection(ROUND[6:], delta_link=NEW_LINK),
    )
    mailbox_id = await add_mailbox(tagging.database)

    await handler(fake)(tagging, payload(mailbox_id))

    assert requests(fake) == [TOKEN, IDENTITY, NEW, NEXT_LINK]
    assert await candidates(tagging.database, mailbox_id) == CANDIDATES
    assert (await state(tagging.database, mailbox_id))[0] == NEW_LINK


async def test_a_second_round_sends_exactly_the_stored_link_and_keeps_its_window(tagging: JobContext, fake: FakeGraph):
    fake.on("GET", DELTA_PATH, collection([graph_event()], delta_link=NEW_LINK))
    mailbox_id = await add_mailbox(tagging.database)
    earlier = await set_state(tagging.database, mailbox_id)

    await handler(fake)(tagging, payload(mailbox_id))

    assert requests(fake) == [TOKEN, IDENTITY, DELTA_LINK]
    assert await candidates(tagging.database, mailbox_id) == {UNTAGGED}
    link, window_start, synced_at = await state(tagging.database, mailbox_id)
    assert (link, window_start) == (NEW_LINK, RECENT)
    assert synced_at is not None and synced_at > earlier


@pytest.mark.parametrize(
    ("link", "window_start", "new"),
    [
        (None, RECENT, True),
        (DELTA_LINK, None, True),
        (DELTA_LINK, ROUND_AT_MAX_AGE - timedelta(seconds=1), True),
        (DELTA_LINK, ROUND_AT_MAX_AGE, False),
        (DELTA_LINK, ROUND_AT_MAX_AGE + timedelta(hours=1), False),
    ],
    ids=["no-link", "no-window", "round-past-max-age", "round-at-max-age", "round-within-max-age"],
)
async def test_a_round_is_new_without_a_link_or_once_it_began_more_than_the_max_age_ago(
    tagging: JobContext, fake: FakeGraph, link: str | None, window_start: datetime | None, new: bool
):
    fake.on("GET", DELTA_PATH, collection([], delta_link=NEW_LINK))
    mailbox_id = await add_mailbox(tagging.database)
    await set_state(tagging.database, mailbox_id, link, window_start)

    await handler(fake)(tagging, payload(mailbox_id))

    assert requests(fake) == [TOKEN, IDENTITY, NEW if new else DELTA_LINK]
    stored_link, stored_window, _ = await state(tagging.database, mailbox_id)
    assert (stored_link, stored_window) == (NEW_LINK, NOW - timedelta(days=7) if new else window_start)


def test_the_round_s_age_is_counted_from_its_beginning_and_compared_strictly():
    """The stored window start lies ``SYNC_WINDOW_BEFORE`` before the round's beginning."""
    assert ROUND_AT_MAX_AGE == NOW - timedelta(days=37)
    assert window_expired(None, NOW)
    assert not window_expired(ROUND_AT_MAX_AGE, NOW)
    assert window_expired(ROUND_AT_MAX_AGE - timedelta(microseconds=1), NOW)


@pytest.mark.parametrize(
    "expired",
    [
        httpx.Response(410),
        httpx.Response(400, json={"error": {"code": "syncStateNotFound", "message": DELTA_TOKEN}}),
    ],
    ids=["410", "sync-state-not-found"],
)
async def test_an_expired_round_starts_one_new_round_in_a_block_of_its_own(
    tagging: JobContext, fake: FakeGraph, expired: httpx.Response
):
    fake.on("GET", DELTA_PATH, expired, collection(ROUND, delta_link=NEW_LINK))
    mailbox_id = await add_mailbox(tagging.database)
    await set_state(tagging.database, mailbox_id)

    await handler(fake)(tagging, payload(mailbox_id))

    assert requests(fake) == [TOKEN, IDENTITY, DELTA_LINK, IDENTITY, NEW]
    assert await candidates(tagging.database, mailbox_id) == CANDIDATES
    assert (await state(tagging.database, mailbox_id))[:2] == (NEW_LINK, NOW - timedelta(days=7))


async def test_an_expired_round_on_a_later_page_starts_a_new_round_without_its_first_page(
    tagging: JobContext, fake: FakeGraph
):
    fake.on(
        "GET",
        DELTA_PATH,
        collection([graph_event(id=TAGGED)], next_link=NEXT_LINK),
        httpx.Response(410),
        collection([graph_event()], delta_link=NEW_LINK),
    )
    mailbox_id = await add_mailbox(tagging.database)
    await set_state(tagging.database, mailbox_id)

    await handler(fake)(tagging, payload(mailbox_id))

    assert requests(fake) == [TOKEN, IDENTITY, DELTA_LINK, NEXT_LINK, IDENTITY, NEW]
    assert await candidates(tagging.database, mailbox_id) == {UNTAGGED}


async def test_a_corrupt_stored_link_is_never_sent_and_a_new_round_begins(tagging: JobContext, fake: FakeGraph):
    fake.on("GET", DELTA_PATH, collection(ROUND, delta_link=NEW_LINK))
    mailbox_id = await add_mailbox(tagging.database)
    await set_state(tagging.database, mailbox_id, CORRUPT_LINK)

    await handler(fake)(tagging, payload(mailbox_id))

    assert requests(fake) == [TOKEN, IDENTITY, IDENTITY, NEW]
    assert all(CORRUPT_TOKEN not in str(request.url) for request in fake.requests)
    assert await candidates(tagging.database, mailbox_id) == CANDIDATES
    assert (await state(tagging.database, mailbox_id))[:2] == (NEW_LINK, NOW - timedelta(days=7))


async def test_a_new_round_that_fails_after_the_fallback_fails_the_attempt_and_keeps_the_old_link(
    tagging: JobContext, fake: FakeGraph
):
    fake.on("GET", DELTA_PATH, httpx.Response(410), httpx.Response(500))
    mailbox_id = await add_mailbox(tagging.database)
    earlier = await set_state(tagging.database, mailbox_id)

    with pytest.raises(IntegrationUnavailableError):
        await handler(fake)(tagging, payload(mailbox_id))

    assert requests(fake) == [TOKEN, IDENTITY, DELTA_LINK, IDENTITY, NEW]
    assert await tag_jobs(tagging.database) == []
    assert await state(tagging.database, mailbox_id) == (DELTA_LINK, RECENT, earlier)


async def test_a_failed_identity_check_is_no_reason_for_a_new_round(tagging: JobContext, fake: FakeGraph):
    fake.on("GET", DEFAULT_CALENDAR_PATH, default_calendar("someone-else@example.org"))
    mailbox_id = await add_mailbox(tagging.database)
    earlier = await set_state(tagging.database, mailbox_id)

    with pytest.raises(IdentityCheckError):
        await handler(fake)(tagging, payload(mailbox_id))

    assert requests(fake) == [TOKEN, IDENTITY]
    assert await state(tagging.database, mailbox_id) == (DELTA_LINK, RECENT, earlier)


# --- a round that fails stores nothing ---


@pytest.mark.parametrize(
    ("answers", "error", "sent"),
    [
        (
            (collection(ROUND, next_link=NEXT_LINK), httpx.Response(500)),
            IntegrationUnavailableError,
            [TOKEN, IDENTITY, DELTA_LINK, NEXT_LINK],
        ),
        (
            (collection([{"id": UNTAGGED, "type": "synthetic"}], delta_link=NEW_LINK),),
            UnexpectedResponseError,
            [TOKEN, IDENTITY, DELTA_LINK],
        ),
        ((httpx.Response(200, text="synthetic, not JSON"),), UnexpectedResponseError, [TOKEN, IDENTITY, DELTA_LINK]),
        ((collection(ROUND),), UnexpectedResponseError, [TOKEN, IDENTITY, DELTA_LINK]),
    ],
    ids=["500-on-page-2", "unexpected-item", "unexpected-body", "no-delta-link"],
)
async def test_a_failing_round_stores_no_job_keeps_the_previous_link_and_starts_no_new_round(
    tagging: JobContext,
    fake: FakeGraph,
    answers: Sequence[httpx.Response],
    error: type[Exception],
    sent: list[str],
):
    fake.on("GET", DELTA_PATH, *answers)
    mailbox_id = await add_mailbox(tagging.database)
    earlier = await set_state(tagging.database, mailbox_id)

    with pytest.raises(error):
        await handler(fake)(tagging, payload(mailbox_id))

    assert requests(fake) == sent
    assert await tag_jobs(tagging.database) == []
    assert await state(tagging.database, mailbox_id) == (DELTA_LINK, RECENT, earlier)


# --- the candidates ---


async def test_a_mailbox_s_own_rules_decide_which_items_are_candidates(tagging: JobContext, fake: FakeGraph):
    fake.on("GET", DELTA_PATH, collection(ROUND, delta_link=NEW_LINK))
    mailbox_id = await add_mailbox(tagging.database, rules=[{"title": "synthetic staff *", "category": "Discord"}])

    await handler(fake)(tagging, payload(mailbox_id))

    # The master of an occurrence is a candidate whatever its own item shows: the tagging reads it.
    assert await candidates(tagging.database, mailbox_id) == {NO_RULE, NO_CATEGORIES, NO_SUBJECT, MASTER_A, MASTER_B}


@pytest.mark.parametrize(
    "item",
    [
        graph_event(categories=...),
        graph_event(subject=...),
        graph_event(subject=None),
        graph_event(location=...),
        graph_event(isOnlineMeeting=...),
        graph_event(onlineMeetingProvider=...),
        graph_event(categories=..., subject=STAFF_MEETING),
        graph_event(subject=STAFF_MEETING, location=...),
        graph_event(subject=STAFF_MEETING, onlineMeetingProvider=None),
        graph_event(type="seriesMaster", subject=STAFF_MEETING, isOnlineMeeting=...),
    ],
    ids=[
        "no-categories",
        "no-subject",
        "null-subject",
        "no-location",
        "no-online-flag",
        "no-provider",
        "no-categories-no-rule",
        "no-location-no-rule",
        "null-provider-no-rule",
        "master-no-online-flag-no-rule",
    ],
)
async def test_an_item_whose_rule_inputs_graph_did_not_say_stays_a_candidate(
    tagging: JobContext, fake: FakeGraph, item: dict[str, Any]
):
    """The sync never drops an event the tagging would write: it decides on its own, strict read."""
    fake.on("GET", DELTA_PATH, collection([item], delta_link=NEW_LINK))
    mailbox_id = await add_mailbox(tagging.database, rules=[{"title": "* mit *", "teams": True, "category": "Teams"}])

    await handler(fake)(tagging, payload(mailbox_id))

    assert await candidates(tagging.database, mailbox_id) == {UNTAGGED}


@pytest.mark.parametrize(
    "item",
    [
        graph_event(categories=["Abgesagt"]),
        graph_event(categories=["Discord"], subject=...),
        graph_event(type="seriesMaster", categories=["Teams"], location=...),
        graph_event(subject=STAFF_MEETING),
        graph_event(type="seriesMaster", subject=STAFF_MEETING),
        graph_event(isOnlineMeeting=False, onlineMeetingProvider="unknown"),
        occurrence(UNTAGGED, None),
        occurrence(UNTAGGED, None, "exception"),
        removed(),
    ],
    ids=[
        "tagged",
        "tagged-no-subject",
        "tagged-master",
        "no-rule",
        "master-no-rule",
        "rule-condition-fails",
        "occurrence-without-master",
        "exception-without-master",
        "removed",
    ],
)
async def test_an_item_that_shows_it_cannot_be_tagged_is_no_candidate(
    tagging: JobContext, fake: FakeGraph, item: dict[str, Any]
):
    fake.on("GET", DELTA_PATH, collection([item], delta_link=NEW_LINK))
    mailbox_id = await add_mailbox(tagging.database, rules=[{"title": "* mit *", "teams": True, "category": "Teams"}])

    await handler(fake)(tagging, payload(mailbox_id))

    assert await candidates(tagging.database, mailbox_id) == set()
    assert (await state(tagging.database, mailbox_id))[0] == NEW_LINK


NOT_TEAMS: dict[str, Any] = {"isOnlineMeeting": False, "onlineMeetingProvider": "unknown"}


def _location(display_name: str) -> dict[str, str]:
    """A location as Graph sends it."""
    return {"displayName": display_name, "locationType": "default"}


@pytest.mark.parametrize(
    ("item", "candidate"),
    [
        (graph_event(), True),
        (graph_event(location=_location("+49 30 23125"), **NOT_TEAMS), True),
        (graph_event(location=_location("https://discord.gg/abc123"), **NOT_TEAMS), True),
        (graph_event(location=..., **NOT_TEAMS), True),
        (graph_event(location=None, **NOT_TEAMS), True),
        (graph_event(**NOT_TEAMS), False),
        (graph_event(location=_location(""), **NOT_TEAMS), False),
    ],
    ids=[
        "teams",
        "phone",
        "discord",
        "location-not-said",
        "null-location-not-said",
        "other-location",
        "empty-location",
    ],
)
async def test_the_default_rules_preselect_by_the_location_too(
    tagging: JobContext, fake: FakeGraph, item: dict[str, Any], candidate: bool
):
    fake.on("GET", DELTA_PATH, collection([item], delta_link=NEW_LINK))
    mailbox_id = await add_mailbox(tagging.database)

    await handler(fake)(tagging, payload(mailbox_id))

    assert await candidates(tagging.database, mailbox_id) == ({UNTAGGED} if candidate else set())


async def test_stored_rules_that_no_longer_pass_fail_the_job_before_any_graph_request(
    tagging: JobContext, fake: FakeGraph
):
    mailbox_id = await add_mailbox(tagging.database, rules=[{"title": "* mit *", "category": "Abgesagt"}])

    with pytest.raises(ValueError):
        await handler(fake)(tagging, payload(mailbox_id))

    assert fake.requests == []
    assert await state(tagging.database, mailbox_id) == (None, None, None)


async def test_many_candidates_are_stored_chunk_by_chunk_in_the_one_transaction(
    tagging: JobContext, fake: FakeGraph, monkeypatch
):
    monkeypatch.setattr(sync_module, "ENQUEUE_CHUNK", 2)
    fake.on("GET", DELTA_PATH, collection(ROUND, delta_link=NEW_LINK))
    mailbox_id = await add_mailbox(tagging.database)

    await handler(fake)(tagging, payload(mailbox_id))

    assert await candidates(tagging.database, mailbox_id) == CANDIDATES


# --- repeating ---


async def test_the_same_round_twice_leaves_one_pending_job_per_event(tagging: JobContext, fake: FakeGraph):
    fake.on("GET", DELTA_PATH, collection(ROUND, delta_link=NEW_LINK))
    mailbox_id = await add_mailbox(tagging.database)
    sync_ = handler(fake, tokens=TokenCache())

    await sync_(tagging, payload(mailbox_id))
    await sync_(tagging, payload(mailbox_id))

    assert requests(fake) == [TOKEN, IDENTITY, NEW, IDENTITY, NEW_LINK]
    assert await candidates(tagging.database, mailbox_id) == CANDIDATES
    assert len(await tag_jobs(tagging.database)) == len(CANDIDATES)


# --- the mailbox ---


async def test_an_inactive_mailbox_reaches_no_graph_and_its_state_is_left_as_it_is(
    tagging: JobContext, fake: FakeGraph
):
    mailbox_id = await add_mailbox(tagging.database, active=False)
    earlier = await set_state(tagging.database, mailbox_id)

    assert await handler(fake)(tagging, payload(mailbox_id)) is None

    assert fake.requests == []
    assert await tag_jobs(tagging.database) == []
    assert await state(tagging.database, mailbox_id) == (DELTA_LINK, RECENT, earlier)


async def test_a_mailbox_that_is_gone_reaches_no_graph(tagging: JobContext, fake: FakeGraph):
    assert await handler(fake)(tagging, payload(uuid.uuid4())) is None

    assert fake.requests == []
    assert await tag_jobs(tagging.database) == []


@pytest.mark.parametrize("change", ["switched-off", "removed"])
async def test_a_mailbox_switched_off_while_the_round_is_read_stores_nothing(
    tagging: JobContext, fake: FakeGraph, change: str
):
    fake.on("GET", DELTA_PATH, collection(ROUND, delta_link=NEW_LINK))
    db = tagging.database
    mailbox_id = await add_mailbox(db)

    async def switch_off() -> None:
        async with db.session() as session:
            if change == "switched-off":
                await session.execute(update(Mailbox).where(Mailbox.id == mailbox_id).values(active=False))
            else:
                await session.execute(delete(Mailbox).where(Mailbox.id == mailbox_id))

    assert await handler(fake, transport=before_delta(fake, switch_off))(tagging, payload(mailbox_id)) is None

    assert requests(fake) == [TOKEN, IDENTITY, NEW]
    assert await tag_jobs(db) == []
    async with db.session(write=False) as session:
        mailbox = await session.get(Mailbox, mailbox_id)
    assert mailbox is None or (mailbox.delta_link, mailbox.delta_window_start, mailbox.synced_at) == (None, None, None)


async def test_no_transaction_is_open_while_graph_is_read(tagging: JobContext, fake: FakeGraph):
    """Observed in Postgres while the delta read waits: no other connection of the test database is inside a
    transaction - the handler's read of the row is closed, its write not begun."""
    fake.on("GET", DELTA_PATH, httpx.Response(410), collection(ROUND, delta_link=NEW_LINK))
    db = tagging.database
    mailbox_id = await add_mailbox(db)
    await set_state(db, mailbox_id)
    seen: list[int] = []

    async def count_open_transactions() -> None:
        async with db.engine.connect() as connection:
            open_ = await connection.scalar(
                text(
                    "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                    "AND pid <> pg_backend_pid() AND xact_start IS NOT NULL"
                )
            )
            seen.append(open_ or 0)

    await handler(fake, transport=before_delta(fake, count_open_transactions))(tagging, payload(mailbox_id))

    assert seen == [0, 0]
    assert await candidates(db, mailbox_id) == CANDIDATES


# --- decision V: dry_run ---


async def test_in_dry_run_the_jobs_are_stored_without_delta_state_and_the_next_live_run_is_a_new_round(
    db, graph_credential, tagging: JobContext, fake: FakeGraph
):
    fake.on("GET", DELTA_PATH, collection(ROUND, delta_link=NEW_LINK))
    mailbox_id = await add_mailbox(db)
    preview = job_context(db, graph_credential, mode=IntegrationMode.DRY_RUN)
    sync_ = handler(fake, tokens=TokenCache())

    await sync_(preview, payload(mailbox_id))

    assert requests(fake) == [TOKEN, IDENTITY, NEW]
    assert await candidates(db, mailbox_id) == CANDIDATES
    assert await state(db, mailbox_id) == (None, None, None)

    await sync_(tagging, payload(mailbox_id))

    assert requests(fake) == [TOKEN, IDENTITY, NEW, IDENTITY, NEW]
    assert (await state(db, mailbox_id))[:2] == (NEW_LINK, NOW - timedelta(days=7))


async def test_in_dry_run_a_continued_round_keeps_the_stored_state(
    db, graph_credential, tagging: JobContext, fake: FakeGraph
):
    fake.on("GET", DELTA_PATH, collection(ROUND, delta_link=NEW_LINK))
    mailbox_id = await add_mailbox(db)
    earlier = await set_state(db, mailbox_id)

    await handler(fake)(job_context(db, graph_credential, mode=IntegrationMode.DRY_RUN), payload(mailbox_id))

    assert requests(fake) == [TOKEN, IDENTITY, DELTA_LINK]
    assert await candidates(db, mailbox_id) == CANDIDATES
    assert await state(db, mailbox_id) == (DELTA_LINK, RECENT, earlier)


# --- logs ---


async def test_one_line_per_run_names_the_mailbox_by_its_id_and_counts_never_an_id_a_link_or_content(
    tagging: JobContext, fake: FakeGraph, restore_logging, capsys, caplog
):
    configure_logging(LoggingSettings(level=LogLevel.DEBUG, format=LogFormat.JSON))
    capsys.readouterr()
    fake.on(
        "GET",
        DELTA_PATH,
        httpx.Response(400, json={"error": {"code": "syncStateNotFound", "message": DELTA_TOKEN}}),
        collection(ROUND[:6], next_link=NEXT_LINK),
        collection(ROUND[6:], delta_link=NEW_LINK),
    )
    mailbox_id = await add_mailbox(tagging.database)
    await set_state(tagging.database, mailbox_id)

    await handler(fake)(tagging, payload(mailbox_id))
    await handler(fake)(tagging, payload(uuid.uuid4()))

    output = capsys.readouterr().out
    lines = [json.loads(line) for line in output.splitlines()]
    (synced,) = [line for line in lines if line["event"] == "calendar_synced"]
    expected = {
        "kind": jobs.SYNC,
        "mailbox_id": str(mailbox_id),
        "new_round": True,
        "reason": "delta_expired",
        "items": len(ROUND) - 1,
        "candidates": len(CANDIDATES),
        "unusable_ids": 0,
        "orphan_occurrences": 1,
        "delta_state": "stored",
    }
    assert {key: synced.get(key) for key in expected} == expected
    (skipped,) = [line for line in lines if line["event"] == "calendar_sync_skipped"]
    assert (skipped["kind"], skipped["reason"]) == (jobs.SYNC, "mailbox_missing")
    for text_ in (output, caplog.text):
        for private in PRIVATE:
            assert private not in text_


# --- decision D: the sync's jobs are debounced as a notification's ---


async def test_a_sync_never_makes_a_pending_debounced_job_due_earlier(tagging: JobContext, fake: FakeGraph):
    """A notification's job waits for the event to be quiet: a sync that names the same event must not pull it
    forward, or the tagging could read an event its booking tool is still completing."""
    fake.on("GET", DELTA_PATH, collection([graph_event()], delta_link=NEW_LINK))
    db = tagging.database
    mailbox_id = await add_mailbox(db)
    async with db.session() as session:
        await queue.enqueue_many(
            session,
            jobs.TAG_EVENT,
            [jobs.event_job(mailbox_id, UNTAGGED)],
            delay=timedelta(seconds=50),
            max_delay=jobs.TAG_MAX_DELAY,
        )
    (pending,) = await tag_jobs(db)

    await handler(fake)(tagging, payload(mailbox_id))

    (job,) = await tag_jobs(db)
    assert (job.id, job.status) == (pending.id, JobStatus.PENDING)
    assert job.available_at >= pending.available_at


# --- ids the tagging cannot send ---


BAD_IDS = ["AAMkSynthetic\x00Nul==", "AAMkSynthetic\ud800Surrogate==", "A" * 4000, "", "AAMkSynthetic.Dot=="]
BAD_IDS_NAMES = ["nul", "lone-surrogate", "4000-characters", "empty", "dot"]


def escaped_collection(items: list[dict[str, Any]], delta_link: str) -> httpx.Response:
    """A delta page as JSON with every non-ASCII character escaped, so a lone surrogate reaches the client."""
    body = json.dumps({"value": items, "@odata.deltaLink": delta_link}).encode()
    return httpx.Response(200, content=body, headers={"Content-Type": "application/json"})


@pytest.mark.parametrize("bad", BAD_IDS, ids=BAD_IDS_NAMES)
@pytest.mark.parametrize("as_master", [False, True], ids=["single", "master-of-occurrence"])
async def test_an_id_the_tagging_cannot_send_is_counted_and_the_rest_of_the_round_is_stored(
    tagging: JobContext, fake: FakeGraph, restore_logging, capsys, caplog, bad: str, as_master: bool
):
    configure_logging(LoggingSettings(level=LogLevel.DEBUG, format=LogFormat.JSON))
    capsys.readouterr()
    item = occurrence(OCCURRENCE_IDS[0], bad) if as_master else graph_event(id=bad)
    fake.on("GET", DELTA_PATH, escaped_collection([graph_event(), item], NEW_LINK))
    mailbox_id = await add_mailbox(tagging.database)

    assert await handler(fake)(tagging, payload(mailbox_id)) == UNUSABLE_EVENT_IDS

    assert await candidates(tagging.database, mailbox_id) == {UNTAGGED}
    assert (await state(tagging.database, mailbox_id))[:2] == (NEW_LINK, NOW - timedelta(days=7))
    output = capsys.readouterr().out
    (synced,) = [json.loads(line) for line in output.splitlines() if '"calendar_synced"' in line]
    assert (synced["unusable_ids"], synced["candidates"]) == (1, 1)
    for text_ in (output, caplog.text):
        for private in (*PRIVATE, *([bad, json.dumps(bad)[1:-1]] if bad else [])):
            assert private not in text_


# --- the delta state is one pair, compared and set ---


async def test_a_run_overtaken_by_another_stores_its_jobs_but_no_state(tagging: JobContext, fake: FakeGraph):
    """The second run starts and stores while the first reads its round: the stored pair is the second's."""
    db = tagging.database
    mailbox_id = await add_mailbox(db)
    await set_state(db, mailbox_id)
    other_link = f"https://{GRAPH_HOST}{DELTA_PATH}?$deltatoken=SyntheticDeltaTokenOtherQ4"
    other = FakeGraph()
    other.on("GET", DELTA_PATH, httpx.Response(410), collection([graph_event(id=MASTER_A)], delta_link=other_link))

    async def overtake() -> None:
        await handler(other)(tagging, payload(mailbox_id))

    fake.on("GET", DELTA_PATH, collection([graph_event()], delta_link=NEW_LINK))

    await handler(fake, transport=before_delta(fake, overtake))(tagging, payload(mailbox_id))

    assert requests(fake) == [TOKEN, IDENTITY, DELTA_LINK]
    assert requests(other) == [TOKEN, IDENTITY, DELTA_LINK, IDENTITY, NEW]
    assert await candidates(db, mailbox_id) == {UNTAGGED, MASTER_A}
    link, window_start, _ = await state(db, mailbox_id)
    assert (link, window_start) == (other_link, NOW - timedelta(days=7))


@pytest.mark.parametrize("stored", [True, False], ids=["continued-round", "new-round"])
async def test_state_cleared_while_a_round_is_read_leaves_no_link_without_its_window(
    tagging: JobContext, fake: FakeGraph, stored: bool
):
    db = tagging.database
    mailbox_id = await add_mailbox(db)
    if stored:
        await set_state(db, mailbox_id)

    async def clear_state() -> None:
        async with db.session() as session:
            await session.execute(
                update(Mailbox)
                .where(Mailbox.id == mailbox_id)
                .values(delta_link=None, delta_window_start=None, synced_at=None)
            )

    fake.on("GET", DELTA_PATH, collection([graph_event()], delta_link=NEW_LINK))

    await handler(fake, transport=before_delta(fake, clear_state))(tagging, payload(mailbox_id))

    assert await candidates(db, mailbox_id) == {UNTAGGED}
    link, window_start, _ = await state(db, mailbox_id)
    # A continued round's link belongs to the cleared window: it is not stored. A new round brings its own.
    assert (link, window_start) == ((None, None) if stored else (NEW_LINK, NOW - timedelta(days=7)))


async def test_the_state_written_is_its_own_mailbox_s_only(tagging: JobContext, fake: FakeGraph):
    db = tagging.database
    mailbox_id = await add_mailbox(db)
    other_id = await add_mailbox(db, address="synthetic-other-row@example.org")
    earlier = await set_state(db, other_id)
    fake.on("GET", DELTA_PATH, collection([graph_event()], delta_link=NEW_LINK))

    await handler(fake)(tagging, payload(mailbox_id))

    assert (await state(db, mailbox_id))[0] == NEW_LINK
    assert await state(db, other_id) == (DELTA_LINK, RECENT, earlier)


async def test_the_final_transaction_waits_for_the_row_lock_and_then_sees_the_mailbox_off(tagging: JobContext):
    """A mailbox route holds the row and switches it off; the store waits for it, then stores nothing."""
    db = tagging.database
    mailbox_id = await add_mailbox(db)
    source = sync_module._Source(mailbox_id, ROW_MAILBOX, (), None, None)
    read = sync_module._Read(sync_module.DeltaRound((), NEW_LINK), NOW - timedelta(days=7), "no_link")
    async with db.session() as session:
        await session.get(Mailbox, mailbox_id, with_for_update=True)
        await session.execute(update(Mailbox).where(Mailbox.id == mailbox_id).values(active=False))
        store = asyncio.create_task(sync_module._store(tagging, source, [UNTAGGED], read, keep_state=True))
        await asyncio.sleep(0.3)
        assert not store.done()

    assert await store is None
    assert await tag_jobs(db) == []
    assert await state(db, mailbox_id) == (None, None, None)


async def test_the_candidates_go_in_in_key_order_across_chunks(tagging: JobContext, fake: FakeGraph, monkeypatch):
    monkeypatch.setattr(sync_module, "ENQUEUE_CHUNK", 2)
    keys: list[str] = []
    enqueue_many = queue.enqueue_many

    async def spy(session, kind, new_jobs, **options):
        new_jobs = list(new_jobs)
        keys.extend(str(job.dedupe_key) for job in new_jobs)
        await enqueue_many(session, kind, new_jobs, **options)

    monkeypatch.setattr(sync_module.queue, "enqueue_many", spy)
    items = [graph_event(id=f"AAMkSyntheticSyncOrder{number}==") for number in (5, 1, 9, 3, 7, 2, 8)]
    fake.on("GET", DELTA_PATH, collection(items, delta_link=NEW_LINK))
    mailbox_id = await add_mailbox(tagging.database)

    await handler(fake)(tagging, payload(mailbox_id))

    assert len(keys) == len(items)
    assert keys == sorted(keys)


# --- a continued round Graph answers with a 400 ---


@pytest.mark.parametrize("page", [1, 2], ids=["first-page", "later-page"])
async def test_a_continued_round_answered_400_starts_one_new_round(tagging: JobContext, fake: FakeGraph, page: int):
    rejected = httpx.Response(400, json={"error": {"code": "SyntheticUnknownCode", "message": DELTA_TOKEN}})
    first = [collection([graph_event(id=TAGGED)], next_link=NEXT_LINK)] if page == 2 else []
    fake.on("GET", DELTA_PATH, *first, rejected, collection(ROUND, delta_link=NEW_LINK))
    mailbox_id = await add_mailbox(tagging.database)
    await set_state(tagging.database, mailbox_id)

    await handler(fake)(tagging, payload(mailbox_id))

    continued = [DELTA_LINK, NEXT_LINK] if page == 2 else [DELTA_LINK]
    assert requests(fake) == [TOKEN, IDENTITY, *continued, IDENTITY, NEW]
    assert await candidates(tagging.database, mailbox_id) == CANDIDATES
    assert (await state(tagging.database, mailbox_id))[:2] == (NEW_LINK, NOW - timedelta(days=7))


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (httpx.Response(403), IntegrationRejectedError),
        (httpx.Response(404), IntegrationRejectedError),
        (httpx.Response(429), IntegrationUnavailableError),
        (httpx.Response(500), IntegrationUnavailableError),
        (httpx.Response(503), IntegrationUnavailableError),
    ],
    ids=["403", "404", "429", "500", "503"],
)
async def test_any_other_failure_of_a_continued_round_propagates_without_a_new_round(
    tagging: JobContext, fake: FakeGraph, answer: httpx.Response, error: type[Exception]
):
    fake.on("GET", DELTA_PATH, answer, collection(ROUND, delta_link=NEW_LINK))
    mailbox_id = await add_mailbox(tagging.database)
    earlier = await set_state(tagging.database, mailbox_id)

    with pytest.raises(error):
        await handler(fake)(tagging, payload(mailbox_id))

    assert requests(fake) == [TOKEN, IDENTITY, DELTA_LINK]
    assert await tag_jobs(tagging.database) == []
    assert await state(tagging.database, mailbox_id) == (DELTA_LINK, RECENT, earlier)


async def test_a_continued_round_past_its_deadline_propagates_without_a_new_round(tagging: JobContext, fake: FakeGraph):
    moment = [0.0]

    def first_page(request: httpx.Request) -> httpx.Response:
        moment[0] = 10_000.0  # the block's deadline passes while the first page is read
        return collection([graph_event()], next_link=NEXT_LINK)

    fake.on("GET", DELTA_PATH, first_page, collection(ROUND, delta_link=NEW_LINK))
    mailbox_id = await add_mailbox(tagging.database)
    earlier = await set_state(tagging.database, mailbox_id)

    with pytest.raises(IntegrationUnavailableError):
        await handler(fake, clock=lambda: moment[0])(tagging, payload(mailbox_id))

    assert requests(fake) == [TOKEN, IDENTITY, DELTA_LINK]
    assert await state(tagging.database, mailbox_id) == (DELTA_LINK, RECENT, earlier)


async def test_a_new_round_answered_400_propagates(tagging: JobContext, fake: FakeGraph):
    fake.on("GET", DELTA_PATH, httpx.Response(400), collection(ROUND, delta_link=NEW_LINK))
    mailbox_id = await add_mailbox(tagging.database)

    with pytest.raises(IntegrationRejectedError):
        await handler(fake)(tagging, payload(mailbox_id))

    assert requests(fake) == [TOKEN, IDENTITY, NEW]
    assert await tag_jobs(tagging.database) == []
    assert await state(tagging.database, mailbox_id) == (None, None, None)


# --- through the jobs worker ---


@pytest.fixture
def registered(monkeypatch, fake: FakeGraph) -> None:
    """The handlers ``HANDLERS`` holds for both kinds, on the fake's transport with one token cache for the test."""
    assert worker.HANDLERS[jobs.SYNC] is sync
    assert worker.HANDLERS[jobs.TAG_EVENT] is tag_event
    tokens = TokenCache()
    monkeypatch.setitem(worker.HANDLERS, jobs.SYNC, handler(fake, tokens=tokens))
    monkeypatch.setitem(
        worker.HANDLERS,
        jobs.TAG_EVENT,
        partial(tag_event, transport=fake.transport, tokens=tokens, sleep=fake.sleep),
    )


async def _store_sync(db: Database, mailbox_id: uuid.UUID) -> None:
    async with db.session() as session:
        await queue.enqueue_many(session, jobs.SYNC, [jobs.mailbox_job(mailbox_id)])


async def _make_due(db: Database) -> None:
    async with db.session() as session:
        await session.execute(update(Job).where(Job.status == JobStatus.PENDING).values(available_at=func.now()))


async def _all_jobs(db: Database) -> list[Job]:
    async with db.session(write=False) as session:
        return list(await session.scalars(select(Job).order_by(Job.created_at)))


async def test_a_stored_sync_job_ends_succeeded_and_draining_the_queue_tags_the_untagged_event(
    tagging: JobContext, fake: FakeGraph, registered
):
    """Sync to tag, end to end: the sync stores a job for the untagged lesson only, and its run writes the category."""
    tagged = graph_event(id=TAGGED, categories=["Discord"])
    fake.on("GET", DELTA_PATH, collection([graph_event(), tagged], delta_link=NEW_LINK))
    fake.on("PATCH", f"{EVENTS_PATH}/{EVENT_ID}", WRITTEN)
    mailbox_id = await add_mailbox(tagging.database)
    await _store_sync(tagging.database, mailbox_id)
    state_ = worker.WorkerState()

    before = await db_now(tagging.database)
    assert await worker.run_once(tagging, state_) is True
    sync_job, tag_job = await _all_jobs(tagging.database)
    assert tag_job.available_at >= before + jobs.TAG_DELAY
    assert await worker.run_once(tagging, state_) is False  # debounced: not due yet
    assert (sync_job.kind, sync_job.status, sync_job.attempts, sync_job.last_error) == (
        jobs.SYNC,
        JobStatus.SUCCEEDED,
        1,
        None,
    )
    assert (tag_job.kind, tag_job.status, tag_job.payload) == (
        jobs.TAG_EVENT,
        JobStatus.PENDING,
        jobs.event_job(mailbox_id, EVENT_ID).payload,
    )

    await _make_due(tagging.database)
    assert await worker.run_once(tagging, state_) is True
    assert await worker.run_once(tagging, state_) is False

    assert {job.status for job in await _all_jobs(tagging.database)} == {JobStatus.SUCCEEDED}
    assert written(fake) == [{"categories": ["Teams"]}]
    assert (await state(tagging.database, mailbox_id))[0] == NEW_LINK


async def test_a_failing_sync_attempt_stores_its_error_class_and_nothing_private(
    tagging: JobContext, fake: FakeGraph, registered, restore_logging, capsys
):
    configure_logging(LoggingSettings(level=LogLevel.DEBUG, format=LogFormat.JSON))
    capsys.readouterr()
    echoed = {"error": {"code": "syncStateNotFound", "message": f"{DELTA_TOKEN} {ROW_MAILBOX}"}}
    fake.on(
        "GET",
        DELTA_PATH,
        httpx.Response(400, json=echoed),
        httpx.Response(503, json={"error": {"code": "x", "message": f"{NEW_TOKEN} {SUBJECT} {UNTAGGED}"}}),
    )
    mailbox_id = await add_mailbox(tagging.database)
    earlier = await set_state(tagging.database, mailbox_id)
    await _store_sync(tagging.database, mailbox_id)

    assert await worker.run_once(tagging, worker.WorkerState()) is True

    (job,) = await _all_jobs(tagging.database)
    assert (job.status, job.attempts) == (JobStatus.PENDING, 1)
    assert job.last_error == "IntegrationUnavailableError 503"
    assert await state(tagging.database, mailbox_id) == (DELTA_LINK, RECENT, earlier)
    output = capsys.readouterr().out
    for private in PRIVATE:
        assert private not in output
        assert private not in job.last_error


async def test_a_round_with_an_unusable_id_succeeds_and_is_reported_once(
    db, graph_credential, tagging: JobContext, fake: FakeGraph, registered, monkeypatch, restore_logging, capsys
):
    configure_logging(LoggingSettings(level=LogLevel.DEBUG, format=LogFormat.JSON))
    capsys.readouterr()
    posts: list[httpx.Request] = []

    def webhook(request: httpx.Request) -> httpx.Response:
        posts.append(request)
        return httpx.Response(204)

    monkeypatch.setattr(worker, "post_alert", partial(post_alert, transport=httpx.MockTransport(webhook)))
    context = job_context(db, graph_credential, alert_url=ALERT_URL)
    bad = "AAMkSynthetic.Dot=="
    fake.on("GET", DELTA_PATH, collection([graph_event(), graph_event(id=bad)], delta_link=NEW_LINK))
    mailbox_id = await add_mailbox(db)
    await _store_sync(db, mailbox_id)

    assert await worker.run_once(context, worker.WorkerState()) is True

    sync_job, tag_job = await _all_jobs(db)
    assert (sync_job.status, sync_job.last_error) == (JobStatus.SUCCEEDED, None)
    assert tag_job.payload == jobs.event_job(mailbox_id, EVENT_ID).payload
    (post,) = posts
    alert = json.loads(post.content)["content"]
    assert alert == f"knotum API job reported: {jobs.SYNC} {sync_job.id} ({UNUSABLE_EVENT_IDS})"
    output = capsys.readouterr().out
    assert [json.loads(line)["event"] for line in output.splitlines()].count("job_reported") == 1
    for private in (*PRIVATE, bad):
        assert private not in output
        assert private not in alert
