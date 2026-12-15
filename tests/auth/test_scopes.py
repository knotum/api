"""The scope vocabulary: which scopes stay with clients, which a Discord exchange may carry, and the `:own` forms
(AUTH-1, AUTH-3, AUTH-6, AUTH-7, AUTH-16)."""

from collections.abc import Iterable
from itertools import chain, combinations

import pytest

from app.core.auth import Scope
from app.core.auth.scopes import CLIENT_ONLY_SCOPES, VOUCHED_SCOPES, canonical, expand, format_scopes, parse_scopes


def test_client_only_scopes_are_exactly_the_pinned_ones():
    """A scope joins only on purpose, and then this pin changes with it."""
    assert CLIENT_ONLY_SCOPES == {Scope.AUTH_USERS_LOGIN, Scope.AUTH_USERS_EXCHANGE, Scope.BILLING_PAYMENT_READ}


def test_vouched_scopes_are_exactly_the_crm_scopes():
    """Decision R of the bot-decoupling spec: a scope joins only on purpose, and then this pin changes with it."""
    assert VOUCHED_SCOPES == {Scope.CRM_READ, Scope.CRM_READ_OWN, Scope.CRM_WRITE}


def test_a_vouched_scope_is_never_client_only_nor_an_account_auth_billing_or_calendar_scope():
    """Decision R of the bot-decoupling spec; a token the bot vouched for never moves money (billing spec, PD8) and
    never adds a mailbox (calendar-categories spec, decision K)."""
    assert VOUCHED_SCOPES.isdisjoint(CLIENT_ONLY_SCOPES)
    assert not any(scope.startswith(("account:", "auth:", "billing:", "calendar:")) for scope in VOUCHED_SCOPES)


@pytest.mark.parametrize(
    ("scopes", "expanded", "canonical_form"),
    [
        ({"crm:read"}, {"crm:read", "crm:read:own"}, {"crm:read"}),
        ({"crm:read", "crm:read:own"}, {"crm:read", "crm:read:own"}, {"crm:read"}),
        ({"crm:read:own"}, {"crm:read:own"}, {"crm:read:own"}),
        ({"auth:clients:manage"}, {"auth:clients:manage"}, {"auth:clients:manage"}),
    ],
)
def test_expand_adds_the_own_variant_and_canonical_drops_it_only_next_to_its_unqualified_scope(
    scopes: set[str], expanded: set[str], canonical_form: set[str]
):
    assert (expand(scopes), canonical(scopes)) == (expanded, canonical_form)


def test_canonical_and_expand_invert_each_other_on_every_subset_of_scope():
    members = list(Scope)
    subsets = chain.from_iterable(combinations(members, size) for size in range(len(members) + 1))

    for subset in map(frozenset, subsets):
        assert canonical(expand(subset)) == canonical(subset)
        assert expand(canonical(subset)) == expand(subset)


@pytest.mark.parametrize(
    ("value", "scopes"),
    [
        (" auth:clients:manage\tcrm:read  ", {"auth:clients:manage", "crm:read"}),
        # A `str` is split, anything else iterated - one scope is never taken apart character by character.
        ([Scope.AUTH_CLIENTS_MANAGE, " crm:read ", "", "  "], {"auth:clients:manage", "crm:read"}),
        (None, set()),
    ],
)
def test_parse_scopes_splits_a_string_iterates_anything_else_and_drops_empty_values(
    value: str | Iterable[str] | None, scopes: set[str]
):
    assert parse_scopes(value) == scopes


def test_format_scopes_sorts_and_joins_and_parse_scopes_reads_it_back():
    assert format_scopes({"crm:read", "auth:clients:manage"}) == "auth:clients:manage crm:read"
    assert parse_scopes(format_scopes({"crm:read", "auth:clients:manage"})) == {"auth:clients:manage", "crm:read"}
