"""`resolve_token_scopes`: a token's scopes are the client's grants, narrowed by every ceiling and the request
(AUTH-6)."""

import pytest

from app.services.auth.errors import InvalidClientScopeError
from app.services.auth.scopes import resolve_token_scopes

STUDENT = frozenset({"account:self", "crm:read:own"})
"""The role scopes of a student: a ceiling."""
NONE: frozenset[str] = frozenset()


@pytest.mark.parametrize(
    ("requested", "granted", "ceilings", "expected"),
    [
        pytest.param(NONE, {"auth:clients:manage", "crm:read"}, [], {"auth:clients:manage", "crm:read"}, id="all"),
        pytest.param({"crm:read:own"}, {"crm:read"}, [], {"crm:read:own"}, id="own-of-a-grant"),
        pytest.param({"crm:read", "crm:read:own"}, {"crm:read"}, [], {"crm:read"}, id="both-forms-canonical"),
        pytest.param(
            NONE, {"account:self", "crm:read", "crm:write"}, [STUDENT], {"account:self", "crm:read:own"}, id="ceiling"
        ),
        pytest.param(NONE, {"crm:read", "crm:write"}, [STUDENT], {"crm:read:own"}, id="ceiling-own-form"),
        # A person whose role scopes hold `crm:read` gets `crm:read:own` from a client that delegates only that.
        pytest.param(NONE, {"crm:read:own"}, [{"crm:read"}], {"crm:read:own"}, id="unqualified-ceiling"),
        # On refresh the session's `crm:read` is a ceiling; narrowing the token to `crm:read:own` stays within it.
        pytest.param({"crm:read:own"}, {"crm:read"}, [{"crm:read"}], {"crm:read:own"}, id="own-request-in-ceiling"),
        pytest.param(
            NONE,
            {"account:self", "crm:read", "crm:write"},
            [{"account:self", "crm:read", "crm:write"}, {"account:self"}],
            {"account:self"},
            id="every-ceiling",
        ),
        pytest.param(
            {"account:self"}, {"account:self", "crm:read", "crm:write"}, [STUDENT], {"account:self"}, id="request"
        ),
    ],
)
def test_the_token_gets_the_grants_within_every_ceiling_and_the_request(
    requested: set[str], granted: set[str], ceilings: list[set[str]], expected: set[str]
):
    assert resolve_token_scopes(requested=requested, granted=granted, ceilings=ceilings) == expected


@pytest.mark.parametrize(
    ("requested", "granted", "ceilings", "detail"),
    [
        pytest.param({"crm:write"}, {"crm:read"}, [], "Requested scopes are not granted", id="not-granted"),
        pytest.param(NONE, NONE, [], "Client has no active scope grants", id="no-grants"),
        # The client holds grants, only none within the ceiling - the audit detail must not claim it has none.
        pytest.param(
            NONE,
            {"auth:clients:manage"},
            [STUDENT],
            "Client grants and ceilings have no scope in common",
            id="grants-outside-the-ceiling",
        ),
        # The client holds the scope, the ceiling refuses it - the audit detail must say which.
        pytest.param(
            {"crm:read"},
            {"account:self", "crm:read", "crm:write"},
            [STUDENT],
            "Requested scopes exceed the ceiling",
            id="request-beyond-the-ceiling",
        ),
    ],
)
def test_more_or_nothing_is_invalid_scope_with_the_audit_detail_naming_why(
    requested: set[str], granted: set[str], ceilings: list[set[str]], detail: str
):
    with pytest.raises(InvalidClientScopeError, match=f"^{detail}$"):
        resolve_token_scopes(requested=requested, granted=granted, ceilings=ceilings)
