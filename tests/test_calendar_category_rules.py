"""The category rules (calendar-categories spec, "Rules", decisions N and O, P0-4): which category an event gets, and
that the module stays pure. Every title and location is synthetic."""

import ast
from pathlib import Path
from typing import Any

import pytest

from app.core.config import DEFAULT_CALENDAR_RULES, RULE_WILDCARD, CalendarRule
from app.services.billing import calendar_rules as billing_rules
from app.services.calendar import rules as calendar_rules
from app.services.calendar.rules import (
    TAGGABLE,
    WILDCARD,
    Event,
    EventType,
    classify,
    is_phone_number,
    is_teams_meeting,
    matches,
)
from tests.test_billing_calendar_rules import FORBIDDEN_NAMES
from tests.test_billing_calendar_rules import _imports as _imported_names

REPO_ROOT = Path(__file__).resolve().parents[1]
RULES = REPO_ROOT / "app/services/calendar/rules.py"

LESSON = "Mathematik mit Max Mustermann"
FIRST_MEETING = "Kennenlernen mit Erika Mustermann"
TITLES = (LESSON, FIRST_MEETING)
"""A lesson and a first meeting: the rules treat both alike."""
PHONE = "030 23125"
DISCORD_LINK = "https://discord.gg/abc123"
TEAMS: dict[str, Any] = {"is_online_meeting": True, "online_meeting_provider": "teamsForBusiness"}
DISCORD: dict[str, Any] = {"location": DISCORD_LINK}
MEDIA: tuple[dict[str, Any], ...] = (DISCORD, TEAMS, {"location": PHONE})
"""A Discord, a Teams and a phone event."""


def _event(title: str | None = LESSON, *, type: EventType = EventType.SINGLE_INSTANCE, **fields) -> Event:
    return Event(type=type, title=title, **fields)


def _default(event: Event) -> str | None:
    return classify(event, DEFAULT_CALENDAR_RULES)


# --- One test per row of the table in "Rules", in its order (the `404` row is the job's, P0-9) ---


@pytest.mark.parametrize("type", [EventType.OCCURRENCE, EventType.EXCEPTION])
@pytest.mark.parametrize("fields", MEDIA, ids=["discord", "teams", "phone"])
def test_an_occurrence_or_an_exception_gets_nothing(type: EventType, fields: dict):
    assert _default(_event(type=type, **fields)) is None
    assert _default(_event(FIRST_MEETING, type=type)) is None


def test_only_a_single_instance_and_a_series_master_can_get_a_category():
    assert TAGGABLE == {EventType.SINGLE_INSTANCE, EventType.SERIES_MASTER}
    assert _default(_event(type=EventType.SERIES_MASTER, **DISCORD)) == "Discord"


@pytest.mark.parametrize(
    "categories",
    [("Discord",), ("telefon",), ("TEAMS",), ("Abgesagt",), ("abgesagt ",), ("Privat",), ("Teams", "Abgesagt")],
    ids=["configured", "other-case", "upper-case", "manual", "manual-other-case", "unknown-to-the-rules", "two"],
)
@pytest.mark.parametrize("type", [EventType.SINGLE_INSTANCE, EventType.SERIES_MASTER])
def test_an_event_with_any_category_gets_nothing(categories: tuple[str, ...], type: EventType):
    for fields in MEDIA:
        assert _default(_event(type=type, categories=categories, **fields)) is None
    assert _default(_event(FIRST_MEETING, type=type, categories=categories)) is None


@pytest.mark.parametrize(
    "title",
    [
        None,
        "",
        "   ",
        "Mathe",
        "Vorbereitung Klausur",
        "Mathe mit ",
        " mit Erika",
        "Mathemit Erika",
        "Kennenlernen",
        "Kennenlernen mit",
        "Kennenlernen mit ",
        "Mathe mit",
        "mit Erika",
        "Smith",
        "Treffen mittwoch",
        "Mathe mitErika",
        "Mathemit",
        "Mathe\tmit Erika",
        "Mathe mit\tErika",
        "Mathe\u00a0mit Erika",
        "Mathe mit\u2003Erika",
    ],
    ids=[
        "none",
        "empty",
        "blank",
        "subject-only",
        "no-mit",
        "no-name",
        "no-subject",
        "no-space",
        "first-meeting-only",
        "first-meeting-without-a-name",
        "first-meeting-with-a-trailing-space",
        "lesson-without-a-name",
        "lesson-without-a-subject",
        "mit-inside-a-word",
        "mit-at-the-start-of-a-word",
        "mit-joined-to-the-name",
        "mit-joined-to-the-subject",
        "tab-before-mit",
        "tab-after-mit",
        "non-breaking-space",
        "em-space",
    ],
)
def test_an_event_that_matches_no_rule_gets_nothing(title: str | None):
    for fields in MEDIA:
        assert _default(_event(title, **fields)) is None


# --- The default rules: one test per row of the maintainer's table (2026-12-04); a first meeting as a lesson ---


@pytest.mark.parametrize("title", TITLES)
def test_a_teams_meeting_gets_teams(title: str):
    assert _default(_event(title, **TEAMS)) == "Teams"
    assert _default(_event(title, is_online_meeting=True)) == "Teams"
    assert _default(_event(title, online_meeting_provider="teamsForBusiness", location="Raum 12")) == "Teams"


@pytest.mark.parametrize("title", TITLES)
@pytest.mark.parametrize("location", [PHONE, "+49 30 23125", " (030) 23125-0 "])
def test_a_phone_number_as_location_gets_telefon(title: str, location: str):
    assert _default(_event(title, location=location)) == "Telefon"


@pytest.mark.parametrize("title", TITLES)
def test_a_teams_meeting_with_a_phone_number_as_location_gets_teams(title: str):
    assert _default(_event(title, location=PHONE, **TEAMS)) == "Teams"
    assert _default(_event(title, location=PHONE, is_online_meeting=True)) == "Teams"


@pytest.mark.parametrize("title", TITLES)
def test_a_teams_meeting_with_a_discord_invite_as_location_gets_teams(title: str):
    """Not a row of the table: the order of the defaults decides it."""
    assert _default(_event(title, **DISCORD, **TEAMS)) == "Teams"


@pytest.mark.parametrize("title", TITLES)
@pytest.mark.parametrize(
    "location",
    [DISCORD_LINK, "discord.gg/abc123", "HTTPS://DISCORD.GG/ABC123", "Discord: https://discord.gg/abc123 (Kanal 2)"],
    ids=["link", "without-a-scheme", "upper-case", "inside-a-text"],
)
def test_a_location_that_holds_a_discord_invite_gets_discord(title: str, location: str):
    assert _default(_event(title, location=location)) == "Discord"


@pytest.mark.parametrize("title", TITLES)
@pytest.mark.parametrize("location", [None, "", "   ", "\t\n"], ids=["none", "empty", "spaces", "tab-and-newline"])
def test_an_empty_location_gets_no_category(title: str, location: str | None):
    assert _default(_event(title, location=location)) is None


@pytest.mark.parametrize("title", TITLES)
@pytest.mark.parametrize(
    "location",
    ["Raum 12", "Discord", "discord.gg", "https://discord.com/channels/1/2", "Musterstrasse 1, 10115 Berlin", "1234"],
    ids=["room", "the-word-discord", "discord-without-an-invite", "discord-channel-link", "address", "too-few-digits"],
)
def test_any_other_location_gets_no_category(title: str, location: str):
    assert _default(_event(title, location=location)) is None


def test_the_default_rules_name_teams_before_a_phone_number_and_discord_by_its_invite():
    assert [(rule.teams, rule.phone, rule.location, rule.category) for rule in DEFAULT_CALENDAR_RULES] == [
        (True, None, None, "Teams"),
        (None, True, None, "Telefon"),
        (None, None, "*discord.gg/*", "Discord"),
    ]
    assert {rule.title for rule in DEFAULT_CALENDAR_RULES} == {"* mit *"}


@pytest.mark.parametrize(
    "title",
    ["Mathe Mit Erika", "MATHE MIT ERIKA", "Kennenlernen  mit Erika", "Termin mit Zahnarzt", "Mathe mit Erika mit Max"],
    ids=["mit-capitalised", "upper-case", "two-spaces-before-mit", "any-title-of-the-convention", "two-mits"],
)
def test_any_title_of_the_convention_gets_a_lesson_rule(title: str):
    assert _default(_event(title, **DISCORD)) == "Discord"
    assert _default(_event(title, **TEAMS)) == "Teams"


def test_a_wildcard_crosses_a_newline_in_the_title():
    """The one difference to the regular expressions these defaults replaced, whose ``.`` stopped at a newline."""
    assert _default(_event("Mathe\nmit Erika", **DISCORD)) is None
    assert _default(_event("Mathe\nLK mit Erika", **DISCORD)) == "Discord"


# --- The title ---


@pytest.mark.parametrize("title", ["Kennenlernen mit Max", "Erstes Kennenlernen mit Max", "Kennenlerngespräch mit Max"])
def test_a_first_meeting_is_a_title_like_any_other(title: str):
    """No default rule reads the subject: a first meeting gets the category of its medium (the maintainer,
    2026-12-04)."""
    for fields in MEDIA:
        assert _default(_event(title, **fields)) == _default(_event(LESSON, **fields))


def test_the_title_is_compared_case_insensitively():
    assert _default(_event("MATHEMATIK MIT MAX", **DISCORD)) == "Discord"
    assert classify(_event("Physik mit Max"), (CalendarRule(title="PHYSIK *", category="Teams"),)) == "Teams"


@pytest.mark.parametrize("title", [f"  {FIRST_MEETING}", f"\t{FIRST_MEETING} ", f"\n{FIRST_MEETING}"])
def test_whitespace_around_the_title_does_not_hide_its_first_word(title: str):
    """Otherwise a pattern anchored at the start, such as ``kennenlernen mit *``, would miss it."""
    rules = (CalendarRule(title="kennenlernen mit *", category="Telefon"),)

    assert classify(_event(title), rules) == "Telefon"
    assert classify(_event(title, **TEAMS), rules) == "Telefon"


def test_a_pattern_must_match_the_whole_title():
    title = _event("Nachhilfe Physik mit Max")

    assert classify(title, (CalendarRule(title="physik", category="Teams"),)) is None
    assert classify(title, (CalendarRule(title="physik *", category="Teams"),)) is None
    assert classify(title, (CalendarRule(title="*physik*", category="Teams"),)) == "Teams"


def test_the_first_matching_rule_decides_and_the_order_is_the_configurations():
    first = CalendarRule(title="* mit *", category="Teams")
    second = CalendarRule(title="mathematik *", category="Discord")

    assert classify(_event(), (first, second)) == "Teams"
    assert classify(_event(), (second, first)) == "Discord"
    assert classify(_event(), ()) is None


@pytest.mark.parametrize(
    ("rule", "fields", "matches"),
    [
        ({}, {}, True),
        ({}, TEAMS, True),
        ({"teams": True}, {}, False),
        ({"teams": True}, TEAMS, True),
        ({"teams": False}, TEAMS, False),
        ({"phone": True}, {}, False),
        ({"phone": True}, {"location": PHONE}, True),
        ({"phone": False}, {"location": PHONE}, False),
        ({"phone": False}, {"location": "Raum 12"}, True),
        ({"teams": True, "phone": True}, {"location": PHONE, **TEAMS}, True),
        ({"teams": True, "phone": True}, {"location": PHONE}, False),
        ({"location": "*discord.gg/*"}, {}, False),
        ({"location": "*discord.gg/*"}, DISCORD, True),
        ({"location": "*discord.gg/*", "teams": True}, DISCORD, False),
        ({"location": "*discord.gg/*", "teams": True}, {**DISCORD, **TEAMS}, True),
        ({"location": ""}, {}, True),
        ({"location": ""}, {"location": "  "}, True),
        ({"location": ""}, DISCORD, False),
        ({"location": "", "phone": False}, {"location": None}, True),
        ({"location": PHONE, "phone": True}, {"location": PHONE}, True),
    ],
)
def test_an_omitted_condition_does_not_constrain_and_a_given_one_must_hold(rule: dict, fields: dict, matches: bool):
    rules = (CalendarRule(title="* mit *", category="Teams", **rule),)

    assert (classify(_event(**fields), rules) == "Teams") is matches


# --- The wildcard pattern ---


@pytest.mark.parametrize(
    ("pattern", "title", "matched"),
    [
        # No wildcard: the whole title, nothing more.
        ("mathe", "mathe", True),
        ("mathe", "Mathe ", False),
        ("mathe", "mathematik", False),
        ("mathe", "", False),
        # A prefix, a suffix, an infix.
        ("mathe*", "Mathe mit Erika", True),
        ("mathe*", "Mathe", True),
        ("mathe*", "Ma", False),
        ("*erika", "Mathe mit Erika", True),
        ("*erika", "Erika Mustermann", False),
        ("*mit*", "Mathe mit Erika", True),
        ("*mit*", "Mathe", False),
        # Several wildcards, in order.
        ("* mit * und *", "Mathe mit Erika und Max", True),
        ("* mit * und *", "Mathe und Erika mit Max", False),
        ("a*b*c", "abc", True),
        ("a*b*c", "axxbyyc", True),
        ("a*b*c", "acb", False),
        ("a**b", "ab", True),
        ("a**b", "axb", True),
        # The prefix and the suffix never overlap.
        ("ab*ba", "aba", False),
        ("ab*ba", "abba", True),
        ("ab*ab", "ab", False),
        ("a*a", "a", False),
        ("a*a", "aa", True),
        # A wildcard alone matches every title, the empty one too.
        ("*", "", True),
        ("*", "Mathe mit Erika", True),
        ("**", "", True),
        ("*", "\n", True),
        # Case and Unicode: both sides casefolded.
        ("MATHE MIT *", "mathe mit erika", True),
        ("strasse mit *", "Straße mit Max", True),
        ("straße mit *", "STRASSE mit Max", True),
        ("ÄRGER*", "ärger mit Erika", True),
        # A newline is a character like any other.
        ("* mit *", "Mathe\nmit Erika", False),
        ("*\n*", "Mathe\nmit Erika", True),
        ("* mit *", "Mathe\nLK mit Erika\nund Max", True),
        # Nothing else is a metacharacter.
        ("^mathe mit .+$", "Mathe mit Erika", False),
        ("^mathe mit .+$", "^Mathe mit .+$", True),
        ("[ab]?", "a", False),
        ("[ab]?", "[AB]?", True),
        ("\\*", "\\x", True),
        ("\\*", "x", False),
    ],
)
def test_the_pattern_matches_the_whole_title_with_wildcards(pattern: str, title: str, matched: bool):
    assert matches(pattern, title) is matched


def test_a_pattern_with_the_most_wildcards_on_a_long_title_of_near_matches_returns_at_once():
    """Backtracking would try every split of the title; the matcher searches each part once. The result is asserted,
    not a time: a regular expression of this shape would not end within a run."""
    title = "a " * 5_000
    pattern = "*a *a *a *a *a *a *a *b"

    assert pattern.count(WILDCARD) == 8
    assert len(title) == 10_000
    assert matches(pattern, title) is False
    assert matches(pattern, title + "b") is True
    assert matches("*" + "a*" * 7, title) is True


@pytest.mark.parametrize(
    ("pattern", "location", "matched"),
    [
        # The whole location, stripped and casefolded.
        ("*discord.gg/*", DISCORD_LINK, True),
        ("*discord.gg/*", f"  {DISCORD_LINK.upper()}\n", True),
        ("discord.gg/*", DISCORD_LINK, False),
        ("https://discord.gg/*", DISCORD_LINK, True),
        ("raum 12", "Raum 12", True),
        ("raum 12", "Raum 12a", False),
        ("raum *", " Raum 12 ", True),
        # The empty pattern: only an empty location.
        ("", None, True),
        ("", "", True),
        ("", " \t ", True),
        ("", "Raum 12", False),
        # A wildcard alone: any location, an empty one too.
        ("*", None, True),
        ("*", "Raum 12", True),
    ],
)
def test_a_location_pattern_matches_the_whole_stripped_location(pattern: str, location: str | None, matched: bool):
    rules = (CalendarRule(title="*", location=pattern, category="Teams"),)

    assert (classify(_event(location=location), rules) == "Teams") is matched


def test_the_settings_and_the_matcher_agree_on_the_wildcard():
    assert RULE_WILDCARD == WILDCARD


# --- Decision O: either sign of a Teams meeting is enough ---


@pytest.mark.parametrize(
    ("fields", "teams"),
    [
        ({"is_online_meeting": True}, True),
        ({"online_meeting_provider": "teamsForBusiness"}, True),
        (TEAMS, True),
        ({}, False),
        ({"online_meeting_provider": "unknown"}, False),
        ({"online_meeting_provider": "skypeForBusiness"}, False),
        ({"location": "Microsoft Teams-Besprechung"}, False),
    ],
    ids=["online-meeting", "provider", "both", "neither", "unknown-provider", "skype", "teams-location-only"],
)
def test_either_sign_of_a_teams_meeting_is_enough(fields: dict, teams: bool):
    event = _event(**fields)

    assert is_teams_meeting(event) is teams
    assert _default(event) == ("Teams" if teams else None)


# --- The phone condition is billing's definition ---


LOCATIONS = (
    # Phone numbers
    "030 23125",
    "+49 30 23125",
    "030/23125-0",
    " (030) 23125 ",
    "12345",
    "+123456789012345",
    # No phone numbers
    "",
    "   ",
    "Microsoft Teams-Besprechung",
    "Raum 12",
    "1.204",
    "1234",
    "Discord",
    "Musterstrasse 1, 10115 Berlin",
    "Tel. 030 23125",
    "Raum 10115",
    "1234567890123456",
    "+49 1512 3456 7890 12",
    "++49 30 23125",
    "030 23125 +",
    "\u0660\u0663\u0660 23125",
    # Whitespace: billing strips any around the number and allows only the space inside it.
    "\t030 23125\n",
    " 030 23125 ",
    "030.23125",
    "030\t23125",
    "030\u00a023125",
)
BILLING_ANSWERS = {"\t030 23125\n": True, " 030 23125 ": True, "030.23125": False, "030\t23125": False}
BILLING_ANSWERS["030\u00a023125"] = False


@pytest.mark.parametrize("location", LOCATIONS)
def test_the_phone_condition_agrees_with_billing(location: str):
    assert is_phone_number(location) is billing_rules.is_phone_number(location)


def test_the_shared_locations_hold_phone_numbers_and_others():
    assert {is_phone_number(location) for location in LOCATIONS} == {True, False}
    assert {location: billing_rules.is_phone_number(location) for location in BILLING_ANSWERS} == BILLING_ANSWERS


def test_both_definitions_of_a_phone_number_are_the_same_expression_and_bound():
    assert calendar_rules._PHONE_NUMBER.pattern == billing_rules._PHONE_NUMBER.pattern
    assert calendar_rules._PHONE_NUMBER.flags == billing_rules._PHONE_NUMBER.flags
    assert calendar_rules._PHONE_DIGITS == billing_rules._PHONE_DIGITS


def test_a_location_that_is_no_phone_number_is_no_phone():
    assert _default(_event(location="Tel. 030 23125", **TEAMS)) == "Teams"
    assert _default(_event(location="Tel. 030 23125")) is None
    assert _default(_event(location="1234")) is None


# --- Personal data ---


@pytest.mark.parametrize("categories", [None, ["Discord"], [], "Discord"], ids=["none", "list", "empty-list", "str"])
def test_an_event_refuses_categories_that_are_no_tuple(categories: object):
    """A ``None`` would read as "no category": the guard of decision N must not fail open."""
    with pytest.raises(TypeError, match="tuple"):
        Event(type=EventType.SINGLE_INSTANCE, title=LESSON, categories=categories)  # ty: ignore[invalid-argument-type]


def test_a_teams_meeting_is_a_bool_whatever_the_fields_hold():
    assert is_teams_meeting(Event(type=EventType.SINGLE_INSTANCE, is_online_meeting=1)) is True  # ty: ignore[invalid-argument-type]
    assert is_teams_meeting(Event(type=EventType.SINGLE_INSTANCE, is_online_meeting=0)) is False  # ty: ignore[invalid-argument-type]


def test_no_event_shows_its_title_or_location_in_its_repr():
    event = _event("Mathe mit Jonas Probe", location=PHONE, categories=("Discord",))

    assert "Jonas" not in repr(event) and "23125" not in repr(event)


# --- Pure: no session, no network, no clock, no logging ---


# Exactly what the module imports; a new import is a decision this list records.
ALLOWED_IMPORTS = {
    "re",
    "collections.abc.Iterable",
    "dataclasses.dataclass",
    "dataclasses.field",
    "enum.StrEnum",
    "typing.Protocol",
}


def _impurities(source: str, *, package: str = "app.services.calendar") -> list[str]:
    """What makes the module impure: an import outside ``ALLOWED_IMPORTS`` - SQLAlchemy, ``app.core``, an
    integration, the job queue, another domain, ``socket``, ``logging``, ``time``, ``datetime`` - and every use of
    billing's ``FORBIDDEN_NAMES`` (a clock, a dynamic import, a file, the console). The limits of a static check are
    billing's (``_impurities`` in ``tests/test_billing_calendar_rules.py``)."""
    found = sorted(_imported_names(source, package=package) - ALLOWED_IMPORTS)
    for node in ast.walk(ast.parse(source)):
        match node:
            case ast.Attribute(attr=name) | ast.Name(id=name) | ast.Constant(value=str(name)) if (
                name in FORBIDDEN_NAMES
            ):
                found.append(f"{name} at line {node.lineno}")
    return found


def test_the_category_rules_are_pure():
    assert _impurities(RULES.read_text()) == []


@pytest.mark.parametrize(
    "source",
    [
        "import sqlalchemy",
        "from sqlalchemy.ext.asyncio import AsyncSession",
        "from app.core.db import Database",
        "from app.core.config import CalendarRule",
        "from app.core.logging import get_logger",
        "from app.integrations.graph import client",
        "from app.services.jobs import queue",
        "from app.services.billing.calendar_rules import is_phone_number",
        "from . import jobs",
        "import httpx",
        "import socket",
        "import logging",
        "import structlog",
        "import time",
        "from datetime import datetime\ndatetime.now()",
        "import datetime",
        "from datetime import date\ndate.today()",
        "import asyncio\nasyncio.get_running_loop().time()",
        "__import__('socket')",
        "from importlib import import_module",
        "print('x')",
        "open('x')",
    ],
)
def test_the_purity_check_catches_every_form(source: str):
    assert _impurities(source)


def test_the_purity_check_lets_the_modules_own_imports_pass():
    allowed = (
        "import re\nfrom collections.abc import Iterable\nfrom dataclasses import dataclass, field\n"
        "from enum import StrEnum\nfrom typing import Protocol"
    )

    assert _impurities(allowed) == []
