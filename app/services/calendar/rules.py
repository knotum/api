"""Which category an event of a lesson calendar gets, or none (calendar-categories spec, "Rules").

Pure: plain data in, plain data out - no session, no network, no clock, no logging (architecture test). ``classify``
takes an ``Event`` and the validated rules (``CalendarRule`` in ``app/core/config.py``, the one definition of a rule
and of its validation, is a ``Rule``). A title and a location hold personal data: nothing here logs, and no ``repr``
carries either.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol

WILDCARD = "*"
"""In a rule's title or location, any run of characters, also none; every other character is literal."""
TEAMS_PROVIDER = "teamsForBusiness"
"""The ``onlineMeetingProvider`` of a Teams meeting."""

# Billing's definition of a phone number (`is_phone_number` in `app/services/billing/calendar_rules.py`), written a
# second time since the calendar domain imports no other; a test ties the two together. An optional leading `+`,
# then only digits, spaces and `/ ( ) -`, with 5 to 15 digits.
_PHONE_NUMBER = re.compile(r"\+?[0-9 /()-]+")
_PHONE_DIGITS = range(5, 16)


class EventType(StrEnum):
    """Graph's ``event.type``."""

    SINGLE_INSTANCE = "singleInstance"
    OCCURRENCE = "occurrence"
    EXCEPTION = "exception"
    SERIES_MASTER = "seriesMaster"


TAGGABLE = frozenset({EventType.SINGLE_INSTANCE, EventType.SERIES_MASTER})
"""Only these get a category; an occurrence or an exception never does (decision N)."""


@dataclass(frozen=True)
class Event:
    """An event as the rules read it."""

    type: EventType
    title: str | None = field(default=None, repr=False)
    """The ``subject``; ``None`` when it has none."""
    categories: tuple[str, ...] = ()
    location: str | None = field(default=None, repr=False)
    """The location's display name."""
    is_online_meeting: bool = False
    online_meeting_provider: str | None = None

    def __post_init__(self) -> None:
        # A `None` or a list would read as "no category" or pass unchecked: the guard of decision N must not fail open.
        if not isinstance(self.categories, tuple):
            raise TypeError("An event's categories are a tuple")


class Rule(Protocol):
    """What ``classify`` reads of a rule."""

    @property
    def title(self) -> str: ...
    @property
    def teams(self) -> bool | None: ...
    @property
    def phone(self) -> bool | None: ...
    @property
    def location(self) -> str | None: ...
    @property
    def category(self) -> str: ...


def classify(event: Event, rules: Iterable[Rule]) -> str | None:
    """The category the event gets, or ``None``. The guards come first and hold whatever the rules say (decision N):
    only a single instance or a series master, and only one without any category. Then the first matching rule
    decides."""
    if event.type not in TAGGABLE:
        return None
    if event.categories:
        return None

    # Stripped: a title that starts with a space still starts with its first word, and a location of spaces is empty.
    title = (event.title or "").strip()
    location = (event.location or "").strip()
    teams = is_teams_meeting(event)
    phone = is_phone_number(location)
    for rule in rules:
        if (
            matches(rule.title, title)
            and _holds(rule.teams, teams)
            and _holds(rule.phone, phone)
            and (rule.location is None or matches(rule.location, location))
        ):
            return rule.category
    return None


def matches(pattern: str, text: str) -> bool:
    """Whether the pattern matches the whole text - a title or a location -, both casefolded: ``*`` is any run of
    characters (a newline included), also none; every other character is literal. ``*`` alone matches every text, the
    empty one too, and the empty pattern only the empty text.

    No regular expression and no backtracking: the parts between the wildcards are found left to right, each searched
    once from where the previous one ended - the leftmost place is always right when ``*`` is the only
    metacharacter - so nothing is tried twice, whatever the pattern.
    """
    text = text.casefold()
    parts = pattern.casefold().split(WILDCARD)
    if len(parts) == 1:
        return text == parts[0]

    first, *middle, last = parts
    if not text.startswith(first):
        return False

    position = len(first)
    for part in middle:
        found = text.find(part, position)
        if found < 0:
            return False
        position = found + len(part)
    # The last part may not overlap what came before it: `ab*ba` does not match `aba`.
    return len(text) - position >= len(last) and text.endswith(last)


def is_teams_meeting(event: Event) -> bool:
    """Either sign is enough: ``isOnlineMeeting``, or Teams as the provider (decision O)."""
    return bool(event.is_online_meeting or event.online_meeting_provider == TEAMS_PROVIDER)


def is_phone_number(location: str) -> bool:
    """Whether a location is a phone number: see ``_PHONE_NUMBER``."""
    text = location.strip()
    return _PHONE_NUMBER.fullmatch(text) is not None and sum(char.isdigit() for char in text) in _PHONE_DIGITS


def _holds(wanted: bool | None, actual: bool) -> bool:
    """An omitted condition does not constrain."""
    return wanted is None or wanted is actual
