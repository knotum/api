"""What Microsoft Graph's notifications cause (calendar-categories spec, decisions A, D, L and X; ADR 0011, point 2).

A notification is a signal, never data: of its fields only ``subscriptionId``, ``clientState`` and the event id
(``resourceData.id``) or the ``lifecycleEvent`` are read, and the mailbox comes from the subscription's row, never
from ``resource``. A notification counts only if its subscription names an active mailbox and its ``clientState``
digests to the mailbox's ``client_state_digest``; any other is dropped without a trace a caller could see. All
subscriptions a request names are read in one query, and all its jobs are stored in one statement.

A log line counts the dropped notifications by reason; none holds an event id, a ``clientState``, a subscription
id or an address.
"""

import hashlib
import hmac
import uuid
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db.models import Mailbox
from app.core.logging import get_logger
from app.services.jobs import queue

from . import jobs

logger = get_logger(__name__)

# Graph's ids are far shorter - a subscription id is a GUID, an event id some 150 characters; the bounds keep a
# dedupe key well inside an entry of `uq_job_pending_dedupe`, whatever the characters.
MAX_SUBSCRIPTION_ID_LENGTH = 128
MAX_EVENT_ID_LENGTH = 512
# Graph's own limit.
MAX_CLIENT_STATE_LENGTH = 128

# The jobs each lifecycle event stores for its mailbox (the spec's "Design"); any other event is dropped.
LIFECYCLE_JOBS: Mapping[str, tuple[str, ...]] = {
    "reauthorizationRequired": (jobs.RENEW_SUBSCRIPTION,),
    "subscriptionRemoved": (jobs.ENSURE_MAILBOX, jobs.SYNC),
    "missed": (jobs.SYNC,),
}


def client_state_digest(client_state: str) -> bytes:
    """The SHA-256 digest a mailbox stores of its subscription's ``clientState`` (decision L)."""
    return hashlib.sha256(client_state.encode()).digest()


def _printable(value: str) -> str:
    """Postgres stores no NUL and the driver encodes no lone surrogate, both of which JSON can carry as an escape;
    ``isprintable`` refuses them and every other control character. The message repeats nothing."""
    if not value.isprintable():
        raise ValueError("Value holds a character that is not printable")
    return value


SubscriptionId = Annotated[
    str, StringConstraints(min_length=1, max_length=MAX_SUBSCRIPTION_ID_LENGTH), AfterValidator(_printable)
]
EventId = Annotated[str, StringConstraints(min_length=1, max_length=MAX_EVENT_ID_LENGTH), AfterValidator(_printable)]
ClientState = Annotated[str, StringConstraints(max_length=MAX_CLIENT_STATE_LENGTH), AfterValidator(_printable)]


class _Notification(BaseModel):
    """The fields a notification is attributed by; every other field is ignored."""

    model_config = ConfigDict(frozen=True)

    subscription_id: SubscriptionId = Field(alias="subscriptionId")
    client_state: ClientState | None = Field(default=None, alias="clientState")


class _ResourceData(BaseModel):
    id: EventId


class _Change(_Notification):
    resource_data: _ResourceData = Field(alias="resourceData")


class _Lifecycle(_Notification):
    lifecycle_event: str = Field(alias="lifecycleEvent")


async def accept_notifications(session: AsyncSession, notifications: Sequence[Any]) -> None:
    """Store one ``calendar.tag_event`` job per mailbox and event the attributed change notifications name, debounced
    by decision D. A notification without a valid event id is dropped alone."""
    dropped: Counter[str] = Counter()
    attributed = await _attribute(session, _parse(_Change, notifications, dropped), dropped)
    await queue.enqueue_many(
        session,
        jobs.TAG_EVENT,
        [jobs.event_job(mailbox_id, change.resource_data.id) for mailbox_id, change in attributed],
        delay=jobs.TAG_DELAY,
        max_delay=jobs.TAG_MAX_DELAY,
    )
    _report("change", dropped)


async def accept_lifecycle(session: AsyncSession, notifications: Sequence[Any]) -> None:
    """Store the jobs of ``LIFECYCLE_JOBS`` for each attributed lifecycle notification's mailbox; an unknown
    lifecycle event is dropped."""
    dropped: Counter[str] = Counter()
    by_kind: dict[str, list[queue.NewJob]] = {}
    for mailbox_id, notification in await _attribute(session, _parse(_Lifecycle, notifications, dropped), dropped):
        if notification.lifecycle_event not in LIFECYCLE_JOBS:
            dropped["unknown_event"] += 1
            continue
        for kind in LIFECYCLE_JOBS[notification.lifecycle_event]:
            by_kind.setdefault(kind, []).append(jobs.mailbox_job(mailbox_id))
    await queue.enqueue_kinds(session, by_kind)
    _report("lifecycle", dropped)


def _parse[N: _Notification](model: type[N], notifications: Sequence[Any], dropped: Counter[str]) -> list[N]:
    parsed: list[N] = []
    for notification in notifications:
        try:
            parsed.append(model.model_validate(notification))
        except ValidationError:
            dropped["malformed"] += 1
    return parsed


async def _attribute[N: _Notification](
    session: AsyncSession, notifications: list[N], dropped: Counter[str]
) -> list[tuple[uuid.UUID, N]]:
    """Pair each notification with the id of the mailbox it belongs to, in one query; drop the rest by reason."""
    if not notifications:
        return []
    named = sorted({notification.subscription_id for notification in notifications})
    rows = await session.execute(
        select(Mailbox.subscription_id, Mailbox.id, Mailbox.active, Mailbox.client_state_digest).where(
            Mailbox.subscription_id.in_(named)
        )
    )
    mailboxes = {row.subscription_id: row for row in rows}
    attributed: list[tuple[uuid.UUID, N]] = []
    for notification in notifications:
        mailbox = mailboxes.get(notification.subscription_id)
        if mailbox is None:
            dropped["unknown_subscription"] += 1
        elif not mailbox.active:
            dropped["inactive"] += 1
        elif not _client_state_matches(notification.client_state, mailbox.client_state_digest):
            dropped["client_state"] += 1
        else:
            attributed.append((mailbox.id, notification))
    return attributed


def _client_state_matches(client_state: str | None, digest: bytes | None) -> bool:
    """Decision L: the digest of the notification's ``clientState`` equals the stored one, compared in constant
    time. Without either there is nothing to match."""
    if client_state is None or digest is None:
        return False
    return hmac.compare_digest(client_state_digest(client_state), digest)


def _report(kind: str, dropped: Counter[str]) -> None:
    if dropped:
        logger.warning("graph_notifications_dropped", notification=kind, **dropped)
