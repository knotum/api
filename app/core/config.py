import json
import re
from collections.abc import Callable, Sequence
from functools import lru_cache
from typing import Annotated, Self

from knotum_core.config import CoreSettings
from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StringConstraints,
    model_validator,
)
from pydantic_core import PydanticUseDefault
from pydantic_settings import NoDecode, SettingsConfigDict

from app.integrations.alerts.config import AlertSettings
from app.integrations.graph.config import GraphSettings
from app.integrations.sevdesk.config import SevdeskSettings

from .auth.config import AuthSettings
from .db.config import DatabaseSettings
from .logging import LoggingSettings

_WHOLE_NUMBER = re.compile(r"-?[0-9]+", re.ASCII)
_PLAIN_ITEM = re.compile(r"[A-Za-z0-9._-]+", re.ASCII)


def _whole_number(value: object) -> object:
    """A whole number written as digits - as a variable holds it - as an ``int``; anything else as it is, for
    ``StrictInt`` to refuse: lax parsing would take ``32.00`` or ``32.0`` as 32."""
    return int(value) if isinstance(value, str) and _WHOLE_NUMBER.fullmatch(value) else value


type WholeNumber = Annotated[StrictInt, BeforeValidator(_whole_number)]


def _comma_separated(value: object) -> object:
    """A list written as a variable holds it - ``1000,1001`` - as its stripped, non-empty items; anything else as it
    is. ``NoDecode`` keeps the environment's value a string instead of JSON."""
    if isinstance(value, str):
        return frozenset(item for part in value.split(",") if (item := part.strip()))
    return value


def _plain_items(items: frozenset[str]) -> frozenset[str]:
    """Every item letters, digits, ``.``, ``_`` or ``-``: a list written otherwise - as JSON, quoted, with a space
    inside an item - fails the load instead of matching nothing. The message never repeats an item."""
    if not all(_PLAIN_ITEM.fullmatch(item) for item in items):
        raise ValueError("write the items comma-separated, each of letters, digits, '.', '_' or '-' only")
    return items


type CommaSeparated = Annotated[
    frozenset[str], NoDecode, BeforeValidator(_comma_separated), AfterValidator(_plain_items)
]


class BillingSettings(CoreSettings):
    """Billing settings (``BILLING__*``); every one has a default."""

    default_rate_cents_per_hour: WholeNumber = Field(default=3000, ge=0, multiple_of=4)
    """The rate of a lesson without its own rate and of a student without one (billing spec, decision E). Rule G holds
    here as in the database: cents per hour divisible by 4, so every quarter hour is a whole cent."""
    paypal_blocked_customer_numbers: CommaSeparated = Field(default=frozenset(), repr=False)
    """The sevDesk customer numbers that may not pay by PayPal, comma-separated (billing spec, decision K). Read only
    by the payment-request lookup, compared exactly, and never logged; a malformed list fails the load."""

    # A refused list must not repeat a customer number.
    model_config = SettingsConfigDict(env_prefix="BILLING__", hide_input_in_errors=True)


# Plain assignments, not `type` aliases: `CalendarRule` is part of the API contract, and an alias would become a named
# component of `openapi.json`.
CategoryName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
type CategoryColor = Annotated[str, StringConstraints(pattern=r"^(?:none|preset(?:1?[0-9]|2[0-4]))$")]
"""One of Graph's ``categoryColor`` values: ``none`` or ``preset0`` to ``preset24``."""
MAX_RULE_TITLE_LENGTH = 200
MAX_RULE_WILDCARDS = 8
RULE_WILDCARD = "*"


class CalendarCategory(BaseModel):
    """A category of the lesson calendars, with its colour (calendar-categories spec, "Rules")."""

    # A stored value is validated again on every read: no error repeats it.
    model_config = ConfigDict(extra="forbid", frozen=True, use_attribute_docstrings=True, hide_input_in_errors=True)

    name: CategoryName
    color: CategoryColor
    manual: StrictBool = False
    """Set by a person only: no rule may name it (decision N)."""


def _rule_pattern(field: str) -> Callable[[str], str]:
    """The checks of a rule's wildcard pattern beyond its length: not blank - whether it may be empty is the field's
    length - and at most ``MAX_RULE_WILDCARDS`` wildcards. The messages repeat nothing of the pattern."""

    def check(pattern: str) -> str:
        if pattern and not pattern.strip():
            raise ValueError(f"{field} is blank")
        if pattern.count(RULE_WILDCARD) > MAX_RULE_WILDCARDS:
            raise ValueError(f"{field} holds more than {MAX_RULE_WILDCARDS} wildcards")
        return pattern

    return check


RuleTitle = Annotated[
    str, Field(min_length=1, max_length=MAX_RULE_TITLE_LENGTH), AfterValidator(_rule_pattern("title"))
]
"""A wildcard pattern (``matches`` in ``app/services/calendar/rules.py``): ``*`` is any run of characters, every
other character literal, compared casefolded with the whole title. No regular expression: one can hold the jobs
worker's loop for seconds on a short title."""
RuleLocation = Annotated[str, Field(max_length=MAX_RULE_TITLE_LENGTH), AfterValidator(_rule_pattern("location"))]
"""A wildcard pattern like ``RuleTitle``, compared with the whole location; unlike a title it may be empty, which
matches only an event without a location."""


class CalendarRule(BaseModel):
    """A rule that gives a calendar event its category. Rules are tried in order; the first whose title pattern and
    conditions all hold decides, and an event no rule matches keeps no category. An omitted condition does not
    constrain."""

    # Applied by `classify` in app/services/calendar/rules.py. A mailbox's stored rules are validated again on every
    # read: no error repeats them.
    model_config = ConfigDict(extra="forbid", frozen=True, use_attribute_docstrings=True, hide_input_in_errors=True)

    title: RuleTitle
    """A pattern matched against the whole title, stripped and ignoring case: `*` stands for any run of characters,
    also none, every other character for itself. 1 to 200 characters, at most 8 `*`, not blank."""
    teams: StrictBool | None = None
    """`true`: the event must be a Teams meeting - an online meeting, or one with Teams as its provider; `false`: it
    must not be one."""
    phone: StrictBool | None = None
    """`true`: the event's location must be a phone number - an optional leading `+`, then only digits, spaces and
    `/ ( ) -`, with 5 to 15 digits; `false`: it must not be one."""
    location: RuleLocation | None = None
    """A pattern like `title`, matched against the whole location, stripped and ignoring case; `""` matches only an
    event without a location. At most 200 characters and 8 `*`; empty, but not blank."""
    category: CategoryName
    """The category the rule sets: a configured one that is not set by hand."""


def check_rules(rules: Sequence[CalendarRule], categories: Sequence[CalendarCategory]) -> None:
    """Refuse a rule that names a category ``categories`` lacks - spelled as configured, since the rule's spelling is
    what is written - or a ``manual`` one (decision N). The error names the rule by its index only."""
    by_name = {category.name: category for category in categories}
    for index, rule in enumerate(rules):
        category = by_name.get(rule.category)
        if category is None:
            raise ValueError(f"rule {index} names a category that is not configured")
        if category.manual:
            raise ValueError(f"rule {index} names a manual category")


def _json_or_default(value: object) -> object:
    """A variable's JSON decoded, an empty one the default. The error repeats nothing of the input."""
    if value == "":
        raise PydanticUseDefault
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            raise ValueError("must be JSON") from None
    return value


type JsonSetting[T] = Annotated[T, NoDecode, BeforeValidator(_json_or_default)]

_LESSON_TITLE = "* mit *"
DEFAULT_CALENDAR_CATEGORIES = (
    CalendarCategory(name="Discord", color="preset4"),
    CalendarCategory(name="Teams", color="preset8"),
    CalendarCategory(name="Telefon", color="preset7"),
    CalendarCategory(name="Abgesagt", color="preset12", manual=True),
)
DEFAULT_CALENDAR_RULES = (
    CalendarRule(title=_LESSON_TITLE, teams=True, category="Teams"),
    CalendarRule(title=_LESSON_TITLE, phone=True, category="Telefon"),
    CalendarRule(title=_LESSON_TITLE, location="*discord.gg/*", category="Discord"),
)
"""The maintainer's rules (calendar-categories spec, "Rules"): a Teams meeting before a phone number; a title of the
convention whose medium none of them shows keeps no category."""


class CalendarSettings(CoreSettings):
    """Calendar settings (``CALENDAR__*``, JSON): the categories and the ordered rules (decision M). Both have
    defaults; a configuration that breaks a rule of ``CalendarCategory``, ``CalendarRule`` or ``check_rules`` does
    not load."""

    categories: JsonSetting[tuple[CalendarCategory, ...]] = DEFAULT_CALENDAR_CATEGORIES
    rules: JsonSetting[tuple[CalendarRule, ...]] = DEFAULT_CALENDAR_RULES

    model_config = SettingsConfigDict(env_prefix="CALENDAR__", hide_input_in_errors=True)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        names: set[str] = set()
        for index, category in enumerate(self.categories):
            if (name := category.name.casefold()) in names:
                raise ValueError(f"category {index} repeats a name")
            names.add(name)
        check_rules(self.rules, self.categories)
        return self


class Settings(CoreSettings):
    # The settings hold secrets (the database URL, the sevDesk token, the alert URL): no validation error repeats an
    # input.
    model_config = SettingsConfigDict(hide_input_in_errors=True)

    auth: AuthSettings
    db: DatabaseSettings
    logging: LoggingSettings = Field(default_factory=LoggingSettings)
    # Nested settings come from this class's sources; the default reads no env file of its own.
    sevdesk: SevdeskSettings = Field(default_factory=lambda: SevdeskSettings(_env_file=None))
    graph: GraphSettings = Field(default_factory=lambda: GraphSettings(_env_file=None))
    billing: BillingSettings = Field(default_factory=lambda: BillingSettings(_env_file=None))
    alerts: AlertSettings = Field(default_factory=lambda: AlertSettings(_env_file=None))
    calendar: CalendarSettings = Field(default_factory=lambda: CalendarSettings(_env_file=None))


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings.from_env()
