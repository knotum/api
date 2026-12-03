"""The ``calendar.tag_event`` job: read one event of a lesson mailbox, apply the rules and set its category
(calendar-categories spec, "Rules", decisions N, P and V; ADR 0011, point 4).

A wrong category in a person's calendar is never corrected by a later run, so every doubt ends without a write, and
the job succeeds. The mailbox row is read in a session of the handler's own, closed before the first Graph call: no
transaction is held across a network call. A mailbox that is gone or inactive stops the job; its stored rules are
validated again on every run (``CalendarRule``, ``check_rules`` against the current categories), and rules that no
longer pass fail it. The write is decided on the last read before it - for a series master on the read that expands
its exceptions - and sets exactly one category, the rule's.

Safe to repeat at any point: a run after a write whose outcome is unknown reads the event first and finds its own
category, so a write is repeated only on an event that is still untagged. The integration's errors propagate
unchanged, for the worker's retry and backoff (decision E) - all but one: an error of the read after a master's write
ends the job with ``EXCEPTION_CATEGORY_UNCHECKED``, since its retry would find a tagged master and compare nothing.

The finding is reported at most once. A stop, a crash, a ``HandlerTimeout`` or a ``succeed`` that fails between the
write and the report leaves it unreported: the retry reads a tagged master and reports nothing.

A payload whose shape is not the one ``event_job`` builds fails the attempt before any database or Graph call.

A log line names the job's kind and the mailbox by its id, and the category and the event's type of a write; never
an event id, a title, a location, an address, an exception's categories or a ``PlannedRequest``.
"""

import asyncio
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from pydantic import ConfigDict, TypeAdapter

from app.core.config import CalendarCategory, CalendarRule, check_rules
from app.core.db.models import Mailbox
from app.core.logging import get_logger
from app.integrations.errors import IntegrationError
from app.integrations.graph.client import Clock, GraphClient, Sleep
from app.integrations.graph.credential import TOKENS, TokenCache
from app.integrations.graph.models import EventType as GraphEventType
from app.integrations.graph.models import TaggingEvent
from app.integrations.transport import InnerTransport
from app.services.jobs.handler import JobContext

from .jobs import TAG_EVENT
from .rules import Event, EventType, Rule, classify

EXCEPTION_CATEGORY_CHANGED = "ExceptionCategoryChanged"
"""The finding of decision P: an exception's categories differ after the master's write, or it vanished. The job
succeeds and the worker reports this label; nothing is written back."""
EXCEPTION_CATEGORY_UNCHECKED = "ExceptionCategoryUnchecked"
"""The read after a master's write failed (an ``IntegrationError``), so decision P's comparison could not be made.
The job succeeds - the master is tagged - and the worker reports this label."""

logger = get_logger(__name__)

# No validation error repeats a stored rule, at any depth.
_STORED_RULES = TypeAdapter(list[CalendarRule], config=ConfigDict(hide_input_in_errors=True))


@dataclass(frozen=True, slots=True)
class _Target:
    """What the job needs of its mailbox row, read before any Graph call. The address stays out of ``repr``."""

    mailbox_id: uuid.UUID
    address: str = field(repr=False)
    rules: Sequence[Rule]


async def tag_event(
    context: JobContext,
    payload: Mapping[str, Any],
    *,
    transport: InnerTransport | None = None,
    tokens: TokenCache = TOKENS,
    sleep: Sleep = asyncio.sleep,
    clock: Clock = time.monotonic,
) -> str | None:
    """Work one ``calendar.tag_event`` job (``event_job`` in ``jobs.py`` builds its payload): set the category the
    rules give an untagged single instance or series master; return ``EXCEPTION_CATEGORY_CHANGED`` when a master's
    write was followed by a changed exception, ``EXCEPTION_CATEGORY_UNCHECKED`` when that could not be read, else
    ``None``. ``transport``, ``tokens``, ``sleep`` and ``clock`` are for tests (``httpx.MockTransport``)."""
    mailbox_id, event_id = _job_ids(payload)
    target = await _load_target(context, mailbox_id)
    if target is None:
        return None
    writable = {category.name for category in context.settings.calendar.categories if not category.manual}

    async with GraphClient.connect(
        context.settings.graph, mailbox=target.address, transport=transport, tokens=tokens, sleep=sleep, clock=clock
    ) as client:
        event = await client.get_event(event_id)
        category = _category(event, target.rules)
        if event is None or category is None:
            _left(target, "event_gone" if event is None else "not_classified")
            return None
        if event.type is not GraphEventType.SERIES_MASTER:
            await _write(client, target, event, event_id, category, writable)
            return None
        return await _tag_master(client, target, event_id, category, writable)


def _job_ids(payload: object) -> tuple[uuid.UUID, str]:
    """The mailbox id and the event id of a payload as ``event_job`` builds it; ``TypeError`` or ``ValueError``
    otherwise. No message repeats the payload."""
    if not isinstance(payload, Mapping):
        raise TypeError("a calendar.tag_event payload is a mapping")
    mailbox_id, event_id = payload.get("mailbox_id"), payload.get("event_id")
    if not isinstance(mailbox_id, str) or not isinstance(event_id, str):
        raise TypeError("a calendar.tag_event payload holds its mailbox_id and event_id as strings")
    if not event_id:
        raise ValueError("a calendar.tag_event payload holds an empty event_id")
    try:
        return uuid.UUID(mailbox_id), event_id
    except ValueError:
        raise ValueError("a calendar.tag_event payload holds a mailbox_id that is no UUID") from None


async def _load_target(context: JobContext, mailbox_id: uuid.UUID) -> _Target | None:
    """The mailbox's address and rules, read in a session that is closed before the caller reaches Graph; ``None``
    for a mailbox that is gone or inactive. Stored rules that no longer pass the settings' checks raise."""
    async with context.database.session(write=False) as session:
        mailbox = await session.get(Mailbox, mailbox_id)
        if mailbox is None or not mailbox.active:
            logger.info(
                "calendar_event_left",
                kind=TAG_EVENT,
                mailbox_id=str(mailbox_id),
                reason="mailbox_missing" if mailbox is None else "mailbox_inactive",
            )
            return None
        address, stored = mailbox.address, mailbox.rules
    calendar = context.settings.calendar
    rules = calendar.rules if stored is None else _stored_rules(stored, calendar.categories)
    return _Target(mailbox_id=mailbox_id, address=address, rules=rules)


def _stored_rules(stored: list[dict[str, Any]], categories: Sequence[CalendarCategory]) -> list[CalendarRule]:
    """A mailbox's own rules, validated as the mailbox routes validate them, against the categories configured now."""
    rules = _STORED_RULES.validate_python(stored)
    check_rules(rules, categories)
    return rules


def _category(event: TaggingEvent | None, rules: Sequence[Rule]) -> str | None:
    """The category the rules give the event as read - ``None`` for a vanished event; ``classify`` holds the guards
    of decision N, whatever the rules say."""
    if event is None:
        return None
    return classify(
        Event(
            type=EventType(event.type.value),
            title=event.subject,
            categories=event.categories,
            location=event.location,
            is_online_meeting=event.is_online_meeting,
            online_meeting_provider=event.online_meeting_provider,
        ),
        rules,
    )


async def _tag_master(
    client: GraphClient, target: _Target, event_id: str, category: str, writable: set[str]
) -> str | None:
    """Decision P: read the master again with its exceptions and decide on that read - still a master, still without
    a category, the same rule result - write, and read it once more. An exception whose categories differ from
    before the write, or that vanished, is the finding; nothing is written back. A read after the write that fails
    is the finding that nothing could be compared. In ``dry_run`` nothing was written, so nothing is read after it."""
    before = await client.get_event(event_id, with_exceptions=True)
    if before is None or before.type is not GraphEventType.SERIES_MASTER or _category(before, target.rules) != category:
        _left(target, "event_gone" if before is None else "event_changed")
        return None
    if not await _write(client, target, before, event_id, category, writable):
        return None

    try:
        after = await client.get_event(event_id, with_exceptions=True)
    except IntegrationError as exc:
        # Raised, the finding would be lost: the retry reads a tagged master and compares nothing.
        logger.warning(
            "calendar_exception_check_failed",
            kind=TAG_EVENT,
            mailbox_id=str(target.mailbox_id),
            error=type(exc).__name__,
        )
        return EXCEPTION_CATEGORY_UNCHECKED
    if after is None:
        return None
    now = _exceptions(after)
    if any(now.get(id_) != categories for id_, categories in _exceptions(before).items()):
        logger.warning("calendar_exception_category_changed", kind=TAG_EVENT, mailbox_id=str(target.mailbox_id))
        return EXCEPTION_CATEGORY_CHANGED
    return None


async def _write(
    client: GraphClient, target: _Target, event: TaggingEvent, event_id: str, category: str, writable: set[str]
) -> bool:
    """Set ``category`` as the event's only one; ``True`` if it was sent, ``False`` if ``dry_run`` only planned it.
    A rule that names no configured category or a ``manual`` one never reaches Graph (decision N): the settings and
    ``check_rules`` refuse it already, and this holds should either be bypassed."""
    if category not in writable:
        raise ValueError("a rule names a category that is not configured or is set by hand")
    fields = {
        "kind": TAG_EVENT,
        "mailbox_id": str(target.mailbox_id),
        "category": category,
        "event_type": event.type.value,
    }
    if await client.set_categories(event_id, [category]) is not None:
        # Decision V: the preview is this line, counted by category. The planned request is never logged.
        logger.info("calendar_tag_planned", **fields)
        return False
    logger.info("calendar_event_tagged", **fields)
    return True


def _exceptions(master: TaggingEvent) -> dict[str, tuple[str, ...]]:
    """A master's exceptions by id, as a read ``with_exceptions`` returns them - which guarantees the tuple."""
    assert master.exception_occurrences is not None, "a read with_exceptions holds the exceptions"
    return {exception.id: exception.categories for exception in master.exception_occurrences}


def _left(target: _Target, reason: str) -> None:
    logger.info("calendar_event_left", kind=TAG_EVENT, mailbox_id=str(target.mailbox_id), reason=reason)
