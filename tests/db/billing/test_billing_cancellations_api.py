"""Recording a cancellation on Postgres: the table of kinds, what it does to `billable`, taking it back, and
`minutes_before` and the 24-hour suggestion across the clock changes (billing spec, "Cancellations"; BIL-24, BIL-25,
BIL-45)."""

import uuid
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db.models import Lesson

pytestmark = pytest.mark.db

START = "2026-11-02T16:00:00+01:00"
LATE = "2026-11-01T18:30:00+01:00"  # 21 h 30 min before the start


async def _lesson(client: AsyncClient, student: uuid.UUID, starts_at: str = START) -> dict[str, Any]:
    body = {"student_id": str(student), "subject": "Mathe", "starts_at": starts_at, "minutes": 60}
    response = await client.post("/lessons", json=body)
    assert response.status_code == 201, response.text
    return response.json()


async def _cancel(client: AsyncClient, lesson: dict[str, Any], **body: Any):
    return await client.put(f"/lessons/{lesson['id']}/cancellation", json=body)


async def _stored(session: AsyncSession, lesson: dict[str, Any]) -> tuple[object, ...]:
    row = await session.scalar(
        select(Lesson).where(Lesson.id == uuid.UUID(lesson["id"])).execution_options(populate_existing=True)
    )
    assert row is not None
    return (
        row.status,
        row.billable,
        row.cancellation_kind,
        row.cancelled_at,
        row.cancellation_channel,
        row.cancellation_reason,
    )


@pytest.mark.parametrize(
    "body",
    [
        {"kind": "family", "status": "cancelled", "cancelled_at": LATE, "channel": "phone", "billable": True},
        {"kind": "family", "status": "not_held", "cancelled_at": LATE, "channel": "email"},
        {"kind": "maintainer", "status": "not_held", "cancelled_at": LATE, "channel": "whatsapp"},
        {"kind": "family", "status": "cancelled", "cancelled_at": LATE, "reason": "emergency"},
        {"kind": "no_show", "status": "cancelled", "reason": "school"},
    ],
    ids=["family-late-billable", "family-in-time", "maintainer", "family-late-with-reason", "no-show-with-reason"],
)
async def test_every_row_of_the_table_is_recorded_as_sent_and_confirms_the_lesson(
    client: AsyncClient, student: uuid.UUID, body: dict[str, Any]
):
    """The refusals of combinations off the table are the request model's (`tests/test_billing_requests.py`); the
    database's are the rows of `ck_lesson_cancellation` and `ck_lesson_cancellation_reason` in
    `tests/db/test_migration_apply.py`."""
    lesson = await _lesson(client, student)

    response = await _cancel(client, lesson, **body)

    assert response.status_code == 200, response.text
    cancellation = response.json()["cancellation"]
    assert (cancellation["kind"], cancellation["channel"], cancellation["reason"]) == (
        body["kind"],
        body.get("channel"),
        body.get("reason"),
    )
    assert (response.json()["status"], response.json()["billable"]) == (body["status"], body.get("billable", False))
    assert response.json()["confirmed_at"] is not None


async def test_a_cancellation_is_never_billable_unless_sent_and_a_billable_one_stores_its_payer(
    client: AsyncClient, session: AsyncSession, student: uuid.UUID
):
    late = await _lesson(client, student)
    billed = await _lesson(client, student, starts_at="2026-11-09T16:00:00+01:00")

    with_reason = (await _cancel(client, late, kind="family", status="cancelled", reason="emergency")).json()
    recorded = (await _cancel(client, late, kind="family", status="cancelled", cancelled_at=LATE)).json()
    made_billable = (await _cancel(client, billed, kind="no_show", status="cancelled", billable=True)).json()

    assert (with_reason["billable"], with_reason["cancellation"]["reason"]) == (False, "emergency")
    assert (with_reason["cancellation"]["minutes_before"], with_reason["cancellation"]["suggest_billable"]) == (
        None,
        None,
    )
    # Late, so the suggestion says "bill" - and `billable` stays what was sent (decision M, M12).
    assert (recorded["status"], recorded["billable"], recorded["payer_id"]) == ("cancelled", False, None)
    assert recorded["cancellation"] == {
        "kind": "family",
        "cancelled_at": "2026-11-01T17:30:00Z",
        "channel": None,
        "reason": None,
        "minutes_before": 1290,
        "notice": "late",
        "suggest_billable": True,
    }
    assert (made_billable["billable"], made_billable["payer_id"]) == (True, str(student))


async def test_a_status_set_through_patch_takes_the_cancellation_back_and_billable_alone_keeps_it(
    client: AsyncClient, session: AsyncSession, student: uuid.UUID
):
    kept = await _lesson(client, student)
    taken_back = await _lesson(client, student, starts_at="2026-11-09T16:00:00+01:00")
    for lesson in (kept, taken_back):
        await _cancel(
            client, lesson, kind="family", status="cancelled", cancelled_at=LATE, channel="phone", reason="school"
        )

    goodwill = await client.patch(f"/lessons/{kept['id']}", json={"billable": True})
    ticked = await client.patch(f"/lessons/{taken_back['id']}", json={"status": "not_held"})

    assert (goodwill.json()["cancellation"]["kind"], goodwill.json()["cancellation"]["reason"]) == ("family", "school")
    assert (ticked.json()["status"], ticked.json()["cancellation"]) == ("not_held", None)
    assert (await _stored(session, taken_back))[2:] == (None, None, None, None)


@pytest.mark.parametrize(
    ("kind", "status", "starts_at", "cancelled_at", "expected"),
    [
        ("family", "cancelled", "2026-11-02T16:00:00+01:00", LATE, (1290, "late", True)),
        # The clocks go forward at 2 a.m. on 2026-03-29: 24 calendar hours before are 23 real ones.
        ("family", "cancelled", "2026-03-29T16:00:00+02:00", "2026-03-28T16:00:00+01:00", (1380, "late", True)),
        # The clocks go back at 3 a.m. on 2026-10-25: 24 calendar hours before are 25 real ones.
        ("family", "not_held", "2026-10-25T16:00:00+01:00", "2026-10-24T16:00:00+02:00", (1500, "in_time", False)),
        ("maintainer", "not_held", "2026-11-02T16:00:00+01:00", "2026-11-02T16:20:00+01:00", (-20, "late", False)),
    ],
    ids=["late", "spring-forward", "fall-back", "maintainer-after-the-start"],
)
async def test_minutes_before_is_exact_across_the_clock_changes_and_the_preview_stores_nothing(
    client: AsyncClient,
    session: AsyncSession,
    student: uuid.UUID,
    kind: str,
    status: str,
    starts_at: str,
    cancelled_at: str,
    expected: tuple[int, str, bool],
):
    """The preview shows what the read shows once the same cancellation is recorded (BIL-24, BIL-25), the amount at
    the student's rate included (BIL-29)."""
    assert (await client.put(f"/students/{student}/rates/2026-01-01", json={"cents_per_hour": 3200})).status_code == 200
    lesson = await _lesson(client, student, starts_at=starts_at)
    before = await _stored(session, lesson)

    preview = await client.post(
        f"/lessons/{lesson['id']}/cancellation/preview", json={"kind": kind, "cancelled_at": cancelled_at}
    )
    stored_after_preview = await _stored(session, lesson)
    recorded = await _cancel(client, lesson, kind=kind, status=status, cancelled_at=cancelled_at)

    minutes, notice, suggest_billable = expected
    assert preview.json() == {
        "amount_cents": 3200,
        "minutes_before": minutes,
        "notice": notice,
        "suggest_billable": suggest_billable,
    }
    assert stored_after_preview == before
    shown = {**recorded.json()["cancellation"], "amount_cents": recorded.json()["amount_cents"]}
    assert {name: shown[name] for name in preview.json()} == preview.json()
