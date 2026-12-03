"""Calendar settings (calendar-categories spec, decisions M and N, P0-4): nested under ``CALENDAR__``, the spec's
JSON by default, and a configuration that breaks a rule does not load - with an error that repeats no input."""

import json
import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.config import (
    DEFAULT_CALENDAR_CATEGORIES,
    DEFAULT_CALENDAR_RULES,
    MAX_RULE_TITLE_LENGTH,
    MAX_RULE_WILDCARDS,
    CalendarCategory,
    CalendarRule,
    CalendarSettings,
    Settings,
    check_rules,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
SPEC = REPO_ROOT / "docs/specs/calendar-categories.md"
VARIABLES = ("CALENDAR__CATEGORIES", "CALENDAR__RULES")
MARKER = "SyntheticMarker"
"""Stands in a refused input: no error may repeat it."""


@pytest.fixture
def clean_env(monkeypatch, tmp_path):
    """No ``CALENDAR__*`` variable, and a working directory without an env file: independent of the checkout."""
    for variable in VARIABLES:
        monkeypatch.delenv(variable, raising=False)
        monkeypatch.delenv(variable.lower(), raising=False)
    monkeypatch.chdir(tmp_path)
    return monkeypatch


def _spec_json() -> dict:
    """The JSON block of the spec's "Rules" section."""
    rules = SPEC.read_text().split("\n## Rules\n", 1)[1].split("\n## ", 1)[0]
    block = re.search(r"```json\n(.*?)\n```", rules, flags=re.DOTALL)
    assert block is not None
    return json.loads(block.group(1))


def _as_json(settings: CalendarSettings) -> dict:
    return {
        "categories": [category.model_dump(exclude_defaults=True) for category in settings.categories],
        "rules": [rule.model_dump(exclude_defaults=True) for rule in settings.rules],
    }


def _loads() -> list[CalendarSettings]:
    """Both ways the settings load: on their own and nested in the app's."""
    return [CalendarSettings(_env_file=None), Settings(_env_file=None).calendar]


# --- Defaults ---


def test_the_defaults_are_the_json_of_the_spec_in_its_order(clean_env):
    for settings in _loads():
        assert _as_json(settings) == _spec_json()
        assert settings.categories == DEFAULT_CALENDAR_CATEGORIES
        assert settings.rules == DEFAULT_CALENDAR_RULES


@pytest.mark.parametrize("variable", VARIABLES)
def test_an_empty_variable_means_the_default(clean_env, variable: str):
    clean_env.setenv(variable, "")

    for settings in _loads():
        assert _as_json(settings) == _spec_json()


def test_both_settings_are_read_as_json_under_their_prefix(clean_env):
    categories = [{"name": "Online", "color": "preset0"}, {"name": "Vor Ort", "color": "none"}]
    clean_env.setenv("CALENDAR__CATEGORIES", json.dumps(categories))
    clean_env.setenv(
        "CALENDAR__RULES",
        '[{"title": "vor ort: *", "phone": false, "category": "Vor Ort"},'
        ' {"title": "*", "location": "*discord.gg/*", "category": "Online"}]',
    )

    for settings in _loads():
        assert [category.name for category in settings.categories] == ["Online", "Vor Ort"]
        assert settings.rules == (
            CalendarRule(title="vor ort: *", phone=False, category="Vor Ort"),
            CalendarRule(title="*", location="*discord.gg/*", category="Online"),
        )


def test_an_empty_rule_list_loads(clean_env):
    clean_env.setenv("CALENDAR__RULES", "[]")

    for settings in _loads():
        assert settings.rules == ()


@pytest.mark.parametrize(
    "title",
    ["a" * MAX_RULE_TITLE_LENGTH, "*" * MAX_RULE_WILDCARDS, "*", "^mathe mit .+$", "[*]", " * mit * "],
    ids=["longest", "most-wildcards", "wildcard-alone", "regex-like-is-literal", "brackets", "spaces-around"],
)
def test_a_title_within_the_bounds_loads_as_written(title: str):
    assert CalendarRule(title=title, category="Teams").title == title


@pytest.mark.parametrize(
    "location",
    ["", "a" * MAX_RULE_TITLE_LENGTH, "*" * MAX_RULE_WILDCARDS, "*", "*discord.gg/*", " raum * "],
    ids=["empty", "longest", "most-wildcards", "wildcard-alone", "invite", "spaces-around"],
)
def test_a_location_within_the_bounds_loads_as_written(location: str):
    assert CalendarRule(title="*", location=location, category="Teams").location == location


def test_an_omitted_or_null_location_does_not_constrain():
    assert CalendarRule(title="*", category="Teams").location is None
    assert CalendarRule.model_validate({"title": "*", "location": None, "category": "Teams"}).location is None


# --- What does not load ---


CATEGORIES = '[{"name": "Teams", "color": "preset8"}, {"name": "Abgesagt", "color": "preset12", "manual": true}]'


def _rule(**fields: object) -> str:
    return json.dumps([{"title": f"{MARKER} mit *", "category": "Teams", **fields}])


SECOND_RULE_MANUAL = json.dumps([{"title": "a*", "category": "Teams"}, *json.loads(_rule(category="Abgesagt"))])


@pytest.mark.parametrize(
    ("categories", "rules", "error"),
    [
        (CATEGORIES, _rule(category="Abgesagt"), "rule 0 names a manual category"),
        (CATEGORIES, _rule(category="Discord"), "rule 0 names a category that is not configured"),
        (CATEGORIES, _rule(category="teams"), "rule 0 names a category that is not configured"),
        (CATEGORIES, _rule(category=""), "rules.0.category"),
        (CATEGORIES, _rule(title=f"*{MARKER}" * 9), "title holds more than 8 wildcards"),
        (CATEGORIES, _rule(title="*" * 9), "title holds more than 8 wildcards"),
        (CATEGORIES, _rule(title=MARKER * 20), "at most 200 characters"),
        (CATEGORIES, _rule(title=""), "at least 1 character"),
        (CATEGORIES, _rule(title=" \t "), "title is blank"),
        (CATEGORIES, _rule(title=None), "rules.0.title"),
        (CATEGORIES, _rule(teams="yes"), "rules.0.teams"),
        (CATEGORIES, _rule(phone=1), "rules.0.phone"),
        (CATEGORIES, _rule(location=f"*{MARKER}" * 9), "location holds more than 8 wildcards"),
        (CATEGORIES, _rule(location=MARKER * 20), "at most 200 characters"),
        (CATEGORIES, _rule(location=" \t "), "location is blank"),
        (CATEGORIES, _rule(location=1), "rules.0.location"),
        (CATEGORIES, _rule(location=[MARKER]), "rules.0.location"),
        (CATEGORIES, _rule(color="preset8"), "rules.0.color"),
        (CATEGORIES, _rule(), None),
        ('[{"name": "Teams", "color": "preset8"}, {"name": " teams ", "color": "preset0"}]', _rule(), "category 1"),
        ('[{"name": " ", "color": "preset8"}]', "[]", "categories.0.name"),
        ('[{"name": "Teams", "color": "preset25"}]', "[]", "categories.0.color"),
        ('[{"name": "Teams", "color": "Preset8"}]', "[]", "categories.0.color"),
        ('[{"name": "Teams", "color": "preset8", "rules": []}]', "[]", "categories.0.rules"),
        ('[{"name": "Teams", "color": "preset8", "manual": "true"}]', "[]", "categories.0.manual"),
        (f'{{"{MARKER}": 1}}', "[]", "categories"),
        (CATEGORIES, f"[{MARKER}]", "must be JSON"),
        (CATEGORIES, SECOND_RULE_MANUAL, "rule 1"),
    ],
    ids=[
        "manual-category",
        "unknown-category",
        "category-in-another-case",
        "empty-category",
        "title-with-more-than-8-wildcards",
        "title-of-9-wildcards",
        "title-too-long",
        "title-empty",
        "title-blank",
        "title-null",
        "teams-no-bool",
        "phone-no-bool",
        "location-with-more-than-8-wildcards",
        "location-too-long",
        "location-blank",
        "location-no-string",
        "location-a-list",
        "unknown-key-in-a-rule",
        "control-loads",
        "duplicate-names-in-any-case",
        "empty-category-name",
        "color-out-of-range",
        "color-in-another-case",
        "unknown-key-in-a-category",
        "manual-no-bool",
        "categories-no-list",
        "rules-no-json",
        "the-index-of-the-offending-rule",
    ],
)
def test_a_configuration_that_breaks_a_rule_does_not_load_and_its_error_repeats_no_input(
    clean_env, categories: str, rules: str, error: str | None
):
    clean_env.setenv("CALENDAR__CATEGORIES", categories)
    clean_env.setenv("CALENDAR__RULES", rules)

    for load in (lambda: CalendarSettings(_env_file=None), lambda: Settings(_env_file=None).calendar):
        if error is None:
            load()
            continue
        with pytest.raises(ValidationError) as raised:
            load()
        text = str(raised.value)
        assert error in text
        assert "input_value" not in text and MARKER not in text and MARKER not in repr(raised.value)


def test_check_rules_names_the_offending_rule_by_its_index():
    """The check a mailbox's own ``rules`` can be put through against ``CalendarSettings.categories``."""
    check_rules(DEFAULT_CALENDAR_RULES, DEFAULT_CALENDAR_CATEGORIES)
    check_rules((CalendarRule(title="physik *", teams=True, category="Teams"),), DEFAULT_CALENDAR_CATEGORIES)

    for category, error in (("Abgesagt", "a manual category"), ("Privat", "a category that is not configured")):
        rules = (CalendarRule(title="a*", category="Teams"), CalendarRule(title="b*", category=category))
        with pytest.raises(ValueError, match=f"^rule 1 names {error}$"):
            check_rules(rules, DEFAULT_CALENDAR_CATEGORIES)


def test_a_category_marked_manual_by_default_is_abgesagt():
    assert [category.name for category in DEFAULT_CALENDAR_CATEGORIES if category.manual] == ["Abgesagt"]
    assert CalendarCategory(name="Teams", color="preset8").manual is False


# --- .env.example ---


def test_the_example_env_file_lists_both_settings_with_their_defaults_and_nothing_else():
    example = (REPO_ROOT / ".env.example").read_text()
    listed = dict(re.findall(r"^#?CALENDAR__(\w+)=(.*)$", example, flags=re.MULTILINE))

    assert {name.lower() for name in listed} == set(CalendarSettings.model_fields)
    assert {name.lower(): json.loads(value) for name, value in listed.items()} == _spec_json()
    assert "takes that lesson out of billing" in " ".join(example.replace("#", " ").split())
