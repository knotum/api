"""What the CRM request models refuse before a service runs: no database needed, so no DB test repeats it."""

import pytest
from pydantic import BaseModel, ValidationError

from app.api.v1.crm.schemas import (
    CompanyCreateRequest,
    CompanyUpdateRequest,
    ContactInfoCreateRequest,
    ContactInfoUpdateRequest,
    PersonCreateRequest,
    PersonUpdateRequest,
    StudentRoleRequest,
    SubjectUpdateRequest,
    TutorRoleRequest,
)

PERSON = {"firstname": "Max", "lastname": "Mustermann"}


def _refused_fields(model: type[BaseModel], body: dict) -> set[object]:
    with pytest.raises(ValidationError) as refused:
        model.model_validate(body)
    return {error["loc"][0] for error in refused.value.errors()}


@pytest.mark.parametrize(
    ("model", "body", "field"),
    [
        (PersonCreateRequest, {**PERSON, "firstname": "   "}, "firstname"),
        (PersonCreateRequest, {**PERSON, "lastname": ""}, "lastname"),
        (CompanyCreateRequest, {"name": "x" * 201}, "name"),
        (PersonUpdateRequest, {"lastname": None}, "lastname"),
        (PersonUpdateRequest, {"firstname": "x" * 201}, "firstname"),
        (CompanyUpdateRequest, {"name": " \t "}, "name"),
        (SubjectUpdateRequest, {"title": None}, "title"),
        (SubjectUpdateRequest, {"title": ""}, "title"),
        (ContactInfoUpdateRequest, {"label": "   "}, "label"),
    ],
    ids=[
        "blank firstname",
        "empty lastname",
        "oversized company name",
        "lastname set to null",
        "oversized firstname",
        "blank company name",
        "subject title set to null",
        "empty subject title",
        "blank label",
    ],
)
def test_a_name_is_1_to_200_characters_after_stripping_and_an_update_never_sets_it_to_null(
    model: type[BaseModel], body: dict, field: str
):
    assert _refused_fields(model, body) == {field}


@pytest.mark.parametrize(
    ("model", "body"),
    [
        (ContactInfoUpdateRequest, {"value": None}),
        (ContactInfoUpdateRequest, {"value": ""}),
        (ContactInfoCreateRequest, {"type": "phone", "value": "max@example.com"}),
        (ContactInfoCreateRequest, {"type": "email", "value": "0171 1234567"}),
    ],
    ids=["null value", "empty value", "an address as phone", "a number as e-mail"],
)
def test_a_contact_value_is_refused_when_empty_null_or_not_of_its_type(model: type[BaseModel], body: dict):
    assert _refused_fields(model, body) == {"value"}


@pytest.mark.parametrize(
    ("model", "body", "contact_infos"),
    [
        (PersonCreateRequest, PERSON, [{"type": "email", "value": "max@example.com"}] * 2),
        (CompanyCreateRequest, {"name": "Musterfirma"}, [{"type": "email", "value": "max@example.com"}] * 2),
        (
            PersonCreateRequest,
            PERSON,
            [
                {"type": "email", "value": "max@example.com", "label": "private"},
                {"type": "email", "value": " MAX@Example.com", "label": "work"},
            ],
        ),
        (
            PersonCreateRequest,
            PERSON,
            [{"type": "phone", "value": "0171 1234567"}, {"type": "phone", "value": "+49 171 1234567"}],
        ),
        (
            PersonCreateRequest,
            PERSON,
            [{"type": "email", "value": "J̌x@example.com"}, {"type": "email", "value": "ǰx@example.com"}],
        ),
    ],
    ids=[
        "identical",
        "identical on a company",
        "address differing in case and label",
        "two spellings of one number",
        "decomposed and composed address",
    ],
)
def test_a_create_body_refuses_one_contact_twice_in_any_spelling(
    model: type[BaseModel], body: dict, contact_infos: list[dict]
):
    """CRM-5: the request model sees the normalised values, so two spellings are one contact."""
    assert _refused_fields(model, {**body, "contact_infos": contact_infos}) == {"contact_infos"}


@pytest.mark.parametrize(
    ("model", "subject_ids"),
    [(TutorRoleRequest, [0]), (StudentRoleRequest, [2**31]), (TutorRoleRequest, list(range(1, 102)))],
    ids=["zero", "beyond the integer range", "more than a hundred"],
)
def test_subject_ids_outside_the_integer_range_or_over_a_hundred_are_refused(
    model: type[BaseModel], subject_ids: list[int]
):
    """Outside Postgres's INTEGER, or more bind parameters than a statement takes, the database would answer a 500."""
    tool = {"preferred_meeting_tool": "discord"} if model is StudentRoleRequest else {}
    body = {**tool, "subject_ids": subject_ids}

    assert _refused_fields(model, body) == {"subject_ids"}
