"""The identity check: no calendar is read before the client's calendar is confirmed in the client's mailbox.

The app holds Exchange RBAC for its mailboxes only, no directory permission, so a mailbox is confirmed through a
calendar's owner. Billing's client confirms the calendar named ``GRAPH__CALENDAR_NAME``: it must exist once among
the calendars of ``GRAPH__MAILBOX`` and be owned by it (``verify_calendar``). A client for a mailbox row confirms the
mailbox's default calendar: its owner must be the row's address (``verify_default_calendar``, decision T of the
calendar-categories spec). Both fail closed - on a calendar read that fails, a missing or ambiguous calendar, a
missing owner and another owner. Their messages name the settings or "the mailbox", never a mailbox, a calendar name
or an id.
"""

from collections.abc import Awaitable, Callable

from app.integrations.errors import IdentityCheckError, IntegrationError

from .models import Calendar, DefaultCalendar


async def verify_calendar(read_calendars: Callable[[], Awaitable[list[Calendar]]], *, mailbox: str, name: str) -> str:
    """The id of the lesson calendar, once it is confirmed to be ``name`` in ``mailbox``."""
    try:
        calendars = await read_calendars()
    except IntegrationError as exc:
        # No chaining: the cause may carry the remote system's message.
        raise IdentityCheckError(
            f"the calendars of GRAPH__MAILBOX could not be read ({type(exc).__name__})", status=exc.status
        ) from None
    matches = [calendar for calendar in calendars if calendar.name == name]
    if len(matches) != 1:
        raise IdentityCheckError(f"GRAPH__CALENDAR_NAME names {len(matches)} calendars of GRAPH__MAILBOX, not one")
    owner = matches[0].owner
    if owner is None or not owner.address:
        raise IdentityCheckError("the calendar named GRAPH__CALENDAR_NAME has no owner")
    if owner.address.casefold() != mailbox.casefold():
        raise IdentityCheckError(
            "the calendar named GRAPH__CALENDAR_NAME belongs to another mailbox than GRAPH__MAILBOX"
        )
    return matches[0].id


async def verify_default_calendar(
    read_default_calendar: Callable[[], Awaitable[DefaultCalendar]], *, mailbox: str
) -> str:
    """The id of the mailbox's default calendar, once its owner is confirmed to be ``mailbox``."""
    try:
        calendar = await read_default_calendar()
    except IntegrationError as exc:
        # No chaining: the cause may carry the remote system's message.
        raise IdentityCheckError(
            f"the default calendar of the mailbox could not be read ({type(exc).__name__})", status=exc.status
        ) from None
    owner = calendar.owner
    if owner is None or not owner.address:
        raise IdentityCheckError("the default calendar of the mailbox has no owner")
    if owner.address.casefold() != mailbox.casefold():
        raise IdentityCheckError("the default calendar of the mailbox belongs to another address")
    return calendar.id
