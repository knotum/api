"""Role scopes: `admin` is stored and carries the operator scopes, the derived roles add none, and no role carries a
client-only scope (AUTH-7, AUTH-8)."""

import pytest

from app.core.auth.roles import ROLE_SCOPES, STORED_ROLES, Role, scopes_for
from app.core.auth.scopes import CLIENT_ONLY_SCOPES
from app.core.db.models import UserAccountRoleName

ADMIN_SCOPES = {
    "crm:read",
    "crm:write",
    "auth:users:manage",
    "auth:clients:manage",
    "auth:discord-links:read",
    "billing:read",
    "billing:write",
    "calendar:manage",
}


def test_role_scopes_has_an_entry_for_every_role():
    """``scopes_for`` indexes ``ROLE_SCOPES`` without a default: a ``Role`` added without an entry
    would be a bare ``KeyError`` at token issuance."""
    assert set(ROLE_SCOPES) == set(Role)


@pytest.mark.parametrize(
    ("roles", "scopes"),
    [
        ([], {"account:self", "crm:read:own"}),
        ([Role.STUDENT, Role.TUTOR, Role.GUARDIAN], {"account:self", "crm:read:own"}),
        ([Role.TUTOR, Role.ADMIN], {"account:self", "crm:read:own"} | ADMIN_SCOPES),
    ],
    ids=["no-role", "derived-roles-add-none", "admin"],
)
def test_a_persons_role_scopes_are_the_base_and_every_roles_scopes(roles: list[Role], scopes: set[str]):
    assert scopes_for(roles) == scopes


def test_no_role_carries_client_only_scopes():
    """Client-only scopes never reach a person's token: they are neither in the scopes every user
    holds nor in any role's scopes."""
    assert not CLIENT_ONLY_SCOPES & scopes_for(Role)


def test_stored_roles_are_the_values_of_the_stored_role_enum():
    """``STORED_ROLES`` (the mapping) and ``UserAccountRoleName`` (the table's enum) state one fact twice."""
    assert {role.value for role in STORED_ROLES} == {role.value for role in UserAccountRoleName}
