"""A calendar configuration that breaks a rule stops the start, with an error that repeats no input (OPS-1, CAL-2,
DP-7; calendar-categories spec, decisions M and N)."""

import json

import pytest
from pydantic import ValidationError

from app.core.config import (
    DEFAULT_CALENDAR_CATEGORIES,
    DEFAULT_CALENDAR_RULES,
    CalendarRule,
    Settings,
    check_rules,
)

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


@pytest.mark.parametrize("variable", VARIABLES)
def test_an_empty_variable_means_the_default(clean_env, variable: str):
    """An env file with `CALENDAR__RULES=` must start with the spec's rules, not stop or tag nothing."""
    clean_env.setenv(variable, "")

    settings = Settings(_env_file=None).calendar
    assert settings.categories == DEFAULT_CALENDAR_CATEGORIES
    assert settings.rules == DEFAULT_CALENDAR_RULES


CATEGORIES = '[{"name": "Teams", "color": "preset8"}, {"name": "Abgesagt", "color": "preset12", "manual": true}]'


def _rule(**fields: object) -> str:
    return json.dumps([{"title": f"{MARKER} mit *", "category": "Teams", **fields}])


SECOND_RULE_MANUAL = json.dumps([{"title": "a*", "category": "Teams"}, *json.loads(_rule(category="Abgesagt"))])


@pytest.mark.parametrize(
    ("categories", "rules", "error"),
    [
        (CATEGORIES, _rule(), None),
        (CATEGORIES, _rule(category="Abgesagt"), "rule 0 names a manual category"),
        (CATEGORIES, SECOND_RULE_MANUAL, "rule 1"),
        (CATEGORIES, _rule(category="teams"), "rule 0 names a category that is not configured"),
        (CATEGORIES, _rule(title=f"*{MARKER}" * 9), "title holds more than 8 wildcards"),
        (CATEGORIES, _rule(title=MARKER * 20), "at most 200 characters"),
        (CATEGORIES, _rule(title=" \t "), "title is blank"),
        (CATEGORIES, _rule(location=f"*{MARKER}" * 9), "location holds more than 8 wildcards"),
        (CATEGORIES, _rule(location=" \t "), "location is blank"),
        (CATEGORIES, _rule(phone=1), "rules.0.phone"),
        (CATEGORIES, _rule(color="preset8"), "rules.0.color"),
        ('[{"name": "Teams", "color": "preset8"}, {"name": " teams ", "color": "preset0"}]', _rule(), "category 1"),
        ('[{"name": "Teams", "color": "preset25"}]', "[]", "categories.0.color"),
        ('[{"name": "Teams", "color": "Preset8"}]', "[]", "categories.0.color"),
        ('[{"name": " ", "color": "preset8"}]', "[]", "categories.0.name"),
        (
            '[{"name": "Teams", "color": "preset8"}, {"name": "Abgesagt", "color": "preset12", "manul": true}]',
            _rule(category="Abgesagt"),
            "categories.1.manul",
        ),
        (f'{{"{MARKER}": 1}}', "[]", "categories"),
        (CATEGORIES, f"[{MARKER}]", "must be JSON"),
    ],
    ids=[
        "control-starts",
        "manual-category",
        "the-index-of-the-offending-rule",
        "unknown-category",
        "title-with-more-than-8-wildcards",
        "title-too-long",
        "title-blank",
        "location-with-more-than-8-wildcards",
        "location-blank",
        "phone-no-bool",
        "unknown-key",
        "duplicate-names-in-any-case",
        "color-out-of-range",
        "color-in-another-case",
        "empty-category-name",
        "unknown-key-in-a-category",
        "categories-no-list",
        "rules-no-json",
    ],
)
def test_a_configuration_that_breaks_a_rule_stops_the_start_and_its_error_repeats_no_input(
    clean_env, categories: str, rules: str, error: str | None
):
    clean_env.setenv("CALENDAR__CATEGORIES", categories)
    clean_env.setenv("CALENDAR__RULES", rules)

    if error is None:
        Settings(_env_file=None)
        return
    with pytest.raises(ValidationError) as raised:
        Settings(_env_file=None)
    text = str(raised.value)
    assert error in text
    assert "input_value" not in text and MARKER not in text and MARKER not in repr(raised.value)


def test_a_mailboxs_own_rules_are_checked_against_the_categories_and_named_by_index():
    """The check a mailbox's stored ``rules`` go through on every run (CAL-2)."""
    check_rules(DEFAULT_CALENDAR_RULES, DEFAULT_CALENDAR_CATEGORIES)

    for category, error in (("Abgesagt", "a manual category"), ("Privat", "a category that is not configured")):
        rules = (CalendarRule(title="a*", category="Teams"), CalendarRule(title="b*", category=category))
        with pytest.raises(ValueError, match=f"^rule 1 names {error}$"):
            check_rules(rules, DEFAULT_CALENDAR_CATEGORIES)


def test_abgesagt_is_the_one_category_marked_manual_by_default():
    """No rule may set `Abgesagt` (goal 3) only because the default marks it manual; nothing else shows a lost mark
    before a rule writes it into a lesson calendar."""
    assert [category.name for category in DEFAULT_CALENDAR_CATEGORIES if category.manual] == ["Abgesagt"]
