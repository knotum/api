"""The lesson mailboxes (calendar-categories spec, decision J): list, add, change, and ask for a sync.

Every write stores ``calendar.ensure_mailbox`` for its mailbox in its own transaction, so the job that brings Graph in
line exists once the write commits; a request that changes nothing is no write and stores none. An address is a
tutor's personal data: no message repeats it. The API validates its input with ``require_mailbox_address`` and
``require_known_categories`` from here; the jobs validate a mailbox's stored rules again with ``validated_rules``.
"""

import re
import uuid
from collections.abc import Sequence
from typing import Any

from pydantic import ConfigDict, TypeAdapter
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import CalendarCategory, CalendarRule, check_rules, get_settings
from app.core.db.models import Mailbox
from app.core.unset import UNSET, Unset
from app.services.jobs import queue

from . import jobs
from .errors import MailboxAlreadyExistsError, MailboxNotFoundError

# The longest e-mail address there is (RFC 5321); an ASCII address has as many octets as characters.
MAX_ADDRESS_LENGTH = 254
# A dot-atom address in ASCII: no leading, trailing or doubled dot in the local part; at least two domain labels of
# letters, digits and inner hyphens, without a trailing dot. ASCII only, so `lower()` - what `uq_mailbox_address_lower`
# compares - is casefolding, whatever the database's ctype. RFC 5322's atom less `#` (and `%`, `/`, `?`), which
# `MAILBOX_ADDRESS` refuses: every mailbox address is a valid `GRAPH__MAILBOX` too.
_ATOM = r"[A-Za-z0-9!$&'*+=^_`{|}~-]+"
_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?"
_ADDRESS = re.compile(rf"{_ATOM}(?:\.{_ATOM})*@{_LABEL}(?:\.{_LABEL})+", re.ASCII)
# No validation error repeats a stored rule, at any depth.
_RULES = TypeAdapter(list[CalendarRule], config=ConfigDict(hide_input_in_errors=True))


def require_mailbox_address(value: str) -> str:
    """Return ``value`` if it is one e-mail address in ASCII dot-atom form, or raise ``ValueError``. It fits
    ``MAILBOX_ADDRESS`` of the Graph settings, whose client quotes it into the request path. The message never
    repeats the value."""
    if len(value) > MAX_ADDRESS_LENGTH or not value.isascii() or not _ADDRESS.fullmatch(value):
        raise ValueError("Value must be one e-mail address")
    return value


def require_known_categories(rules: list[CalendarRule]) -> list[CalendarRule]:
    """Return ``rules`` if ``CalendarSettings`` would load them beside the configured categories (``check_rules``), or
    raise ``ValueError`` naming the rule by its index."""
    check_rules(rules, get_settings().calendar.categories)
    return rules


def validated_rules(stored: list[dict[str, Any]], categories: Sequence[CalendarCategory]) -> list[CalendarRule]:
    """A mailbox's own rules as its row holds them, validated as the mailbox routes validate them, against the
    categories configured now; the handlers (``tagging.py``, ``sync.py``) call it on every run. Raises pydantic's
    ``ValidationError`` or ``check_rules``' ``ValueError``; neither repeats a stored rule."""
    rules = _RULES.validate_python(stored)
    check_rules(rules, categories)
    return rules


async def list_mailboxes(session: AsyncSession, *, limit: int, offset: int) -> tuple[list[Mailbox], int]:
    """Return one page of the mailboxes by address, ignoring case, plus their number."""
    total = await session.scalar(select(func.count()).select_from(Mailbox))
    mailboxes = await session.scalars(
        select(Mailbox).order_by(func.lower(Mailbox.address), Mailbox.id).limit(limit).offset(offset)
    )
    return list(mailboxes), total or 0


async def get_mailbox(session: AsyncSession, mailbox_id: uuid.UUID, *, for_update: bool = False) -> Mailbox:
    mailbox = await session.get(Mailbox, mailbox_id, with_for_update=for_update)
    if mailbox is None:
        raise MailboxNotFoundError(f"No mailbox with id {mailbox_id}")
    return mailbox


async def create_mailbox(
    session: AsyncSession, *, address: str, rules: Sequence[CalendarRule] | None = None
) -> Mailbox:
    """Add an active mailbox with its own ``rules`` (``None``: the global rules) and store ``calendar.ensure_mailbox``.

    An address that equals a stored one but for case is ``MailboxAlreadyExistsError``. One statement decides, so of
    two racing requests one stores and the other gets the error, never a unique violation.
    """
    stored = (
        await session.scalars(
            insert(Mailbox)
            .values(address=address, rules=_stored_rules(rules))
            .on_conflict_do_nothing(index_elements=[func.lower(Mailbox.address)])
            .returning(Mailbox),
            execution_options={"populate_existing": True},
        )
    ).one_or_none()
    if stored is None:
        raise MailboxAlreadyExistsError("The address is taken, ignoring case")

    await _bring_in_line(session, stored)
    return stored


async def update_mailbox(
    session: AsyncSession,
    mailbox_id: uuid.UUID,
    *,
    active: bool | None = None,
    rules: Sequence[CalendarRule] | None | Unset = UNSET,
) -> Mailbox:
    """Change the given fields: ``None`` leaves ``active`` as it is, ``UNSET`` the rules, whose ``None`` clears the
    override. A field sent with its current value changes nothing, and neither does an empty body: no write, no job.

    The mailbox is locked first, so of two overlapping changes the second compares with what the first wrote.
    """
    mailbox = await get_mailbox(session, mailbox_id, for_update=True)
    sent: dict[str, Any] = {} if active is None else {"active": active}
    if rules is not UNSET:
        sent["rules"] = _stored_rules(rules)

    changes = {name: value for name, value in sent.items() if getattr(mailbox, name) != value}
    if not changes:
        return mailbox
    for name, value in changes.items():
        setattr(mailbox, name, value)

    await session.flush()
    await _bring_in_line(session, mailbox)
    await session.refresh(mailbox)
    return mailbox


async def request_sync(session: AsyncSession, mailbox_id: uuid.UUID) -> None:
    """Store ``calendar.sync`` for the mailbox. One inactive at the time of the request has no subscription to catch
    up with: nothing is stored, as for a notification that names one. A mailbox switched off after the job is stored
    is the job's to check when it runs."""
    mailbox = await get_mailbox(session, mailbox_id)
    if mailbox.active:
        await queue.enqueue_many(session, jobs.SYNC, [jobs.mailbox_job(mailbox.id)])


async def _bring_in_line(session: AsyncSession, mailbox: Mailbox) -> None:
    await queue.enqueue_many(session, jobs.ENSURE_MAILBOX, [jobs.mailbox_job(mailbox.id)])


def _stored_rules(rules: Sequence[CalendarRule] | None) -> list[dict[str, Any]] | None:
    """The rules as the JSONB column holds them: an omitted condition is left out."""
    return None if rules is None else [rule.model_dump(exclude_defaults=True) for rule in rules]
