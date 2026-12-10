"""The category rules (calendar-categories spec, "Rules", decisions N and O, P0-4): which category an event gets; that
the module stays pure is `tests/test_architecture.py`'s. Every title and location is synthetic."""

from typing import Any

import pytest

from app.core.config import DEFAULT_CALENDAR_RULES, CalendarRule
from app.services.billing import calendar_rules as billing_rules
from app.services.calendar import rules as calendar_rules
from app.services.calendar.rules import Event, EventType, classify, is_phone_number, matches

LESSON = "Mathematik mit Max Mustermann"
PHONE = "030 23125"
DISCORD_LINK = "https://discord.gg/abc123"
TEAMS: dict[str, Any] = {"is_online_meeting": True, "online_meeting_provider": "teamsForBusiness"}
DISCORD: dict[str, Any] = {"location": DISCORD_LINK}
MEDIA: tuple[tuple[dict[str, Any], str], ...] = (
    (DISCORD, "Discord"),
    (TEAMS, "Teams"),
    ({"location": PHONE}, "Telefon"),
)
"""A Discord, a Teams and a phone event, each with the category the default rules give it."""


def _event(title: str | None = LESSON, *, type: EventType = EventType.SINGLE_INSTANCE, **fields) -> Event:
    return Event(type=type, title=title, **fields)


def _default(event: Event) -> str | None:
    return classify(event, DEFAULT_CALENDAR_RULES)


# --- Decision N: the guards that hold whatever the rules say ---


@pytest.mark.parametrize(
    ("type", "taggable"),
    [
        (EventType.SINGLE_INSTANCE, True),
        (EventType.SERIES_MASTER, True),
        (EventType.OCCURRENCE, False),
        (EventType.EXCEPTION, False),
    ],
)
def test_only_a_single_instance_or_a_series_master_gets_a_category(type: EventType, taggable: bool):
    for fields, category in MEDIA:
        assert _default(_event(type=type, **fields)) == (category if taggable else None)


@pytest.mark.parametrize(
    "categories",
    [("Discord",), ("Abgesagt",), ("Privat",), ("Teams", "Abgesagt")],
    ids=["configured", "manual", "unknown-to-the-rules", "two"],
)
@pytest.mark.parametrize("type", [EventType.SINGLE_INSTANCE, EventType.SERIES_MASTER])
def test_an_event_with_any_category_gets_nothing(categories: tuple[str, ...], type: EventType):
    for fields, _ in MEDIA:
        assert _default(_event(type=type, categories=categories, **fields)) is None


# --- The default rules: one row per row of the maintainer's table (2026-12-04), and their order ---


@pytest.mark.parametrize(
    ("fields", "category"),
    [
        pytest.param(TEAMS, "Teams", id="teams"),
        pytest.param({"is_online_meeting": True}, "Teams", id="teams-by-the-online-meeting-flag"),
        pytest.param(
            {"online_meeting_provider": "teamsForBusiness", "location": "Raum 12"}, "Teams", id="teams-by-provider"
        ),
        pytest.param({"online_meeting_provider": "skypeForBusiness"}, None, id="another-provider"),
        pytest.param({"location": "Microsoft Teams-Besprechung"}, None, id="teams-only-in-the-location"),
        pytest.param({"location": PHONE}, "Telefon", id="phone"),
        pytest.param({"location": "+49 30 23125"}, "Telefon", id="phone-international"),
        pytest.param({"location": " (030) 23125-0 "}, "Telefon", id="phone-padded"),
        pytest.param({"location": PHONE, **TEAMS}, "Teams", id="teams-before-phone"),
        pytest.param({**DISCORD, **TEAMS}, "Teams", id="teams-before-discord"),
        pytest.param(DISCORD, "Discord", id="discord-invite"),
        pytest.param({"location": "discord.gg/abc123"}, "Discord", id="discord-without-a-scheme"),
        pytest.param({"location": "HTTPS://DISCORD.GG/ABC123"}, "Discord", id="discord-upper-case"),
        pytest.param(
            {"location": "Discord: https://discord.gg/abc123 (Kanal 2)"}, "Discord", id="discord-inside-a-text"
        ),
        pytest.param({}, None, id="no-location"),
        pytest.param({"location": "\t\n"}, None, id="blank-location"),
        pytest.param({"location": "Raum 12"}, None, id="room"),
        pytest.param({"location": "Discord"}, None, id="the-word-discord"),
        pytest.param({"location": "discord.gg"}, None, id="discord-without-an-invite"),
        pytest.param({"location": "https://discord.com/channels/1/2"}, None, id="discord-channel-link"),
        pytest.param({"location": "Musterstrasse 1, 10115 Berlin"}, None, id="address"),
        pytest.param({"location": "Tel. 030 23125"}, None, id="no-phone-number"),
    ],
)
def test_the_default_rules_give_the_category_of_the_medium(fields: dict[str, Any], category: str | None):
    """Decision O: either sign of a Teams meeting is enough; Teams comes first, then a phone number, then Discord."""
    assert _default(_event(**fields)) == category


@pytest.mark.parametrize(
    ("title", "matched"),
    [
        pytest.param("Mathe Mit Erika", True, id="mit-capitalised"),
        pytest.param("MATHE MIT ERIKA", True, id="upper-case"),
        pytest.param("Kennenlernen  mit Erika", True, id="two-spaces-before-mit"),
        pytest.param("Termin mit Zahnarzt", True, id="any-title-of-the-convention"),
        pytest.param("Mathe mit Erika mit Max", True, id="two-mits"),
        # No default rule reads the subject: a first meeting gets the category of its medium (the maintainer,
        # 2026-12-04).
        pytest.param("Kennenlernen mit Max", True, id="first-meeting"),
        pytest.param("Erstes Kennenlernen mit Max", True, id="first-meeting-with-a-prefix"),
        # A wildcard crosses a newline: the one difference to the regular expressions these defaults replaced.
        pytest.param("Mathe\nLK mit Erika", True, id="newline-inside-a-wildcard"),
        pytest.param("Mathe\nmit Erika", False, id="newline-before-mit"),
        pytest.param(None, False, id="none"),
        pytest.param("", False, id="empty"),
        pytest.param("   ", False, id="blank"),
        pytest.param("Mathe", False, id="subject-only"),
        pytest.param("Mathe mit ", False, id="no-name"),
        pytest.param(" mit Erika", False, id="no-subject"),
        pytest.param("Mathemit Erika", False, id="mit-joined-to-the-subject"),
        pytest.param("Mathe mitErika", False, id="mit-joined-to-the-name"),
        pytest.param("Smith", False, id="mit-inside-a-word"),
        pytest.param("Mathe\tmit Erika", False, id="tab-before-mit"),
        pytest.param("Mathe mit Erika", False, id="non-breaking-space"),
    ],
)
def test_the_default_rules_take_any_title_of_the_convention_and_nothing_else(title: str | None, matched: bool):
    for fields, category in MEDIA:
        assert _default(_event(title, **fields)) == (category if matched else None)


# --- A rule ---


def test_the_first_matching_rule_decides_and_the_order_is_the_configurations():
    first = CalendarRule(title="* mit *", category="Teams")
    second = CalendarRule(title="mathematik *", category="Discord")

    assert classify(_event(), (first, second)) == "Teams"
    assert classify(_event(), (second, first)) == "Discord"
    assert classify(_event(), ()) is None


@pytest.mark.parametrize(
    ("pattern", "title", "matched"),
    [
        pytest.param("physik", "Nachhilfe Physik mit Max", False, id="whole-title"),
        pytest.param("physik *", "Nachhilfe Physik mit Max", False, id="anchored-at-the-start"),
        pytest.param("*physik*", "Nachhilfe Physik mit Max", True, id="infix"),
        # Whitespace around the title does not hide its first word from a pattern anchored at the start.
        pytest.param("kennenlernen mit *", "  Kennenlernen mit Erika", True, id="leading-spaces"),
        pytest.param("kennenlernen mit *", "\tKennenlernen mit Erika ", True, id="tab-and-trailing-space"),
        pytest.param("kennenlernen mit *", "\nKennenlernen mit Erika", True, id="leading-newline"),
    ],
)
def test_a_title_pattern_matches_the_whole_stripped_title(pattern: str, title: str, matched: bool):
    rules = (CalendarRule(title=pattern, category="Teams"),)

    assert (classify(_event(title), rules) == "Teams") is matched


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
        ({"location": "*discord.gg/*", "teams": True}, DISCORD, False),
        ({"location": "*discord.gg/*", "teams": True}, {**DISCORD, **TEAMS}, True),
        ({"location": "", "phone": False}, {"location": None}, True),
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
        # A prefix, a suffix, an infix.
        ("mathe*", "Mathe", True),
        ("mathe*", "Ma", False),
        ("*erika", "Mathe mit Erika", True),
        ("*erika", "Erika Mustermann", False),
        ("*mit*", "Mathe", False),
        # Several wildcards, in order.
        ("* mit * und *", "Mathe mit Erika und Max", True),
        ("* mit * und *", "Mathe und Erika mit Max", False),
        ("a*b*c", "acb", False),
        ("a**b", "ab", True),
        # The prefix and the suffix never overlap.
        ("ab*ba", "aba", False),
        ("ab*ba", "abba", True),
        ("a*a", "a", False),
        # A wildcard alone matches every title, the empty one too.
        ("*", "", True),
        # Case and Unicode: both sides casefolded.
        ("MATHE MIT *", "mathe mit erika", True),
        ("strasse mit *", "Straße mit Max", True),
        ("ÄRGER*", "ärger mit Erika", True),
        # A newline is a character like any other.
        ("* mit *", "Mathe\nmit Erika", False),
        ("* mit *", "Mathe\nLK mit Erika\nund Max", True),
        # Nothing else is a metacharacter.
        ("^mathe mit .+$", "Mathe mit Erika", False),
        ("[ab]?", "a", False),
        ("[ab]?", "[AB]?", True),
        ("\\*", "\\x", True),
    ],
)
def test_the_pattern_matches_the_whole_title_with_wildcards(pattern: str, title: str, matched: bool):
    assert matches(pattern, title) is matched


def test_a_pattern_with_the_most_wildcards_on_a_long_title_of_near_matches_returns_at_once():
    """Backtracking would try every split of the title; the matcher searches each part once. The result is asserted,
    not a time: a regular expression of this shape would not end within a run."""
    title = "a " * 5_000

    assert matches("*a *a *a *a *a *a *a *b", title) is False
    assert matches("*a *a *a *a *a *a *a *b", title + "b") is True
    assert matches("*" + "a*" * 7, title) is True


@pytest.mark.parametrize(
    ("pattern", "location", "matched"),
    [
        # The whole location, stripped and casefolded.
        ("*discord.gg/*", f"  {DISCORD_LINK.upper()}\n", True),
        ("discord.gg/*", DISCORD_LINK, False),
        ("raum 12", "Raum 12a", False),
        ("raum *", " Raum 12 ", True),
        # The empty pattern: only an empty location.
        ("", None, True),
        ("", " \t ", True),
        ("", "Raum 12", False),
        # A wildcard alone: any location, an empty one too.
        ("*", None, True),
    ],
)
def test_a_location_pattern_matches_the_whole_stripped_location(pattern: str, location: str | None, matched: bool):
    rules = (CalendarRule(title="*", location=pattern, category="Teams"),)

    assert (classify(_event(location=location), rules) == "Teams") is matched


# --- The phone condition is billing's definition ---


@pytest.mark.parametrize(
    ("location", "phone"),
    [
        ("030 23125", True),
        ("+49 30 23125", True),
        ("030/23125-0", True),
        (" (030) 23125 ", True),
        ("12345", True),
        ("+123456789012345", True),
        ("\t030 23125\n", True),
        ("", False),
        ("1234", False),
        ("1234567890123456", False),
        ("Tel. 030 23125", False),
        ("++49 30 23125", False),
        ("030 23125 +", False),
        ("030.23125", False),
        ("030\t23125", False),
        ("030 23125", False),
        ("٠٣٠ 23125", False),
    ],
)
def test_a_phone_number_is_the_same_for_the_calendar_and_billing(location: str, phone: bool):
    assert is_phone_number(location) is phone
    assert billing_rules.is_phone_number(location) is phone


def test_both_definitions_of_a_phone_number_are_the_same_expression_and_bound():
    """The calendar domain imports no other, so it writes billing's definition a second time."""
    assert calendar_rules._PHONE_NUMBER.pattern == billing_rules._PHONE_NUMBER.pattern
    assert calendar_rules._PHONE_NUMBER.flags == billing_rules._PHONE_NUMBER.flags
    assert calendar_rules._PHONE_DIGITS == billing_rules._PHONE_DIGITS


# --- Personal data ---


@pytest.mark.parametrize("categories", [None, ["Discord"], "Discord"], ids=["none", "list", "str"])
def test_an_event_refuses_categories_that_are_no_tuple(categories: object):
    """A ``None`` would read as "no category": the guard of decision N must not fail open."""
    with pytest.raises(TypeError, match="tuple"):
        Event(type=EventType.SINGLE_INSTANCE, title=LESSON, categories=categories)  # ty: ignore[invalid-argument-type]


def test_no_event_shows_its_title_or_location_in_its_repr():
    event = _event("Mathe mit Jonas Probe", location=PHONE, categories=("Discord",))

    assert "Jonas" not in repr(event) and "23125" not in repr(event)
