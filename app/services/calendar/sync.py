"""The ``calendar.sync`` job: read a lesson mailbox's ``calendarView/delta`` and store one ``calendar.tag_event`` job
per candidate (calendar-categories spec, "Design"; decisions C, D, Q, R and V).

The sync finds candidates and decides nothing: every candidate is read again and decided by ``calendar.tag_event``
(``tagging.py``). An item is dropped only when the item itself shows that the tagging would leave it alone - its
categories are known and not empty, or every input of the rules is known and no rule matches; an input Graph did not
say keeps it a candidate. An occurrence or an exception stands for its series master, which is the one that gets the
category (decision P); one that names no master is counted and dropped. An id the tagging could not send
(``GRAPH_ID``) is counted and dropped too: the round stores everything else, and the job succeeds with the label
``UNUSABLE_EVENT_IDS``, which the worker reports once. The sync writes nothing to Graph.

The mailbox row is read in a session of the handler's own, closed before the first Graph call; a row that is gone or
inactive ends the job before any Graph request. Its stored rules are validated again, as ``tag_event`` validates them,
and rules that no longer pass fail the job. A round continues from the stored ``delta_link`` unless there is none or
the round began more than ``SYNC_WINDOW_MAX_AGE`` ago (``window_expired``). A continued round that Graph no longer
knows (``DeltaExpiredError``), whose stored link the client refuses, or that Graph answers with a ``400`` starts one
new round in the same run, in a ``connect`` block of its own - never a second.

Only once the whole round was read does one transaction lock the row and check again that it is active; then it
stores the jobs, debounced as a notification's (decision D), so a sync never makes a pending job due earlier. The
delta state - ``delta_link`` with its ``delta_window_start``, and ``synced_at`` - is written as one pair, and only if
the row still holds the pair this run loaded: a run that another run overtook, or whose state was cleared meanwhile,
stores its jobs but no state. A round that fails anywhere stores nothing, and the previous ``delta_link`` stays. In
``dry_run`` the jobs are stored - their runs log the preview - but no delta state (decision V): the first ``live`` run
after a preview reads a new round unless an earlier ``live`` run stored a link.

Safe to repeat at any point: a repeated round stores the same jobs - one pending job per event (decision C) - and the
newer link. The integration's errors propagate unchanged, for the worker's retry and backoff (decision E).

A log line names the job's kind and the mailbox by its id, and counts; never an event id, a title, a location, an
address or any part of a delta link.
"""

import asyncio
import itertools
import time
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, update

from app.core.db.models import Mailbox
from app.core.logging import get_logger
from app.integrations.config import IntegrationMode
from app.integrations.errors import IntegrationRefusedError, IntegrationRejectedError
from app.integrations.graph.client import GRAPH_ID, Clock, DeltaExpiredError, GraphClient, Sleep
from app.integrations.graph.credential import TOKENS, TokenCache
from app.integrations.graph.models import DeltaEvent, DeltaRound
from app.integrations.graph.models import EventType as GraphEventType
from app.integrations.transport import InnerTransport
from app.services.jobs import queue
from app.services.jobs.handler import JobContext

from .jobs import (
    SYNC,
    SYNC_WINDOW_AFTER,
    SYNC_WINDOW_BEFORE,
    SYNC_WINDOW_MAX_AGE,
    TAG_DELAY,
    TAG_EVENT,
    TAG_MAX_DELAY,
    event_job,
)
from .mailboxes import validated_rules
from .rules import Event, EventType, Rule, classify

UNUSABLE_EVENT_IDS = "UnusableEventIds"
"""The finding of a round that named ids the tagging cannot send (``GRAPH_ID``): the job succeeds, the rest of the
round is stored, and the worker reports this label once."""

ENQUEUE_CHUNK = 1000
"""The most ``calendar.tag_event`` jobs one statement stores: a round may name up to ``MAX_PAGES`` times
``PAGE_SIZE`` events, and one ``INSERT`` carries a few bind parameters per row, below Postgres' limit of 32767."""

type Now = Callable[[], datetime]

logger = get_logger(__name__)

_SERIES_ITEMS = frozenset({GraphEventType.OCCURRENCE, GraphEventType.EXCEPTION})
# The answer to a continued round that starts a new one: Graph's `400` for a token it no longer takes, under a code
# `DeltaExpiredError` does not know.
_LINK_REJECTED = 400


def _utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class _Source:
    """What the job needs of its mailbox row, read before any Graph call. The address and the link stay out of
    ``repr``."""

    mailbox_id: uuid.UUID
    address: str = field(repr=False)
    rules: Sequence[Rule]
    delta_link: str | None = field(repr=False)
    window_start: datetime | None


@dataclass(frozen=True, slots=True)
class _Read:
    """A round read to its end; ``window_start`` is set for a new round, ``None`` for a continued one."""

    round: DeltaRound
    window_start: datetime | None
    reason: str | None
    """Why a new round began - ``no_link``, ``window_expired``, ``delta_expired``, ``link_refused`` or
    ``link_rejected`` - or ``None``."""


@dataclass(frozen=True, slots=True)
class _Candidates:
    """The ids to store jobs for, sorted, and what was dropped without a decision: ids the tagging cannot send, and
    occurrences or exceptions that name no master. The ids stay out of ``repr``."""

    ids: list[str] = field(repr=False)
    unusable: int
    orphans: int


def window_expired(window_start: datetime | None, now: datetime) -> bool:
    """Decision Q: whether a stored round must not be continued - it has no window start, or it began more than
    ``SYNC_WINDOW_MAX_AGE`` before ``now``: its window start, ``SYNC_WINDOW_BEFORE`` before the round's beginning,
    lies further back than both together."""
    return window_start is None or now - window_start > SYNC_WINDOW_MAX_AGE + SYNC_WINDOW_BEFORE


async def sync(
    context: JobContext,
    payload: Mapping[str, Any],
    *,
    transport: InnerTransport | None = None,
    tokens: TokenCache = TOKENS,
    sleep: Sleep = asyncio.sleep,
    clock: Clock = time.monotonic,
    now: Now = _utc_now,
) -> str | None:
    """Work one ``calendar.sync`` job (``mailbox_job`` in ``jobs.py`` builds its payload): read a round of the
    mailbox's delta and store its candidates as ``calendar.tag_event`` jobs and, outside ``dry_run``, the delta state.
    Return ``UNUSABLE_EVENT_IDS`` when the round named ids the tagging cannot send, else ``None``. ``transport``,
    ``tokens``, ``sleep``, ``clock`` and ``now`` are for tests (``httpx.MockTransport``)."""
    mailbox_id = uuid.UUID(payload["mailbox_id"])
    source = await _load_source(context, mailbox_id)
    if source is None:
        return None

    connect = _Connect(context, source.address, transport=transport, tokens=tokens, sleep=sleep, clock=clock)
    read = await _read_round(connect, source, now())
    candidates = _candidates(read.round.events, source.rules)
    keep_state = context.settings.graph.mode is not IntegrationMode.DRY_RUN
    delta_state = await _store(context, source, candidates.ids, read, keep_state=keep_state)
    if delta_state is None:
        return None
    logger.info(
        "calendar_synced",
        kind=SYNC,
        mailbox_id=str(mailbox_id),
        new_round=read.window_start is not None,
        reason=read.reason,
        items=len(read.round.events),
        candidates=len(candidates.ids),
        unusable_ids=candidates.unusable,
        orphan_occurrences=candidates.orphans,
        delta_state=delta_state,
    )
    return UNUSABLE_EVENT_IDS if candidates.unusable else None


async def _load_source(context: JobContext, mailbox_id: uuid.UUID) -> _Source | None:
    """The mailbox's address, rules and delta state, read in a session that is closed before the caller reaches
    Graph; ``None`` for a mailbox that is gone or inactive. Stored rules that no longer pass the settings' checks
    raise (``validated_rules``)."""
    async with context.database.session(write=False) as session:
        mailbox = await session.get(Mailbox, mailbox_id)
        if mailbox is None or not mailbox.active:
            _skipped(mailbox_id, mailbox)
            return None
        address, stored = mailbox.address, mailbox.rules
        delta_link, window_start = mailbox.delta_link, mailbox.delta_window_start
    calendar = context.settings.calendar
    rules = calendar.rules if stored is None else validated_rules(stored, calendar.categories)
    return _Source(mailbox_id, address, rules, delta_link, window_start)


@dataclass(frozen=True, slots=True)
class _Connect:
    """Opens a ``GraphClient.connect`` block for the mailbox: one per round, as a block's deadline is its own."""

    context: JobContext
    address: str = field(repr=False)
    transport: InnerTransport | None
    tokens: TokenCache
    sleep: Sleep
    clock: Clock

    def __call__(self) -> AbstractAsyncContextManager[GraphClient]:
        return GraphClient.connect(
            self.context.settings.graph,
            mailbox=self.address,
            transport=self.transport,
            tokens=self.tokens,
            sleep=self.sleep,
            clock=self.clock,
        )


async def _read_round(connect: _Connect, source: _Source, now: datetime) -> _Read:
    """Decision Q: continue the stored round, or read a new one - at most one new round per run. Only the continued
    round's own failures that say its link is spent start the new one; every other error propagates."""
    if source.delta_link is None:
        reason = "no_link"
    elif window_expired(source.window_start, now):
        reason = "window_expired"
    else:
        async with connect() as client:
            try:
                return _Read(await client.calendar_delta(delta_link=source.delta_link), None, None)
            except DeltaExpiredError:
                reason = "delta_expired"
            except IntegrationRefusedError:
                reason = "link_refused"
            except IntegrationRejectedError as exc:
                if exc.status != _LINK_REJECTED:
                    raise
                reason = "link_rejected"

    start = now - SYNC_WINDOW_BEFORE
    async with connect() as client:
        return _Read(await client.calendar_delta(start=start, end=now + SYNC_WINDOW_AFTER), start, reason)


def _candidates(events: Iterable[DeltaEvent], rules: Sequence[Rule]) -> _Candidates:
    """The ids to store a ``calendar.tag_event`` job for, each once, sorted: the master of every occurrence and
    exception that names one, and every single instance or series master the item does not rule out - each only if
    the tagging can send it (``GRAPH_ID``)."""
    ids: set[str] = set()
    unusable: set[str] = set()
    orphans = 0
    for event in events:
        if event.type in _SERIES_ITEMS:
            if event.series_master_id is None:
                orphans += 1
                continue
            candidate = event.series_master_id
        elif _may_be_tagged(event, rules):
            candidate = event.id
        else:
            continue
        (ids if GRAPH_ID.fullmatch(candidate) else unusable).add(candidate)
    return _Candidates(sorted(ids), unusable=len(unusable), orphans=orphans)


def _may_be_tagged(event: DeltaEvent, rules: Sequence[Rule]) -> bool:
    """Whether the tagging may set a category on the item, as far as the item shows: ``False`` only when its
    categories are known and not empty, or every input of the rules is known and no rule matches. A ``None`` is
    "not said": the tagging decides on its own read."""
    if event.categories:
        return False
    if (
        event.categories is None
        or event.subject is None
        or event.location is None
        or event.is_online_meeting is None
        or event.online_meeting_provider is None
    ):
        return True
    known = Event(
        type=EventType(event.type.value),
        title=event.subject,
        categories=event.categories,
        location=event.location,
        is_online_meeting=event.is_online_meeting,
        online_meeting_provider=event.online_meeting_provider,
    )
    return classify(known, rules) is not None


async def _store(
    context: JobContext, source: _Source, candidates: Sequence[str], read: _Read, *, keep_state: bool
) -> str | None:
    """One transaction: lock the row, check again that it is active, store the jobs - debounced as a notification's
    (decision D) - and, with ``keep_state``, the delta state as one pair, compared and set: only if the row still
    holds the pair ``source`` loaded. Returns what became of the state - ``stored``, ``dry_run`` or ``superseded`` -
    or ``None`` if the mailbox is gone or inactive by now: then nothing is stored."""
    async with context.database.session() as session:
        mailbox = await session.get(Mailbox, source.mailbox_id, with_for_update=True)
        if mailbox is None or not mailbox.active:
            _skipped(source.mailbox_id, mailbox)
            return None
        # Sorted keys, stored chunk by chunk: the rows go in in key order, as one `enqueue_many` would store them.
        for chunk in itertools.batched(candidates, ENQUEUE_CHUNK, strict=False):
            await queue.enqueue_many(
                session,
                TAG_EVENT,
                [event_job(source.mailbox_id, event_id) for event_id in chunk],
                delay=TAG_DELAY,
                max_delay=TAG_MAX_DELAY,
            )
        if not keep_state:
            return "dry_run"
        if (mailbox.delta_link, mailbox.delta_window_start) != (source.delta_link, source.window_start):
            # Another run stored a newer round, or the state was cleared: this run's link is no longer the next one.
            return "superseded"
        await session.execute(
            update(Mailbox)
            .where(Mailbox.id == source.mailbox_id)
            .values(
                delta_link=read.round.delta_link,
                delta_window_start=source.window_start if read.window_start is None else read.window_start,
                synced_at=func.now(),
            )
        )
    return "stored"


def _skipped(mailbox_id: uuid.UUID, mailbox: Mailbox | None) -> None:
    logger.info(
        "calendar_sync_skipped",
        kind=SYNC,
        mailbox_id=str(mailbox_id),
        reason="mailbox_missing" if mailbox is None else "mailbox_inactive",
    )
