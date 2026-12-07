"""What generated clients rely on in the CRM part of `openapi.json` (API-5)."""

from typing import Any

import pytest

from app.main import app


@pytest.fixture(scope="module")
def schema() -> dict[str, Any]:
    return app.openapi()


def test_the_union_members_differ_in_their_required_fields(schema: dict[str, Any]):
    """The generated client ignores the discriminator and tries the members in order."""
    person = set(schema["components"]["schemas"]["PersonDetail"]["required"])
    company = set(schema["components"]["schemas"]["CompanyDetail"]["required"])

    assert person - company
    assert company - person


def test_every_party_list_item_carries_a_required_updated_at(schema: dict[str, Any]):
    """Bot-decoupling P0-6: the party list and the other side of a relation carry the pull signal."""
    item = schema["components"]["schemas"]["PartyListItem"]

    assert "updated_at" in item["required"]
    assert (item["properties"]["updated_at"]["type"], item["properties"]["updated_at"]["format"]) == (
        "string",
        "date-time",
    )
    assert schema["components"]["schemas"]["RelationResponse"]["properties"]["party"]["$ref"] == (
        "#/components/schemas/PartyListItem"
    )
