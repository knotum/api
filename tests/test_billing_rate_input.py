"""A rate reaches billing only as whole cents (BIL-2): every request field that takes one refuses a number in
another form, which lax parsing would read as cents - `"32.00"`, meant as euros, as 32."""

from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from app.api.v1.billing.schemas import LessonCreateRequest, LessonUpdateRequest, RatePutRequest

LESSON = {
    "student_id": "5b3c2a10-0000-4000-8000-00000000000b",
    "subject": "Mathe",
    "starts_at": "2026-11-02T16:00:00+01:00",
    "minutes": 60,
}

# (model, the body without its rate, the rate's field)
FIELDS: dict[str, tuple[type[BaseModel], dict[str, Any], str]] = {
    "rate": (RatePutRequest, {}, "cents_per_hour"),
    "lesson-own-rate": (LessonCreateRequest, LESSON, "rate_cents_per_hour"),
    "patch-own-rate": (LessonUpdateRequest, {}, "rate_cents_per_hour"),
}


@pytest.mark.parametrize("value", ["32.00", "3200", 3200.0, True], ids=repr)
@pytest.mark.parametrize("field", FIELDS)
def test_a_rate_that_is_no_whole_number_of_cents_is_refused(field: str, value: object):
    model, body, name = FIELDS[field]

    with pytest.raises(ValidationError) as refused:
        model.model_validate({**body, name: value})

    assert [error["loc"] for error in refused.value.errors()] == [(name,)]
