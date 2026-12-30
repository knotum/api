"""The ``calendar.ensure_mailbox`` and ``calendar.renew_subscription`` jobs: bring Microsoft Graph in line with a
``calendar.mailbox`` row (calendar-categories spec, "Design"; decisions C, L, S, U and V; ADR 0011, point 4).

``ensure_mailbox`` for an active mailbox, in this order: the subscription - only with ``GRAPH__NOTIFICATION_BASE_URL``
set - by listing the app's subscriptions: the one the row names is its own if its ``notificationUrl`` is exactly this
deployment's (``_this_deployment``) and is renewed; found by its id under another URL - a base URL that changed - it
is deleted; of the others on the mailbox's resource (``_on_resource``) every one with this deployment's URL is deleted,
and one with another URL is logged and left (decision S); a missing own subscription, or one a renewal finds gone, is
created. Then the next ``calendar.renew_subscription``, due ``RENEW_AHEAD`` before the expiry Graph answered, and
``calendar.sync`` if a subscription was created, no sync ran yet or the round is old (``window_expired``). The category
list comes last - each configured category the list lacks, compared casefolded, is created with its colour, and none
is changed (decision U) - so a mailbox whose list cannot be written still has its subscription and its sync; the
attempt then fails and is retried. For an inactive mailbox it deletes the row's subscription and every one of this
deployment on its resource, then clears the subscription and the delta state; one the app can no longer reach - Graph
refuses its identity read - is cleared all the same. ``renew_subscription`` renews the row's subscription and stores
the next renewal; a subscription that is gone, or a row that names none, stores ``calendar.ensure_mailbox``.

A create (decision L) draws a fresh ``clientState`` and commits its digest - and clears the row's subscription - in a
transaction of its own before the create is sent; the secret lives only in a ``SecretStr`` local and is never logged,
returned, stored or put in an error. A create whose outcome is unknown propagates; the retry lists, finds the
subscription the row does not name with this deployment's URL, deletes it and creates anew.

The row is read in a session of the job's own, closed before the first Graph call, and no transaction is open during
a Graph call. Every write locks the row and checks again what it rests on - still active or still inactive, the same
subscription and digest. A row that changed meanwhile gets no write and the job succeeds; if it is active, the same
transaction stores ``calendar.ensure_mailbox``, so a run that lost a race to another one is followed by a run that
reads the final state. In ``dry_run`` (decision V) the reads go out and every write to Graph is planned and logged -
no digest, no id, no expiry is stored, nothing is cleared and no renewal is stored; ``calendar.sync`` still is, by its
rule. The integration's errors propagate for the worker's retry (decision E); each job is safe to repeat at any point.

A log line names the job's kind and the mailbox by its id, counts, and a configured category by its name; never an
address, a subscription id, a ``clientState``, a digest, a URL or a ``PlannedRequest``.
"""

import asyncio
import itertools
import secrets
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import CalendarCategory
from app.core.db.models import Mailbox
from app.core.logging import get_logger
from app.integrations.config import IntegrationMode
from app.integrations.errors import IdentityCheckError
from app.integrations.graph.client import Clock, GraphClient, Sleep
from app.integrations.graph.config import notification_urls
from app.integrations.graph.credential import TOKENS, TokenCache
from app.integrations.graph.models import Subscription
from app.integrations.transport import InnerTransport, PlannedRequest
from app.services.jobs import queue
from app.services.jobs.handler import JobContext

from .jobs import ENSURE_MAILBOX, RENEW_AHEAD, RENEW_SUBSCRIPTION, SUBSCRIPTION_LIFETIME, SYNC, mailbox_job
from .notifications import client_state_digest
from .sync import ENQUEUE_CHUNK, window_expired

RENEW_GUARD = timedelta(hours=1)
"""``renew_subscription`` sends no request while the expiry lies more than ``SUBSCRIPTION_LIFETIME`` minus this ahead:
the subscription was created or renewed within the last hour (the spec's "Design")."""
CLIENT_STATE_BYTES = 48
"""The randomness of a ``clientState`` (decision L): ``secrets.token_urlsafe`` makes 64 characters of it, within
Graph's 128."""

type Now = Callable[[], datetime]
type Outcome = Literal["created", "renewed", "create_planned", "renew_planned", "not_configured"]

logger = get_logger(__name__)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _on_resource(subscription: Subscription, address: str) -> bool:
    """Decision S: whether a listed subscription is on the mailbox's resource - ``users/{address}/events``, as
    ``create_subscription`` sends it, compared casefolded. SP-1 printed a listing's spelling as the same one, but only
    after decoding percent-encoding (``spell_resource``): an address a listing encodes would not match here."""
    return subscription.resource.casefold() == f"users/{address}/events".casefold()


def _this_deployment(subscription: Subscription, notification_url: str) -> bool:
    """Decision S: whether a listed subscription is this deployment's - its ``notificationUrl`` is exactly the one
    this knotum API creates (``notification_urls``), not one that merely starts like it."""
    return subscription.notification_url == notification_url


def _unreachable(error: IdentityCheckError) -> bool:
    """Whether Graph refused the mailbox's identity read - it left the Exchange scope, or is gone - rather than the
    read failing on its way: a client error other than ``408`` and ``429``. A throttled read, a ``5xx``, a transport
    failure and the deadline carry no such status and propagate."""
    return error.status is not None and 400 <= error.status < 500 and error.status not in {408, 429}


def _renewal_delay(expires_at: datetime, now: datetime) -> timedelta:
    """When the next ``calendar.renew_subscription`` is due: ``RENEW_AHEAD`` before the expiry. An expiry nearer than
    that - Graph answered a shorter lifetime than was asked - is renewed once half of what is left has passed, so no
    renewal is due at once and renews again at once; never in the past."""
    left = expires_at - now
    return max(left - RENEW_AHEAD if left > RENEW_AHEAD else left / 2, timedelta(0))


@dataclass(frozen=True, slots=True)
class _Row:
    """What the jobs need of the mailbox row, read before any Graph call; the rest of a job's decision rests on it.
    The address, the subscription id and the digest stay out of ``repr``."""

    mailbox_id: uuid.UUID
    address: str = field(repr=False)
    active: bool
    subscription_id: str | None = field(repr=False)
    expires_at: datetime | None
    digest: bytes | None = field(repr=False)
    holds_state: bool
    """Whether any subscription or delta column is set: an inactive row without it has nothing to clear."""

    def matches(self, mailbox: Mailbox | None) -> bool:
        """Whether the locked row still is what this snapshot decided on: active or inactive as it was, the same
        subscription and the same ``clientState`` digest."""
        return (
            mailbox is not None
            and mailbox.active is self.active
            and mailbox.subscription_id == self.subscription_id
            and mailbox.client_state_digest == self.digest
        )


@dataclass(frozen=True, slots=True)
class _Graph:
    """Opens a ``GraphClient.connect`` block for the row's mailbox with the job's test seams. The context - the
    settings - and the address stay out of ``repr``."""

    context: JobContext = field(repr=False)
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


@dataclass(frozen=True, slots=True)
class _Subscribed:
    """What the subscription step of ``ensure_mailbox`` did, and what is left to store: Graph's answer to a create or
    a renewal, which the row must still be ready for."""

    outcome: Outcome
    answer: Subscription | None = field(default=None, repr=False)
    digest: bytes | None = field(default=None, repr=False)
    """For a create: the digest committed before it was sent, which the row must still hold."""
    deleted: int = 0
    left: int = 0

    @property
    def created(self) -> bool:
        """A create was sent or planned: what changed meanwhile is found by a sync (decision S)."""
        return self.outcome in {"created", "create_planned"}

    def ready(self, mailbox: Mailbox, row: _Row) -> bool:
        """Whether the locked, active row is still ready for ``answer``: a create rests on the digest it committed
        and the id it cleared, a renewal on the row as it was read. Without an answer there is nothing to check."""
        if self.answer is None:
            return True
        expected = (None, self.digest) if self.created else (row.subscription_id, row.digest)
        return (mailbox.subscription_id, mailbox.client_state_digest) == expected


async def ensure_mailbox(
    context: JobContext,
    payload: Mapping[str, Any],
    *,
    transport: InnerTransport | None = None,
    tokens: TokenCache = TOKENS,
    sleep: Sleep = asyncio.sleep,
    clock: Clock = time.monotonic,
    now: Now = _utc_now,
) -> None:
    """Work one ``calendar.ensure_mailbox`` job (``mailbox_job`` in ``jobs.py`` builds its payload): an active
    mailbox gets its subscription, the next renewal, by rule a sync, and its categories; an inactive one loses its
    subscriptions and its state. ``transport``, ``tokens``, ``sleep``, ``clock`` and ``now`` are for tests."""
    mailbox_id = _mailbox_id(payload, ENSURE_MAILBOX)
    row = await _load(context, mailbox_id)
    if row is None:
        _skipped(ENSURE_MAILBOX, mailbox_id, "mailbox_missing")
        return None
    graph = _Graph(context, row.address, transport, tokens, sleep, clock)
    if row.active:
        await _ensure_active(context, row, graph, now())
    else:
        await _ensure_inactive(context, row, graph)
    return None


async def renew_subscription(
    context: JobContext,
    payload: Mapping[str, Any],
    *,
    transport: InnerTransport | None = None,
    tokens: TokenCache = TOKENS,
    sleep: Sleep = asyncio.sleep,
    clock: Clock = time.monotonic,
    now: Now = _utc_now,
) -> None:
    """Work one ``calendar.renew_subscription`` job (``mailbox_job``): renew the row's subscription to
    ``SUBSCRIPTION_LIFETIME`` from now and store the next renewal, ``RENEW_AHEAD`` before the expiry Graph answered.
    Within ``RENEW_GUARD`` of a create or a renewal no request is sent, and only the next renewal is stored. A row
    that names no subscription, or a renewal Graph answers ``404``, stores ``calendar.ensure_mailbox`` and clears
    nothing. A mailbox that is gone or inactive ends the job. ``transport``, ``tokens``, ``sleep``, ``clock`` and
    ``now`` are for tests."""
    mailbox_id = _mailbox_id(payload, RENEW_SUBSCRIPTION)
    row = await _load(context, mailbox_id)
    if row is None or not row.active:
        _skipped(RENEW_SUBSCRIPTION, mailbox_id, "mailbox_missing" if row is None else "mailbox_inactive")
        return None
    if row.subscription_id is None:
        _skipped(RENEW_SUBSCRIPTION, mailbox_id, "no_subscription")
        await _store_job(context, row, ENSURE_MAILBOX, by=RENEW_SUBSCRIPTION)
        return None
    planning = context.settings.graph.mode is IntegrationMode.DRY_RUN
    started = now()
    if row.expires_at is not None and row.expires_at - started > SUBSCRIPTION_LIFETIME - RENEW_GUARD:
        # The spec's guard: renewed or created within the hour. The next renewal must still exist.
        logger.info("calendar_renewal_not_due", kind=RENEW_SUBSCRIPTION, mailbox_id=str(mailbox_id))
        if not planning:
            delay = _renewal_delay(row.expires_at, started)
            await _store_job(context, row, RENEW_SUBSCRIPTION, by=RENEW_SUBSCRIPTION, delay=delay)
        return None

    graph = _Graph(context, row.address, transport, tokens, sleep, clock)
    async with graph() as client:
        renewed = await client.renew_subscription(row.subscription_id, started + SUBSCRIPTION_LIFETIME)
    if isinstance(renewed, PlannedRequest):
        _planned(RENEW_SUBSCRIPTION, row, "renew_subscription")
        return None
    if renewed is None:
        # Gone (`404`): only a new subscription helps, and `ensure` decides what is cleared.
        logger.info("calendar_subscription_gone", kind=RENEW_SUBSCRIPTION, mailbox_id=str(mailbox_id))
        await _store_job(context, row, ENSURE_MAILBOX, by=RENEW_SUBSCRIPTION)
        return None
    async with context.database.session() as session:
        mailbox = await _locked(session, row, RENEW_SUBSCRIPTION)
        if mailbox is None:
            return None
        mailbox.subscription_expires_at = renewed.expires_at
        await _store_renewal(session, mailbox_id, renewed.expires_at, started)
    logger.info("calendar_subscription_renewed", kind=RENEW_SUBSCRIPTION, mailbox_id=str(mailbox_id))
    return None


async def ensure_every_mailbox(session: AsyncSession) -> int:
    """Store ``calendar.ensure_mailbox`` for every mailbox, active or not, due at once - one statement per
    ``ENQUEUE_CHUNK`` mailboxes, all in the caller's transaction; return how many mailboxes there are. The jobs worker
    calls it at its start: a subscription that ran out while it was down is created again, and an inactive mailbox's
    is removed. One pending job per mailbox (decision C), so a start while the last start's jobs wait stores nothing
    new."""
    mailbox_ids = list(await session.scalars(select(Mailbox.id).order_by(Mailbox.id)))
    for chunk in itertools.batched(mailbox_ids, ENQUEUE_CHUNK, strict=False):
        await queue.enqueue_many(session, ENSURE_MAILBOX, [mailbox_job(mailbox_id) for mailbox_id in chunk])
    return len(mailbox_ids)


def _mailbox_id(payload: object, kind: str) -> uuid.UUID:
    """The mailbox id of a payload as ``mailbox_job`` builds it; ``TypeError`` or ``ValueError`` otherwise. No
    message repeats the payload."""
    if not isinstance(payload, Mapping):
        raise TypeError(f"a {kind} payload is a mapping")
    mailbox_id = payload.get("mailbox_id")
    if not isinstance(mailbox_id, str):
        raise TypeError(f"a {kind} payload holds its mailbox_id as a string")
    try:
        return uuid.UUID(mailbox_id)
    except ValueError:
        raise ValueError(f"a {kind} payload holds a mailbox_id that is no UUID") from None


async def _load(context: JobContext, mailbox_id: uuid.UUID) -> _Row | None:
    """The row as the job decides on it, read in a session that is closed before the caller reaches Graph."""
    async with context.database.session(write=False) as session:
        mailbox = await session.get(Mailbox, mailbox_id)
        if mailbox is None:
            return None
        state = (
            mailbox.client_state_digest,
            mailbox.subscription_id,
            mailbox.subscription_expires_at,
            mailbox.delta_link,
            mailbox.delta_window_start,
            mailbox.synced_at,
        )
        return _Row(
            mailbox_id=mailbox.id,
            address=mailbox.address,
            active=mailbox.active,
            subscription_id=mailbox.subscription_id,
            expires_at=mailbox.subscription_expires_at,
            digest=mailbox.client_state_digest,
            holds_state=any(value is not None for value in state),
        )


async def _locked(session: AsyncSession, row: _Row, kind: str) -> Mailbox | None:
    """The row, locked for this transaction - or ``None`` if it is gone or no longer what ``row`` decided on: then
    the caller writes nothing, and ``_changed`` follows an active row up."""
    mailbox = await session.get(Mailbox, row.mailbox_id, with_for_update=True)
    if not row.matches(mailbox):
        await _changed(session, kind, row, mailbox)
        return None
    return mailbox


async def _changed(session: AsyncSession, kind: str, row: _Row, mailbox: Mailbox | None) -> None:
    """The row changed since the job read it. A mailbox route's write stores its own ``calendar.ensure_mailbox``,
    but a job's own write - another run of these jobs - stores none: so for a row that is active now one is stored in
    the locked transaction, and a run that lost a race is followed by one that reads the final state."""
    logger.info("calendar_mailbox_changed", kind=kind, mailbox_id=str(row.mailbox_id))
    if mailbox is not None and mailbox.active:
        await queue.enqueue_many(session, ENSURE_MAILBOX, [mailbox_job(row.mailbox_id)])


async def _store_job(context: JobContext, row: _Row, kind: str, *, by: str, delay: timedelta = timedelta(0)) -> None:
    """Store a job of ``kind`` for the mailbox in a transaction that locks the row and finds it unchanged; ``by`` is
    the kind of the job that stores it, for the log."""
    async with context.database.session() as session:
        if await _locked(session, row, by) is not None:
            await queue.enqueue_many(session, kind, [mailbox_job(row.mailbox_id)], delay=delay)


async def _store_renewal(session: AsyncSession, mailbox_id: uuid.UUID, expires_at: datetime, now: datetime) -> None:
    """The next ``calendar.renew_subscription``, due as ``_renewal_delay`` says: ``RENEW_AHEAD`` before the expiry
    Graph answered. An earlier pending twin keeps its earlier time (decision C)."""
    delay = _renewal_delay(expires_at, now)
    await queue.enqueue_many(session, RENEW_SUBSCRIPTION, [mailbox_job(mailbox_id)], delay=delay)


# --- an active mailbox ---


async def _ensure_active(context: JobContext, row: _Row, graph: _Graph, started: datetime) -> None:
    base_url = context.settings.graph.notification_base_url
    async with graph() as client:
        if base_url is None:
            logger.info(
                "calendar_subscription_skipped",
                kind=ENSURE_MAILBOX,
                mailbox_id=str(row.mailbox_id),
                reason="no_notification_base_url",
            )
            subscribed: _Subscribed | None = _Subscribed("not_configured")
        else:
            subscribed = await _ensure_subscription(client, context, row, base_url, started)
        if subscribed is None:
            return
        stored = await _store_active(context, row, subscribed, started)
        if stored is None:
            return
        # Last: a list that cannot be written fails the attempt only after the subscription and the sync are stored.
        categories = await _ensure_categories(client, row, context.settings.calendar.categories)
    renewal, sync = stored
    logger.info(
        "calendar_mailbox_ensured",
        kind=ENSURE_MAILBOX,
        mailbox_id=str(row.mailbox_id),
        categories_created=categories,
        subscription=subscribed.outcome,
        subscriptions_deleted=subscribed.deleted,
        subscriptions_left=subscribed.left,
        renewal_stored=renewal,
        sync_stored=sync,
    )


async def _ensure_categories(client: GraphClient, row: _Row, categories: Sequence[CalendarCategory]) -> int:
    """Decision U: create each configured category - the ``manual`` one included - whose name the mailbox's list
    lacks, compared casefolded, with its colour; never change one. Returns how many were created or planned."""
    present = {category.name.casefold() for category in await client.master_categories()}
    created = 0
    for category in categories:
        if category.name.casefold() in present:
            continue
        if await client.create_category(category.name, category.color) is not None:
            _planned(ENSURE_MAILBOX, row, "create_category", category=category.name)
        else:
            logger.info(
                "calendar_category_created", kind=ENSURE_MAILBOX, mailbox_id=str(row.mailbox_id), category=category.name
            )
        present.add(category.name.casefold())
        created += 1
    return created


async def _ensure_subscription(
    client: GraphClient, context: JobContext, row: _Row, base_url: str, started: datetime
) -> _Subscribed | None:
    """Decision S: renew the row's own subscription if it is this deployment's; delete it if it lives under another
    URL, and delete this deployment's other subscriptions on the mailbox's resource; leave another URL's; create one
    when none of its own is left. ``None`` if the row changed before a create."""
    notification_url, _ = notification_urls(base_url)
    listed = await client.list_subscriptions()
    # The row's own is found by its id - Graph gave it to this row, however a listing spells the resource - and is
    # its own only under this deployment's URL: one from before a change of the base URL is replaced.
    named = next((found for found in listed if found.id == row.subscription_id), None)
    own = named if named is not None and _this_deployment(named, notification_url) else None
    others = [found for found in listed if found.id != row.subscription_id and _on_resource(found, row.address)]
    orphans = [found.id for found in others if _this_deployment(found, notification_url)]
    left = len(others) - len(orphans)
    if left:
        # Another deployment of the same app, or a URL this one no longer uses: never this job's to delete.
        logger.warning("calendar_subscriptions_left", kind=ENSURE_MAILBOX, mailbox_id=str(row.mailbox_id), count=left)
    stale = [] if named is None or own is not None else [named.id]
    deletes = list(dict.fromkeys([*stale, *orphans]))  # a listing may repeat an entry: each is deleted once
    for subscription_id in deletes:
        await _delete(client, ENSURE_MAILBOX, row, subscription_id)

    expires_at = started + SUBSCRIPTION_LIFETIME
    if own is not None:
        renewed = await client.renew_subscription(own.id, expires_at)
        if isinstance(renewed, PlannedRequest):
            _planned(ENSURE_MAILBOX, row, "renew_subscription")
            return _Subscribed("renew_planned", deleted=len(deletes), left=left)
        if renewed is not None:
            return _Subscribed("renewed", renewed, deleted=len(deletes), left=left)
        # Gone (`404`) since the listing: only a new one helps.

    client_state = SecretStr(secrets.token_urlsafe(CLIENT_STATE_BYTES))
    digest = client_state_digest(client_state.get_secret_value())
    # Decision V: in `dry_run` the create is only planned, so no digest is stored for it.
    planning = context.settings.graph.mode is IntegrationMode.DRY_RUN
    if not planning and not await _prepare_create(context, row, digest):
        return None
    created = await client.create_subscription(client_state, expires_at)
    if isinstance(created, PlannedRequest):
        _planned(ENSURE_MAILBOX, row, "create_subscription")
        return _Subscribed("create_planned", deleted=len(deletes), left=left)
    return _Subscribed("created", created, digest=digest, deleted=len(deletes), left=left)


async def _prepare_create(context: JobContext, row: _Row, digest: bytes) -> bool:
    """Decision L: commit the new ``clientState``'s digest, and clear the subscription the row named, before the
    create is sent - so no notification of an earlier subscription is attributed any more, and a create whose outcome
    is unknown leaves its trace. A notification of the new subscription that arrives before its id is stored is
    dropped as an unknown subscription; the sync stored after the create finds what it named. ``False`` if the row
    changed since it was read."""
    async with context.database.session() as session:
        mailbox = await _locked(session, row, ENSURE_MAILBOX)
        if mailbox is None:
            return False
        mailbox.client_state_digest = digest
        mailbox.subscription_id = None
        mailbox.subscription_expires_at = None
    return True


async def _store_active(
    context: JobContext, row: _Row, subscribed: _Subscribed, started: datetime
) -> tuple[bool, bool] | None:
    """One transaction: the subscription Graph answered and its next renewal, if the row is still ready for it, and
    ``calendar.sync`` by its rule. Returns whether the renewal and the sync were stored; ``None`` if the row changed
    and nothing of this run was written."""
    async with context.database.session() as session:
        mailbox = await session.get(Mailbox, row.mailbox_id, with_for_update=True)
        if mailbox is None or not mailbox.active or not subscribed.ready(mailbox, row):
            await _changed(session, ENSURE_MAILBOX, row, mailbox)
            return None
        renewal = (answer := subscribed.answer) is not None
        if answer is not None:
            mailbox.subscription_id = answer.id
            mailbox.subscription_expires_at = answer.expires_at
            await _store_renewal(session, row.mailbox_id, answer.expires_at, started)
        sync = subscribed.created or mailbox.synced_at is None or window_expired(mailbox.delta_window_start, started)
        if sync:
            await queue.enqueue_many(session, SYNC, [mailbox_job(row.mailbox_id)])
    return renewal, sync


# --- an inactive mailbox ---


async def _ensure_inactive(context: JobContext, row: _Row, graph: _Graph) -> None:
    """Delete the row's subscription and every one of this deployment on its resource, then clear the subscription
    and the delta state. Graph is reached only while the row names a subscription, or holds a digest - the trace of a
    create with an unknown outcome - with the base URL set: a mailbox switched off and cleared costs no request. A
    mailbox the app can no longer reach (``_unreachable``) is cleared all the same: its subscription ends unrenewed
    within ``SUBSCRIPTION_LIFETIME``, and the routes drop its notifications."""
    base_url = context.settings.graph.notification_base_url
    deleted = 0
    if row.subscription_id is not None or (row.digest is not None and base_url is not None):
        try:
            deleted = await _delete_all(graph, row, base_url)
        except IdentityCheckError as exc:
            if not _unreachable(exc):
                raise
            logger.warning(
                "calendar_mailbox_unreachable",
                kind=ENSURE_MAILBOX,
                mailbox_id=str(row.mailbox_id),
                error=type(exc).__name__,
                status=exc.status,
            )

    cleared = False
    if row.holds_state and context.settings.graph.mode is not IntegrationMode.DRY_RUN:
        async with context.database.session() as session:
            mailbox = await _locked(session, row, ENSURE_MAILBOX)
            if mailbox is not None:
                mailbox.client_state_digest = None
                mailbox.subscription_id = None
                mailbox.subscription_expires_at = None
                mailbox.delta_link = None
                mailbox.delta_window_start = None
                mailbox.synced_at = None
                cleared = True
    logger.info(
        "calendar_mailbox_cleared",
        kind=ENSURE_MAILBOX,
        mailbox_id=str(row.mailbox_id),
        subscriptions_deleted=deleted,
        cleared=cleared,
    )


async def _delete_all(graph: _Graph, row: _Row, base_url: str | None) -> int:
    """Delete the row's subscription and, with the base URL set, every other one of this deployment on the
    mailbox's resource; returns how many were deleted or planned."""
    async with graph() as client:
        targets = [] if row.subscription_id is None else [row.subscription_id]
        if base_url is not None:
            notification_url, _ = notification_urls(base_url)
            targets.extend(
                found.id
                for found in await client.list_subscriptions()
                if found.id != row.subscription_id
                and _on_resource(found, row.address)
                and _this_deployment(found, notification_url)
            )
        targets = list(dict.fromkeys(targets))
        for subscription_id in targets:
            await _delete(client, ENSURE_MAILBOX, row, subscription_id)
    return len(targets)


# --- shared ---


async def _delete(client: GraphClient, kind: str, row: _Row, subscription_id: str) -> None:
    """Delete one subscription; a ``404`` is done too. In ``dry_run`` the delete is planned and logged."""
    if await client.delete_subscription(subscription_id) is not None:
        _planned(kind, row, "delete_subscription")


def _planned(kind: str, row: _Row, write: str, **fields: str) -> None:
    """Decision V: one line per planned write - which write, for which mailbox; the planned request is never
    logged."""
    logger.info("calendar_write_planned", kind=kind, mailbox_id=str(row.mailbox_id), write=write, **fields)


def _skipped(kind: str, mailbox_id: uuid.UUID, reason: str) -> None:
    logger.info("calendar_mailbox_skipped", kind=kind, mailbox_id=str(mailbox_id), reason=reason)
