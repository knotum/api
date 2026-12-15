"""Recording a cancellation on Postgres: the table of kinds, what it does to `billable`, taking it back, and
`minutes_before` across the clock changes (billing spec, "Cancellations"; BIL-24)."""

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
    return (row.status, row.billable, row.cancellation_kind, row.cancelled_at, row.cancellation_channel)


@pytest.mark.parametrize(
    ("body", "accepted"),
    [
        ({"kind": "family", "status": "cancelled", "cancelled_at": LATE, "channel": "phone", "billable": True}, True),
        ({"kind": "family", "status": "cancelled"}, True),
        ({"kind": "family", "status": "not_held", "cancelled_at": LATE, "channel": "email"}, True),
        ({"kind": "maintainer", "status": "not_held", "cancelled_at": LATE, "channel": "whatsapp"}, True),
        ({"kind": "no_show", "status": "cancelled", "billable": True}, True),
        ({"kind": "family", "status": "not_held", "billable": True}, False),
        ({"kind": "family", "status": "held"}, False),
        ({"kind": "family", "status": "cancelled", "cancelled_at": "2026-11-01T18:30:30+01:00"}, False),
        ({"kind": "maintainer", "status": "not_held"}, False),
        ({"kind": "maintainer", "status": "cancelled", "cancelled_at": LATE}, False),
        ({"kind": "maintainer", "status": "not_held", "cancelled_at": LATE, "billable": True}, False),
        ({"kind": "no_show", "status": "not_held"}, False),
        ({"kind": "no_show", "status": "cancelled", "cancelled_at": LATE}, False),
        ({"kind": "no_show", "status": "cancelled", "channel": "phone"}, False),
        ({"kind": "family", "status": "cancelled", "channel": "letter"}, False),
    ],
    ids=[
        "family-late-billable",
        "family-late-one-click",
        "family-in-time",
        "maintainer",
        "no-show-billable",
        "family-in-time-billable",
        "status-held",
        "time-off-the-minute",
        "maintainer-without-time",
        "maintainer-cancelled",
        "maintainer-billable",
        "no-show-not-held",
        "no-show-with-time",
        "no-show-with-channel",
        "unknown-channel",
    ],
)
async def test_every_row_of_the_table_is_accepted_and_every_other_combination_is_a_422(
    client: AsyncClient, session: AsyncSession, student: uuid.UUID, body: dict[str, Any], accepted: bool
):
    lesson = await _lesson(client, student)
    before = await _stored(session, lesson)

    response = await _cancel(client, lesson, **body)

    if accepted:
        assert response.status_code == 200, response.text
        cancellation = response.json()["cancellation"]
        assert (cancellation["kind"], cancellation["channel"]) == (body["kind"], body.get("channel"))
        assert response.json()["billable"] is body.get("billable", False)
        assert response.json()["confirmed_at"] is not None
    else:
        assert (response.status_code, response.json()["code"]) == (422, "validation_error")
        assert await _stored(session, lesson) == before


async def test_a_cancellation_is_never_billable_unless_sent_and_a_billable_one_stores_its_payer(
    client: AsyncClient, session: AsyncSession, student: uuid.UUID
):
    late = await _lesson(client, student)
    billed = await _lesson(client, student, starts_at="2026-11-09T16:00:00+01:00")

    recorded = (await _cancel(client, late, kind="family", status="cancelled")).json()
    made_billable = (await _cancel(client, billed, kind="no_show", status="cancelled", billable=True)).json()

    assert (recorded["status"], recorded["billable"], recorded["payer_id"]) == ("cancelled", False, None)
    assert recorded["cancellation"] == {"kind": "family", "cancelled_at": None, "channel": None, "minutes_before": None}
    assert (made_billable["billable"], made_billable["payer_id"]) == (True, str(student))


async def test_a_status_set_through_patch_takes_the_cancellation_back_and_billable_alone_keeps_it(
    client: AsyncClient, session: AsyncSession, student: uuid.UUID
):
    kept = await _lesson(client, student)
    taken_back = await _lesson(client, student, starts_at="2026-11-09T16:00:00+01:00")
    for lesson in (kept, taken_back):
        await _cancel(client, lesson, kind="family", status="cancelled", cancelled_at=LATE, channel="phone")

    goodwill = await client.patch(f"/lessons/{kept['id']}", json={"billable": True})
    ticked = await client.patch(f"/lessons/{taken_back['id']}", json={"status": "held"})

    assert goodwill.json()["cancellation"]["kind"] == "family"
    assert (ticked.json()["status"], ticked.json()["cancellation"]) == ("held", None)
    assert (await _stored(session, taken_back))[2:] == (None, None, None)


@pytest.mark.parametrize(
    ("starts_at", "cancelled_at", "minutes"),
    [
        ("2026-11-02T16:00:00+01:00", LATE, 1290),
        # The clocks go forward at 2 a.m. on 2026-03-29: 24 calendar hours before are 23 real ones.
        ("2026-03-29T16:00:00+02:00", "2026-03-28T16:00:00+01:00", 1380),
        # The clocks go back at 3 a.m. on 2026-10-25: 24 calendar hours before are 25 real ones.
        ("2026-10-25T16:00:00+01:00", "2026-10-24T16:00:00+02:00", 1500),
        ("2026-11-02T16:00:00+01:00", "2026-11-02T16:20:00+01:00", -20),
    ],
    ids=["late", "spring-forward", "fall-back", "after-the-start"],
)
async def test_minutes_before_is_exact_across_the_clock_changes_and_the_preview_stores_nothing(
    client: AsyncClient, session: AsyncSession, student: uuid.UUID, starts_at: str, cancelled_at: str, minutes: int
):
    lesson = await _lesson(client, student, starts_at=starts_at)
    before = await _stored(session, lesson)

    preview = await client.post(
        f"/lessons/{lesson['id']}/cancellation/preview", json={"kind": "family", "cancelled_at": cancelled_at}
    )
    stored_after_preview = await _stored(session, lesson)
    recorded = await _cancel(client, lesson, kind="family", status="cancelled", cancelled_at=cancelled_at)

    assert preview.json() == {"minutes_before": minutes}
    assert stored_after_preview == before
    assert recorded.json()["cancellation"]["minutes_before"] == minutes
