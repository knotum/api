"""Read and write models of the calendar API.

The read model is built by an explicit ``from_model`` mapper and never shows a subscription's secrets or the delta
state. The update model uses Pydantic's experimental ``MISSING`` sentinel, as billing's does: the endpoint passes
only the fields that were sent. No validation message repeats an address or a rule.
"""

import uuid
from datetime import datetime
from typing import Annotated, Self

from pydantic import AfterValidator, Field, StrictBool, StringConstraints
from pydantic.experimental.missing_sentinel import MISSING

from app.api.v1.common import ApiModel
from app.core.config import CalendarRule
from app.core.db import models
from app.services.calendar.mailboxes import require_known_categories, require_mailbox_address


def _storable_patterns(rules: list[CalendarRule]) -> list[CalendarRule]:
    """JSONB stores no NUL character, and the driver encodes no lone surrogate (which JSON can carry as an escape);
    a category is one of the configured names already. The message repeats no pattern."""
    for index, rule in enumerate(rules):
        if any(char == "\x00" or "\ud800" <= char <= "\udfff" for char in rule.title + (rule.location or "")):
            raise ValueError(f"rule {index} holds a character that cannot be stored")
    return rules


# Plain assignments inline the constraints at the field; a PEP 695 alias would become its own schema.
MailboxAddress = Annotated[
    str,
    StringConstraints(strip_whitespace=True),
    AfterValidator(require_mailbox_address),
    Field(examples=["lessons@example.org"]),
]
MailboxRules = Annotated[
    list[CalendarRule], AfterValidator(_storable_patterns), AfterValidator(require_known_categories)
]


class Mailbox(ApiModel):
    """A lesson mailbox: the events of its default calendar get their category by the rules."""

    id: uuid.UUID
    """ID of the mailbox."""
    address: str
    """The mailbox's e-mail address, as it was added."""
    active: bool
    """Whether the mailbox's events get their category; a mailbox is switched off, never deleted."""
    rules: list[CalendarRule] | None
    """The mailbox's own rules, in order, replacing the global ones; `null`: the global rules (`CALENDAR__RULES`);
    `[]`: no rule, so nothing is ever set for this mailbox."""
    subscription_expires_at: datetime | None
    """When the Graph subscription for the mailbox's events ends; `null` while there is none."""
    synced_at: datetime | None
    """When the last sync of the mailbox's calendar ended; `null` before the first."""
    created_at: datetime
    """When the mailbox was added."""
    updated_at: datetime
    """When the mailbox last changed."""

    @classmethod
    def from_model(cls, mailbox: models.Mailbox) -> Self:
        return cls(
            id=mailbox.id,
            address=mailbox.address,
            active=mailbox.active,
            rules=None if mailbox.rules is None else [CalendarRule.model_validate(rule) for rule in mailbox.rules],
            subscription_expires_at=mailbox.subscription_expires_at,
            synced_at=mailbox.synced_at,
            created_at=mailbox.created_at,
            updated_at=mailbox.updated_at,
        )


class MailboxCreateRequest(ApiModel):
    """Body of `POST /mailboxes`: a lesson mailbox to add, active. Add only a mailbox that exists for lessons:
    the knotum API reads its calendar and writes categories there."""

    address: MailboxAddress
    """The mailbox's e-mail address, in ASCII: a dot-atom local part and a domain of at least two labels. Surrounding
    whitespace is stripped; it is stored as given otherwise and compared ignoring case."""
    rules: MailboxRules | None = None
    """Rules that replace the global ones for this mailbox, in order; omit it for the global rules. A rule names a
    configured category that is not set by hand. `[]` is no rule: nothing is ever set for this mailbox."""


class MailboxUpdateRequest(ApiModel):
    """Body of `PATCH /mailboxes/{mailbox_id}`: only the fields that are sent change; an empty body changes nothing."""

    active: StrictBool | MISSING = MISSING
    """`false` switches the mailbox off, `true` on again."""
    rules: MailboxRules | None | MISSING = MISSING
    """Rules that replace the global ones, in order; `null` returns to the global rules, and `[]` is no rule: nothing
    is ever set for this mailbox."""
