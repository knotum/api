"""The billing API's request models refuse what the routes must never see (BIL-2, BIL-4, BIL-8, BIL-13, BIL-24, BIL-45).

A refusal of the request model is a 422 before any service runs; the error envelope that turns it into
`validation_error` is the API layer's. Every value is synthetic.
"""

from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from app.api.v1.billing.params import LessonListParams
from app.api.v1.billing.schemas import (
    CalendarEventAssignRequest,
    CalendarImportRequest,
    CancellationPreviewRequest,
    CancellationRequest,
    LessonCreateRequest,
    LessonUpdateRequest,
    RatePutRequest,
    SevdeskContactPutRequest,
)

STUDENT = "5b3c2a10-0000-4000-8000-00000000000b"
LESSON = {"student_id": STUDENT, "subject": "Mathe", "starts_at": "2026-11-02T16:00:00+01:00", "minutes": 60}
ASSIGN = {"student_id": STUDENT, "subject": "Mathe", "minutes": 60}
LATE = "2026-11-01T18:30:00+01:00"

# (model, body, the field the refusal names - `None` for a check of the whole body)
REFUSED: dict[str, tuple[type[BaseModel], dict[str, Any], str | None]] = {
    # Rule G for a lesson's minutes (BIL-2): a multiple of 15, more than 0, at most a day.
    **{
        f"lesson-minutes-{minutes}": (LessonCreateRequest, {**LESSON, "minutes": minutes}, "minutes")
        for minutes in (0, 20, 50, 61, 24 * 60 + 15)
    },
    "lesson-start-without-offset": (LessonCreateRequest, {**LESSON, "starts_at": "2026-11-02T16:00:00"}, "starts_at"),
    "lesson-start-without-a-utc-instant": (
        LessonCreateRequest,
        {**LESSON, "starts_at": "0001-01-01T00:30:00+01:00"},
        "starts_at",
    ),
    "patch-status-null": (LessonUpdateRequest, {"status": None}, "status"),
    "patch-billable-null": (LessonUpdateRequest, {"billable": None}, "billable"),
    "patch-minutes-null": (LessonUpdateRequest, {"minutes": None}, "minutes"),
    "patch-subject-empty": (LessonUpdateRequest, {"subject": ""}, "subject"),
    "patch-minutes-off-the-quarter-hour": (LessonUpdateRequest, {"minutes": 20}, "minutes"),
    "patch-unknown-status": (LessonUpdateRequest, {"status": "done"}, "status"),
    "patch-negative-own-rate": (LessonUpdateRequest, {"rate_cents_per_hour": -4}, "rate_cents_per_hour"),
    "negative-rate": (RatePutRequest, {"cents_per_hour": -4}, "cents_per_hour"),
    # The list's days need a Berlin midnight in UTC (BIL-4); `from_` is no parameter.
    "list-from-the-first-day": (LessonListParams, {"from": "0001-01-01"}, "from"),
    "list-to-the-last-day": (LessonListParams, {"to": "9999-12-31"}, "to"),
    "list-unknown-parameter": (LessonListParams, {"from_": "2026-11-01"}, "from_"),
    **{
        f"list-starts-before-{at}": (LessonListParams, {"starts_before": at}, "starts_before")
        for at in ("0001-01-01T00:00:00+14:00", "9999-12-31T23:59:59-14:00")
    },
    # A sevDesk id in its canonical form only, so one contact cannot be linked twice (BIL-8).
    **{
        f"contact-{contact_id!r}": (SevdeskContactPutRequest, {"sevdesk_contact_id": contact_id}, "sevdesk_contact_id")
        for contact_id in ("", " ", "12a4", "-1", "0", "04711", "00", "1" * 65, 4711)
    },
    # One import reads a range of at most 92 Berlin days (BIL-13).
    "import-reversed": (CalendarImportRequest, {"first_day": "2026-12-02", "last_day": "2026-12-01"}, None),
    "import-longer-than-92-days": (CalendarImportRequest, {"first_day": "2026-01-01", "last_day": "2026-04-03"}, None),
    "import-first-day-of-the-calendar": (
        CalendarImportRequest,
        {"first_day": "0001-01-01", "last_day": "0001-01-02"},
        "first_day",
    ),
    "import-no-last-day": (CalendarImportRequest, {"first_day": "2026-12-01"}, "last_day"),
    "assign-minutes-off-the-quarter-hour": (CalendarEventAssignRequest, {**ASSIGN, "minutes": 50}, "minutes"),
    "assign-no-minutes": (CalendarEventAssignRequest, {**ASSIGN, "minutes": 0}, "minutes"),
    # The table of "Cancellations" (BIL-24): every way off it.
    "cancellation-in-time-billable": (
        CancellationRequest,
        {"kind": "family", "status": "not_held", "billable": True},
        None,
    ),
    "cancellation-time-off-the-minute": (
        CancellationRequest,
        {"kind": "family", "status": "cancelled", "cancelled_at": "2026-11-01T18:30:30+01:00"},
        "cancelled_at",
    ),
    "cancellation-maintainer-without-time": (CancellationRequest, {"kind": "maintainer", "status": "not_held"}, None),
    "cancellation-maintainer-cancelled": (
        CancellationRequest,
        {"kind": "maintainer", "status": "cancelled", "cancelled_at": LATE},
        None,
    ),
    "cancellation-maintainer-billable": (
        CancellationRequest,
        {"kind": "maintainer", "status": "not_held", "cancelled_at": LATE, "billable": True},
        None,
    ),
    "cancellation-no-show-not-held": (CancellationRequest, {"kind": "no_show", "status": "not_held"}, None),
    "cancellation-no-show-with-time": (
        CancellationRequest,
        {"kind": "no_show", "status": "cancelled", "cancelled_at": LATE},
        None,
    ),
    "cancellation-no-show-with-channel": (
        CancellationRequest,
        {"kind": "no_show", "status": "cancelled", "channel": "phone"},
        None,
    ),
    "preview-maintainer-without-time": (CancellationPreviewRequest, {"kind": "maintainer"}, None),
    # A reason only on a cancelled lesson, and one of three values, never free text (BIL-45).
    "cancellation-reason-in-time": (
        CancellationRequest,
        {"kind": "family", "status": "not_held", "reason": "other"},
        None,
    ),
    "cancellation-reason-of-the-maintainer": (
        CancellationRequest,
        {"kind": "maintainer", "status": "not_held", "cancelled_at": LATE, "reason": "other"},
        None,
    ),
    "cancellation-reason-free-text": (
        CancellationRequest,
        {"kind": "family", "status": "cancelled", "reason": "Krankheit"},
        "reason",
    ),
}


@pytest.mark.parametrize(("model", "body", "field"), REFUSED.values(), ids=REFUSED.keys())
def test_a_request_the_billing_rules_forbid_is_refused_before_any_service(
    model: type[BaseModel], body: dict[str, Any], field: str | None
):
    with pytest.raises(ValidationError) as refused:
        model.model_validate(body)

    assert [error["loc"][:1] for error in refused.value.errors()] == [(field,) if field else ()]


ACCEPTED: dict[str, tuple[type[BaseModel], dict[str, Any]]] = {
    **{
        f"contact-{contact_id}": (SevdeskContactPutRequest, {"sevdesk_contact_id": contact_id})
        for contact_id in ("1", "4711", "1234567890123456789")
    },
    "import-92-days": (CalendarImportRequest, {"first_day": "2026-01-01", "last_day": "2026-04-02"}),
}


@pytest.mark.parametrize(("model", "body"), ACCEPTED.values(), ids=ACCEPTED.keys())
def test_a_request_at_the_bounds_of_the_billing_rules_is_accepted(model: type[BaseModel], body: dict[str, Any]):
    assert model.model_validate(body).model_dump(mode="json", by_alias=True) == body
