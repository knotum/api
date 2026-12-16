"""Graph's calendars, events, subscriptions and categories as the knotum API reads them.

The models declare only what the import, billing's ``Abgesagt`` job, the tagging, the sync and the subscriptions
use and ignore the rest. Times arrive in UTC (the client asks for it) with seven fractional digits; ``originalStart``
may be missing or ``null``, an empty subject or location may be ``null`` too, and so may ``showAs`` - each reads as
its default (``showAs``: ``unknown``, also for a value outside Graph's six). A name, a subject and a location stay out
of ``repr``, and so does an id of the tagging's, the sync's and the subscriptions' models, a subscription's resource
and a delta link.
"""

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field
from pydantic.alias_generators import to_camel


class GraphModel(BaseModel):
    # A title holds a name: no validation error repeats an input, whether or not a caller chains the error.
    model_config = ConfigDict(
        alias_generator=to_camel, validate_by_name=True, extra="ignore", frozen=True, hide_input_in_errors=True
    )


def _utc(value: object) -> object:
    """A ``dateTimeTimeZone`` in UTC as an ISO instant; any other time zone is refused."""
    match value:
        case {"dateTime": str(moment), "timeZone": "UTC"}:
            return f"{moment}Z"
    raise ValueError("a time must be a dateTimeTimeZone in UTC")


def _or_empty(value: object) -> object:
    return "" if value is None else value


def _display_name(value: object) -> object:
    match value:
        case None:
            return ""
        case {"displayName": name}:
            return _or_empty(name)
        case {}:
            return ""
    return value


type UtcTime = Annotated[AwareDatetime, BeforeValidator(_utc)]
type Text = Annotated[str, BeforeValidator(_or_empty)]


class EmailAddress(GraphModel):
    """An ``emailAddress``: only its address is read, never its name."""

    address: str | None = Field(default=None, repr=False)


class Calendar(GraphModel):
    id: str = Field(repr=False)
    name: str = Field(repr=False)
    owner: EmailAddress | None = None


class DefaultCalendar(GraphModel):
    """A mailbox's default calendar as its identity check reads it: its id and its owner (decision T)."""

    id: str = Field(repr=False)
    owner: EmailAddress | None = None


class EventType(StrEnum):
    SINGLE_INSTANCE = "singleInstance"
    OCCURRENCE = "occurrence"
    EXCEPTION = "exception"
    SERIES_MASTER = "seriesMaster"


class ShowAs(StrEnum):
    """An event's free/busy status, Graph's ``showAs``."""

    FREE = "free"
    TENTATIVE = "tentative"
    BUSY = "busy"
    OOF = "oof"
    WORKING_ELSEWHERE = "workingElsewhere"
    UNKNOWN = "unknown"


def _show_as(value: object) -> ShowAs:
    """A value outside Graph's six - one Graph adds later, or ``null`` - reads as ``unknown``: never a failed read."""
    try:
        return ShowAs(value)
    except ValueError:
        return ShowAs.UNKNOWN


class CalendarEvent(GraphModel):
    """One occurrence of ``calendarView``: what the import needs of it."""

    id: str
    type: EventType
    series_master_id: str | None = None
    subject: Text = Field(default="", repr=False)
    """The title: ``<subject> mit <name>`` for a lesson."""
    start: UtcTime
    end: UtcTime
    original_start: AwareDatetime | None = None
    """The planned start of an occurrence of a series; missing or ``None`` for a single instance."""
    is_all_day: bool = False
    is_cancelled: bool = False
    is_online_meeting: bool = False
    categories: Annotated[tuple[str, ...], BeforeValidator(lambda value: () if value is None else value)] = ()
    location: Annotated[str, BeforeValidator(_display_name)] = Field(default="", repr=False)
    """The location's display name."""
    show_as: Annotated[ShowAs, BeforeValidator(_show_as)] = ShowAs.UNKNOWN
    """``tentative`` for an appointment that is not settled yet; a missing value reads as ``unknown``."""


class EventException(GraphModel):
    """An exception of a series as the tagging keeps it: its id and its categories, everything else dropped."""

    id: str = Field(repr=False)
    categories: tuple[str, ...]


class TaggingEvent(GraphModel):
    """One event as the tagging reads it (``get_event``): exactly what the rules and decision P need.

    ``categories``, ``isOnlineMeeting``, ``onlineMeetingProvider`` and ``location`` are required keys: a default for
    a missing one could hide a category, a Teams sign or a phone number and cause a write no later run corrects. A
    ``null`` provider or location - or an empty location object - reads as "none". ``subject`` and
    ``seriesMasterId`` may be missing. ``exception_occurrences`` is ``None`` unless the read expanded them.
    """

    id: str = Field(repr=False)
    type: EventType
    series_master_id: str | None = Field(default=None, repr=False)
    subject: Text = Field(default="", repr=False)
    categories: tuple[str, ...]
    is_online_meeting: bool
    online_meeting_provider: str | None
    location: Annotated[str, BeforeValidator(_display_name)] = Field(repr=False)
    """The location's display name."""
    exception_occurrences: tuple[EventException, ...] | None = None


def _display_name_or_unsaid(value: object) -> object:
    """A location's display name; ``None`` - "not said" - stays ``None``."""
    return None if value is None else _display_name(value)


class LessonEventCategories(GraphModel):
    """An event of billing's lesson calendar as ``lesson_event_categories`` reads it: its categories and its
    ``@odata.etag``, nothing else.

    ``categories`` is a required key: the write that follows replaces the whole list, so a default for a missing one
    would drop every category the event has. The etag is kept for the ``If-Match`` calendar-categories' SP-2 asks
    about; it stays out of ``repr``."""

    categories: tuple[str, ...]
    etag: str | None = Field(default=None, alias="@odata.etag", repr=False)


class DeltaEvent(GraphModel):
    """One item of ``calendarView/delta`` as the sync keeps it: a candidate, not a decision (decision R).

    The fields of ``TaggingEvent`` and nothing else. Only ``id`` and ``type`` are required: the delta may return an
    occurrence with few properties, and one such item must not fail the round. Every other field is ``None`` when
    Graph left it out - "not said", never "none" or ``false``: the tagging reads each candidate again, strictly.
    """

    id: str = Field(repr=False)
    type: EventType
    series_master_id: str | None = Field(default=None, repr=False)
    subject: str | None = Field(default=None, repr=False)
    categories: tuple[str, ...] | None = None
    is_online_meeting: bool | None = None
    online_meeting_provider: str | None = None
    location: Annotated[str | None, BeforeValidator(_display_name_or_unsaid)] = Field(default=None, repr=False)
    """The location's display name."""


@dataclass(frozen=True, slots=True)
class DeltaRound:
    """A round of ``calendarView/delta`` read to its end: the candidates and the link that starts the next round.

    The link holds a state token and the mailbox: it stays out of ``repr`` and is stored, never logged.
    """

    events: tuple[DeltaEvent, ...]
    delta_link: str = field(repr=False)


class Subscription(GraphModel):
    """A change-notification subscription as the knotum API keeps it: never its ``clientState``, which a listing does
    not return and the answer to a create repeats."""

    id: str = Field(repr=False)
    resource: str = Field(repr=False)
    """The subscribed resource; it names the mailbox."""
    notification_url: str
    expires_at: AwareDatetime = Field(alias="expirationDateTime")


class MasterCategory(GraphModel):
    """An entry of a mailbox's category list: its name and its colour (``none`` or ``preset0`` to ``preset24``)."""

    name: str = Field(alias="displayName", repr=False)
    color: str
