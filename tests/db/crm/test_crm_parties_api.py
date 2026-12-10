"""`/persons`, `/companies` and `GET /parties/{party_id}` against the real database."""

import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db.models import ContactInfo

pytestmark = pytest.mark.db

EMAIL = {"type": "email", "value": "max.mustermann@example.com", "label": "private"}
PHONE = {"type": "phone", "value": "0151234567"}


async def _create_person(client: AsyncClient, **body) -> dict:
    response = await client.post("/persons", json={"firstname": "Max", "lastname": "Mustermann", **body})
    assert response.status_code == 201, response.text
    return response.json()


async def _create_company(client: AsyncClient, **body) -> dict:
    response = await client.post("/companies", json={"name": "Musterfirma GmbH", **body})
    assert response.status_code == 201, response.text
    return response.json()


# --- create and read ---


@pytest.mark.parametrize(
    ("collection", "body", "expected"),
    [
        (
            "persons",
            {"firstname": "Max", "lastname": "Mustermann"},
            {
                "type": "person",
                "display_name": "Max Mustermann",
                "firstname": "Max",
                "lastname": "Mustermann",
                "student": None,
                "tutor": None,
            },
        ),
        (
            "companies",
            {"name": "Musterfirma GmbH"},
            {"type": "company", "display_name": "Musterfirma GmbH", "name": "Musterfirma GmbH"},
        ),
    ],
    ids=["person", "company"],
)
async def test_create_answers_201_with_the_detail_its_location_reads(
    client: AsyncClient, collection: str, body: dict, expected: dict
):
    response = await client.post(f"/{collection}", json={**body, "contact_infos": [PHONE, EMAIL]})

    assert response.status_code == 201
    detail = response.json()
    assert detail == {
        **expected,
        "id": detail["id"],
        "contact_infos": [
            {"id": detail["contact_infos"][0]["id"], **EMAIL},
            # Sent in its national form, answered - and stored - in E.164.
            {"id": detail["contact_infos"][1]["id"], "type": "phone", "value": "+49151234567", "label": None},
        ],
        "created_at": detail["created_at"],
        "updated_at": detail["updated_at"],
    }
    assert detail["created_at"] and detail["updated_at"]
    location = response.headers["location"]
    assert location == f"/api/v1/crm/parties/{detail['id']}"
    assert (await client.get(f"http://testserver{location}")).json() == detail


async def test_get_party_of_an_unknown_id_is_404(client: AsyncClient):
    response = await client.get(f"/parties/{uuid.uuid4()}")

    assert response.status_code == 404
    assert response.json() == {"detail": "Party not found", "code": "party_not_found"}


# --- update ---


@pytest.mark.parametrize(
    ("collection", "body", "changed"),
    [
        ("persons", {"lastname": "  Musterfrau "}, {"lastname": "Musterfrau", "display_name": "Max Musterfrau"}),
        ("persons", {"firstname": " Erika\t"}, {"firstname": "Erika", "display_name": "Erika Mustermann"}),
        (
            "persons",
            {"firstname": "Erika", "lastname": "Musterfrau"},
            {"firstname": "Erika", "lastname": "Musterfrau", "display_name": "Erika Musterfrau"},
        ),
        ("companies", {"name": " Musterfirma AG "}, {"name": "Musterfirma AG", "display_name": "Musterfirma AG"}),
    ],
    ids=["lastname", "firstname", "both", "company name"],
)
async def test_update_changes_only_the_fields_that_are_sent(
    client: AsyncClient, collection: str, body: dict, changed: dict
):
    create = _create_person if collection == "persons" else _create_company
    party = await create(client, contact_infos=[EMAIL])

    response = await client.patch(f"/{collection}/{party['id']}", json=body)

    assert response.status_code == 200
    expected = {**party, **changed, "updated_at": response.json()["updated_at"]}
    assert response.json() == expected
    assert (await client.get(f"/parties/{party['id']}")).json() == expected


PERSON_NOT_FOUND = {"detail": "Person not found", "code": "person_not_found"}
COMPANY_NOT_FOUND = {"detail": "Company not found", "code": "company_not_found"}


@pytest.mark.parametrize(
    ("collection", "target", "expected"),
    [
        ("persons", "company", PERSON_NOT_FOUND),
        ("persons", "unknown", PERSON_NOT_FOUND),
        ("companies", "person", COMPANY_NOT_FOUND),
        ("companies", "unknown", COMPANY_NOT_FOUND),
    ],
)
async def test_update_of_a_party_of_the_other_type_or_an_unknown_id_is_404(
    client: AsyncClient, collection: str, target: str, expected: dict
):
    match target:
        case "company":
            target_id = (await _create_company(client))["id"]
        case "person":
            target_id = (await _create_person(client))["id"]
        case _:
            target_id = str(uuid.uuid4())

    response = await client.patch(f"/{collection}/{target_id}", json={})

    assert (response.status_code, response.json()) == (404, expected)


# --- nested contact infos ---


async def test_an_email_is_stored_lowercased_and_a_phone_without_whitespace(client: AsyncClient, session: AsyncSession):
    person = await _create_person(
        client,
        contact_infos=[
            {"type": "email", "value": "  Max.Mustermann@Example.COM "},
            {"type": "phone", "value": " +49 151 234 567\t"},
        ],
    )

    stored = (await session.execute(select(ContactInfo.type, ContactInfo.value))).all()
    assert sorted((type.value, value) for type, value in stored) == [
        ("email", "max.mustermann@example.com"),
        ("phone", "+49151234567"),
    ]
    assert [info["value"] for info in person["contact_infos"]] == ["max.mustermann@example.com", "+49151234567"]
