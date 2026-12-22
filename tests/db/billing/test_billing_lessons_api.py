"""The lesson routes on Postgres: adding, reading, the life cycle of the tick, and the list by Berlin days."""

import uuid
from collections.abc import Awaitable, Callable
from contextlib import nullcontext
from datetime import UTC, date, datetime, timedelta
from functools import partial
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.crm.schemas import party_detail
from app.core.db.models import (
    CalendarEvent,
    Company,
    Lesson,
    LessonCharge,
    LessonStatus,
    Party,
    PartyType,
    Person,
    PreferredMeetingTool,
)
from app.services.billing import lessons
from app.services.billing.errors import LessonNotStartedError
from app.services.billing.prepaid import open_prepaid_account
from app.services.crm import persons
from app.services.crm.inputs import StudentRoleData
from app.services.crm.parties import load_party
from tests.db.billing.charge_support import CHARGING

pytestmark = pytest.mark.db

BERLIN = ZoneInfo("Europe/Berlin")
START = "2026-11-02T16:00:00+01:00"


def _body(student: uuid.UUID, **fields: Any) -> dict[str, Any]:
    return {"student_id": str(student), "subject": "Mathe", "starts_at": START, "minutes": 60, **fields}


async def _add(client: AsyncClient, student: uuid.UUID, **fields: Any) -> dict[str, Any]:
    response = await client.post("/lessons", json=_body(student, **fields))
    assert response.status_code == 201, response.text
    return response.json()


async def _patch(client: AsyncClient, lesson: dict[str, Any], **fields: Any):
    return await client.patch(f"/lessons/{lesson['id']}", json=fields)


async def _row(session: AsyncSession, lesson: dict[str, Any]) -> Lesson:
    row = await session.scalar(
        select(Lesson).where(Lesson.id == uuid.UUID(lesson["id"])).execution_options(populate_existing=True)
    )
    assert row is not None
    return row


def _error(response) -> str:
    return response.json()["code"]


# --- POST and GET ---


async def test_a_lesson_added_by_hand_starts_planned_and_not_billable(client: AsyncClient, student: uuid.UUID):
    response = await client.post(
        "/lessons",
        json={"student_id": str(student), "subject": " Mathe ", "starts_at": START, "minutes": 45, "note": "extra"},
    )

    assert response.status_code == 201
    lesson = response.json()
    assert lesson == {
        "id": lesson["id"],
        "student_id": str(student),
        "student_name": "Student B",
        "subject": "Mathe",
        "starts_at": "2026-11-02T15:00:00Z",
        "minutes": 45,
        "ends_at": "2026-11-02T15:45:00Z",
        "status": "planned",
        "billable": False,
        "cancellation": None,
        "payer_id": None,
        "payer_name": None,
        "confirmed_at": None,
        "calendar_state": "none",
        "planned_starts_at": None,
        "planned_minutes": None,
        "rate_cents_per_hour": 3000,
        "rate_source": "default",
        "amount_cents": 2250,
        "own_rate_cents_per_hour": None,
        "route": "invoice",
        "invoice_id": None,
        "prepaid_account_id": None,
        "note": "extra",
        "created_at": lesson["created_at"],
        "updated_at": lesson["updated_at"],
    }
    assert response.headers["location"] == f"/api/v1/billing/lessons/{lesson['id']}"
    assert (await client.get(f"/lessons/{lesson['id']}")).json() == lesson


async def test_reading_a_missing_lesson_is_lesson_not_found(client: AsyncClient):
    response = await client.get(f"/lessons/{uuid.uuid4()}")

    assert response.status_code == 404
    assert _error(response) == "lesson_not_found"


@pytest.mark.parametrize("minutes", [15, 24 * 60])
async def test_a_quarter_hour_and_a_whole_day_are_accepted_minutes(
    client: AsyncClient, session: AsyncSession, student: uuid.UUID, minutes: int
):
    """Both bounds: 15-minute lessons are in the calendar (spec, "Verified behavior"), a day is the longest."""
    added = await _add(client, student, minutes=minutes)
    other = await _add(client, student, starts_at="2026-11-03T16:00:00+01:00")

    patched = await _patch(client, other, minutes=minutes)

    assert (added["minutes"], (await _row(session, added)).minutes) == (minutes, minutes)
    assert patched.status_code == 200
    assert (patched.json()["minutes"], (await _row(session, other)).minutes) == (minutes, minutes)


@pytest.mark.parametrize(
    ("starts_at", "stored"),
    [
        ("2026-11-02T16:00:00+01:00", "2026-11-02T15:00:00Z"),
        ("2026-11-02T16:07Z", "2026-11-02T16:07:00Z"),
        ("2026-11-02T16:07:00.000+05:45", "2026-11-02T10:22:00Z"),
    ],
    ids=["seconds-zero", "no-seconds", "quarter-hour-offset"],
)
async def test_a_start_on_a_whole_minute_is_accepted(
    client: AsyncClient, student: uuid.UUID, starts_at: str, stored: str
):
    added = await _add(client, student, starts_at=starts_at)
    other = await _add(client, student, starts_at="2026-11-03T16:00:00+01:00")

    patched = await _patch(client, other, starts_at=starts_at.replace("11-02", "11-04"))

    assert added["starts_at"] == stored
    assert patched.status_code == 200
    assert patched.json()["starts_at"] == stored.replace("11-02", "11-04")


@pytest.mark.parametrize(
    "starts_at",
    ["2026-11-02T16:00:30+01:00", "2026-11-02T16:00:00.000001+01:00", "2026-11-02T16:00:00.5Z"],
    ids=["seconds", "microsecond", "fraction"],
)
async def test_a_start_off_the_minute_is_a_422(client: AsyncClient, student: uuid.UUID, starts_at: str):
    """`uq_lesson_student_start` compares instants: a lesson at `16:00:30` would stand beside one at `16:00`."""
    lesson = await _add(client, student)

    created = await client.post(
        "/lessons", json={"student_id": str(student), "subject": "Mathe", "starts_at": starts_at, "minutes": 60}
    )
    patched = await _patch(client, lesson, starts_at=starts_at)

    for response in (created, patched):
        assert response.status_code == 422, response.request.method
        assert _error(response) == "validation_error"
        assert response.json()["errors"][0]["loc"][:2] == ["body", "starts_at"]
    assert (await client.get(f"/lessons/{lesson['id']}")).json() == lesson


@pytest.mark.parametrize("cents", [0, 4, 2996, 3204])
async def test_a_quarter_hour_rate_is_accepted_as_a_lessons_own_rate_and_null_clears_it(
    client: AsyncClient, session: AsyncSession, student: uuid.UUID, cents: int
):
    """PD3: the same rule G (`require_quarter_hour_rate`) as a student's rate, on add and on change."""
    added = await _add(client, student, rate_cents_per_hour=cents)
    other = await _add(client, student, starts_at="2026-11-03T16:00:00+01:00")
    patched = await _patch(client, other, rate_cents_per_hour=cents)

    assert added["own_rate_cents_per_hour"] == cents
    assert (patched.status_code, patched.json()["own_rate_cents_per_hour"]) == (200, cents)
    stored = await session.scalars(
        select(Lesson.rate_cents_per_hour)
        .where(Lesson.student_party_id == student)
        .execution_options(populate_existing=True)
    )
    assert list(stored) == [cents, cents]
    cleared = (await _patch(client, other, rate_cents_per_hour=None)).json()
    assert (cleared["own_rate_cents_per_hour"], cleared["rate_cents_per_hour"], cleared["rate_source"]) == (
        None,
        3000,
        "default",
    )


@pytest.mark.parametrize("cents", [3001, 3002])
async def test_a_lessons_own_rate_that_breaks_rule_g_is_rate_not_quarter_hour(
    client: AsyncClient, session: AsyncSession, student: uuid.UUID, cents: int
):
    """The service answers before ck_lesson_quarter_hour_cents, on add and on change."""
    lesson = await _add(client, student, starts_at="2026-11-03T16:00:00+01:00")

    added = await client.post("/lessons", json={**_body(student), "rate_cents_per_hour": cents})
    patched = await _patch(client, lesson, rate_cents_per_hour=cents)

    assert (added.status_code, _error(added)) == (422, "rate_not_quarter_hour")
    assert (patched.status_code, _error(patched)) == (422, "rate_not_quarter_hour")
    assert (await _row(session, lesson)).rate_cents_per_hour is None


async def _person_without_role(session: AsyncSession) -> uuid.UUID:
    party = Party(id=uuid.uuid4(), type=PartyType.PERSON, person=Person(firstname="Parent", lastname="A"))
    session.add(party)
    await session.flush()
    return party.id


async def _company(session: AsyncSession) -> uuid.UUID:
    party = Party(id=uuid.uuid4(), type=PartyType.COMPANY, company=Company(name="Company C"))
    session.add(party)
    await session.flush()
    return party.id


@pytest.mark.parametrize("make_party", [_person_without_role, _company, None], ids=["person", "company", "missing"])
async def test_a_student_id_that_is_no_student_is_unknown_student(
    client: AsyncClient,
    session: AsyncSession,
    student: uuid.UUID,
    make_party: Callable[[AsyncSession], Awaitable[uuid.UUID]] | None,
):
    other = await make_party(session) if make_party else uuid.uuid4()
    lesson = await _add(client, student)

    created = await client.post(
        "/lessons", json={"student_id": str(other), "subject": "Mathe", "starts_at": START, "minutes": 60}
    )
    moved = await _patch(client, lesson, student_id=str(other))

    assert (created.status_code, _error(created)) == (422, "unknown_student")
    assert (moved.status_code, _error(moved)) == (422, "unknown_student")
    assert str(other) not in created.text + moved.text
    assert (await _row(session, lesson)).student_party_id == student


async def test_a_lesson_moves_to_another_student(
    client: AsyncClient, student: uuid.UUID, new_student: Callable[[], Awaitable[uuid.UUID]]
):
    other = await new_student()
    lesson = await _add(client, student)

    response = await _patch(client, lesson, student_id=str(other))

    assert response.status_code == 200
    assert response.json()["student_id"] == str(other)


# --- uq_lesson_student_start ---


async def test_a_second_lesson_of_one_student_at_one_start_is_lesson_already_exists(
    client: AsyncClient, session: AsyncSession, student: uuid.UUID, new_student: Callable[[], Awaitable[uuid.UUID]]
):
    await _add(client, student)

    # The same instant, written in UTC: the start is compared as an instant.
    response = await client.post(
        "/lessons",
        json={"student_id": str(student), "subject": "Physik", "starts_at": "2026-11-02T15:00:00Z", "minutes": 45},
    )

    assert response.status_code == 409
    assert _error(response) == "lesson_already_exists"
    # Another student at the same start is no conflict.
    await _add(client, await new_student())


async def test_moving_a_lesson_onto_another_of_the_same_student_is_lesson_already_exists(
    client: AsyncClient, session: AsyncSession, student: uuid.UUID, new_student: Callable[[], Awaitable[uuid.UUID]]
):
    await _add(client, student)
    later = await _add(client, student, starts_at="2026-11-02T17:00:00+01:00")
    other = await new_student()
    elsewhere = await _add(client, other)

    moved = await _patch(client, later, starts_at=START)
    switched = await _patch(client, elsewhere, student_id=str(student))

    assert (moved.status_code, _error(moved)) == (409, "lesson_already_exists")
    assert (switched.status_code, _error(switched)) == (409, "lesson_already_exists")
    assert (await _row(session, later)).starts_at == datetime(2026, 11, 2, 16, tzinfo=UTC)


# --- the life cycle (billing spec, "A lesson's life"; decision M) ---


async def test_the_tick_sets_held_and_billable(client: AsyncClient, session: AsyncSession, student: uuid.UUID):
    lesson = await _add(client, student)

    response = await _patch(client, lesson, status="held")

    assert response.status_code == 200
    assert (response.json()["status"], response.json()["billable"]) == ("held", True)
    row = await _row(session, lesson)
    assert (row.status, row.billable) == ("held", True)


@pytest.mark.parametrize("status", ["planned", "not_held"])
async def test_billable_on_a_planned_or_not_held_lesson_is_lesson_not_billable(
    client: AsyncClient, session: AsyncSession, student: uuid.UUID, status: str
):
    lesson = await _add(client, student)
    await _patch(client, lesson, status=status)

    alone = await _patch(client, lesson, billable=True)
    together = await _patch(client, lesson, status=status, billable=True)

    assert (alone.status_code, _error(alone)) == (422, "lesson_not_billable")
    assert (together.status_code, _error(together)) == (422, "lesson_not_billable")
    row = await _row(session, lesson)
    assert (row.status, row.billable) == (status, False)


@pytest.mark.parametrize("status", ["planned", "not_held"])
@pytest.mark.parametrize("billable_from", ["held", "cancelled"])
async def test_moving_a_billable_lesson_to_planned_or_not_held_clears_the_flag(
    client: AsyncClient, session: AsyncSession, student: uuid.UUID, billable_from: str, status: str
):
    lesson = await _add(client, student)
    assert (await _patch(client, lesson, status=billable_from, billable=True)).json()["billable"] is True

    response = await _patch(client, lesson, status=status)

    assert response.status_code == 200
    assert (response.json()["status"], response.json()["billable"]) == (status, False)
    row = await _row(session, lesson)
    assert (row.status, row.billable) == (status, False)


@pytest.mark.parametrize(("before", "status"), [("held", "planned"), ("planned", "held")], ids=["away", "tick"])
async def test_a_status_sent_with_billable_false_leaves_the_lesson_not_billable(
    client: AsyncClient, student: uuid.UUID, before: str, status: str
):
    """A billable lesson moved to `planned`, and a tick that is goodwill in one step."""
    lesson = await _add(client, student)
    await _patch(client, lesson, status=before)

    response = await _patch(client, lesson, status=status, billable=False)

    assert (response.status_code, response.json()["status"], response.json()["billable"]) == (200, status, False)


async def test_a_cancelled_lesson_is_billable_only_after_the_maintainer_said_so(
    client: AsyncClient, student: uuid.UUID
):
    lesson = await _add(client, student)

    cancelled = await _patch(client, lesson, status="cancelled")
    billed = await _patch(client, lesson, billable=True)
    off_again = await _patch(client, lesson, billable=False)

    assert (cancelled.json()["status"], cancelled.json()["billable"]) == ("cancelled", False)
    assert (billed.json()["status"], billed.json()["billable"]) == ("cancelled", True)
    assert off_again.json()["billable"] is False


async def test_a_billable_lesson_moved_to_cancelled_is_no_longer_billable_by_itself(
    client: AsyncClient, student: uuid.UUID
):
    """Ruling: entering a status sets its default - a late cancellation is never billable by itself (decision M)."""
    lesson = await _add(client, student)
    await _patch(client, lesson, status="held")

    cancelled = await _patch(client, lesson, status="cancelled")
    cancelled_and_billed = await _patch(client, lesson, status="held")
    both = await _patch(client, lesson, status="cancelled", billable=True)

    assert (cancelled.json()["status"], cancelled.json()["billable"]) == ("cancelled", False)
    assert cancelled_and_billed.json()["billable"] is True
    assert (both.json()["status"], both.json()["billable"]) == ("cancelled", True)


async def test_goodwill_switches_billable_off_on_a_held_lesson_and_a_repeated_tick_keeps_it(
    client: AsyncClient, student: uuid.UUID
):
    """Ruling: sending the status a lesson already has enters nothing - a repeated tick does not undo goodwill."""
    lesson = await _add(client, student)
    await _patch(client, lesson, status="held")

    goodwill = await _patch(client, lesson, billable=False)
    repeated = await _patch(client, lesson, status="held")
    billed_again = await _patch(client, lesson, billable=True)

    assert (goodwill.json()["status"], goodwill.json()["billable"]) == ("held", False)
    assert (repeated.json()["status"], repeated.json()["billable"]) == ("held", False)
    assert billed_again.json()["billable"] is True


async def test_a_patch_corrects_the_lessons_data_and_an_empty_one_changes_nothing(
    client: AsyncClient, student: uuid.UUID
):
    lesson = await _add(client, student, note="first")

    empty = await _patch(client, lesson)
    corrected = await _patch(
        client, lesson, subject="Physik", starts_at="2026-11-02T17:15:00+01:00", minutes=90, note=None
    )

    assert empty.status_code == 200
    assert empty.json() == lesson
    assert corrected.json() == {
        **lesson,
        "subject": "Physik",
        "starts_at": "2026-11-02T16:15:00Z",
        "minutes": 90,
        "ends_at": "2026-11-02T17:45:00Z",
        "amount_cents": 4500,
        "note": None,
        "updated_at": corrected.json()["updated_at"],
    }


async def test_patching_a_missing_lesson_is_lesson_not_found(client: AsyncClient):
    response = await client.patch(f"/lessons/{uuid.uuid4()}", json={"status": "held"})

    assert (response.status_code, _error(response)) == (404, "lesson_not_found")


# --- the list ---


async def _ids(client: AsyncClient, **params: Any) -> list[str]:
    response = await client.get("/lessons", params=params)
    assert response.status_code == 200, response.text
    return [lesson["id"] for lesson in response.json()["items"]]


async def test_the_list_pages_by_start_and_filters_by_student_and_status(
    client: AsyncClient, student: uuid.UUID, new_student: Callable[[], Awaitable[uuid.UUID]]
):
    other = await new_student()
    late = await _add(client, student, starts_at="2026-11-04T16:00:00+01:00")
    early = await _add(client, student, starts_at="2026-11-03T16:00:00+01:00")
    others = await _add(client, other)
    await _patch(client, late, status="held")

    page = (await client.get("/lessons", params={"limit": 2, "offset": 1})).json()

    assert await _ids(client) == [others["id"], early["id"], late["id"]]
    assert (page["total"], [item["id"] for item in page["items"]]) == (3, [early["id"], late["id"]])
    assert await _ids(client, student_id=str(student)) == [early["id"], late["id"]]
    assert await _ids(client, status="held") == [late["id"]]
    assert await _ids(client, student_id=str(uuid.uuid4())) == []
    assert await _ids(client, **{"from": "2026-11-05", "to": "2026-11-01"}) == []


def _berlin(year: int, month: int, day: int, hour: int, minute: int) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=BERLIN)


# (start in Berlin, its Berlin day): late evenings and the first minutes after midnight, whose UTC day differs.
BERLIN_DAYS = {
    "summer-late-evening": (_berlin(2026, 7, 15, 23, 45), date(2026, 7, 15)),
    "summer-midnight": (_berlin(2026, 7, 16, 0, 0), date(2026, 7, 16)),
    "winter-late-evening": (_berlin(2026, 1, 15, 23, 45), date(2026, 1, 15)),
    "winter-midnight": (_berlin(2026, 1, 16, 0, 0), date(2026, 1, 16)),
    # 29 March 2026: 02:00 CET becomes 03:00 CEST - the night before in winter time, the evening after in summer time.
    "spring-eve-late-evening": (_berlin(2026, 3, 28, 23, 45), date(2026, 3, 28)),
    "spring-change-midnight": (_berlin(2026, 3, 29, 0, 0), date(2026, 3, 29)),
    "spring-change-late-evening": (_berlin(2026, 3, 29, 23, 45), date(2026, 3, 29)),
    "spring-after-midnight": (_berlin(2026, 3, 30, 0, 0), date(2026, 3, 30)),
    # 25 October 2026: 03:00 CEST becomes 02:00 CET - the night before in summer time, the evening after in winter time.
    "autumn-eve-late-evening": (_berlin(2026, 10, 24, 23, 45), date(2026, 10, 24)),
    "autumn-change-midnight": (_berlin(2026, 10, 25, 0, 0), date(2026, 10, 25)),
    "autumn-change-late-evening": (_berlin(2026, 10, 25, 23, 45), date(2026, 10, 25)),
    "autumn-after-midnight": (_berlin(2026, 10, 26, 0, 0), date(2026, 10, 26)),
}


@pytest.mark.parametrize(("starts_at", "day"), BERLIN_DAYS.values(), ids=BERLIN_DAYS.keys())
async def test_the_list_filters_by_berlin_days_both_included(
    client: AsyncClient, student: uuid.UUID, starts_at: datetime, day: date
):
    # Sent in UTC: the day comes from the instant, not from the offset the client wrote.
    lesson = await _add(client, student, starts_at=starts_at.astimezone(UTC).isoformat())
    before, after = (day - timedelta(days=1)).isoformat(), (day + timedelta(days=1)).isoformat()

    assert await _ids(client, **{"from": day.isoformat(), "to": day.isoformat()}) == [lesson["id"]]
    assert await _ids(client, **{"from": before, "to": after}) == [lesson["id"]]
    assert await _ids(client, to=before) == []
    assert await _ids(client, **{"from": after}) == []


# --- confirmation, the read for the screens and its filters (SF2-4) ---


async def _as_the_import_cancels(session: AsyncSession, lesson: dict[str, Any]) -> None:
    """Cancel the lesson as the import does from `Abgesagt`: no person's decision."""
    await lessons.update_lesson(session, uuid.UUID(lesson["id"]), status=LessonStatus.CANCELLED, charging=CHARGING)


async def _with_occurrence(session: AsyncSession, student: uuid.UUID, **flags: bool) -> Lesson:
    """A lesson the import made from an occurrence of 50 minutes that starts a quarter hour before it."""
    start = datetime(2026, 11, 2, 15, tzinfo=UTC)
    event = CalendarEvent(
        external_id=f"event-{uuid.uuid4()}",
        starts_at=start - timedelta(minutes=15),
        ends_at=start + timedelta(minutes=35),
        cancelled=False,
        last_seen_at=start,
        **flags,
    )
    session.add(event)
    await session.flush()
    return await lessons.create_lesson(
        session,
        student_id=student,
        subject="Mathe",
        starts_at=start,
        minutes=60,
        calendar_event_id=event.id,
        charging=CHARGING,
    )


@pytest.mark.parametrize(
    ("imported_as", "change", "confirmed"),
    [
        (None, {"status": "held"}, True),
        (None, {"status": "not_held"}, True),
        (None, {"status": "cancelled"}, True),
        (None, {"billable": False}, False),
        ("cancelled", {"billable": False}, True),
        ("cancelled", {"billable": True}, True),
        ("cancelled", {"note": "Nachholtermin offen"}, False),
    ],
    ids=[
        "tick",
        "not-held",
        "cancelled",
        "billable-on-planned",
        "free-as-imported",
        "billable-as-imported",
        "note-as-imported",
    ],
)
async def test_a_persons_decision_stamps_confirmed_at_and_planned_clears_it(
    client: AsyncClient,
    session: AsyncSession,
    student: uuid.UUID,
    imported_as: str | None,
    change: dict[str, Any],
    confirmed: bool,
):
    """Sending the stored `billable` of an imported cancellation decides it too (decision AA); a planned lesson stays
    unconfirmed whatever is sent."""
    lesson = await _add(client, student)
    if imported_as is not None:
        await _as_the_import_cancels(session, lesson)
    undecided = (await client.get(f"/lessons/{lesson['id']}")).json()

    decided = (await _patch(client, lesson, **change)).json()
    replanned = (await _patch(client, lesson, status="planned")).json()

    assert undecided["confirmed_at"] is None
    assert decided["confirmed_at"] == (decided["updated_at"] if confirmed else None)
    assert replanned["confirmed_at"] is None


async def test_a_lesson_added_as_held_is_ticked_with_its_payer_and_confirmed(client: AsyncClient, student: uuid.UUID):
    held = await _add(client, student, status="held")

    assert (held["status"], held["billable"], held["payer_id"], held["confirmed_at"]) == (
        "held",
        True,
        str(student),
        held["updated_at"],
    )


async def test_the_filters_find_not_confirmed_yet_and_the_billable_lessons_of_a_payer(
    client: AsyncClient, session: AsyncSession, student: uuid.UUID
):
    # Rounded up: the running lesson still runs when the list is asked in the next minute.
    now = datetime.now(UTC).replace(second=0, microsecond=0) + timedelta(minutes=1)

    async def started(minutes_ago: int, **fields: Any) -> str:
        lesson = await _add(client, student, starts_at=(now - timedelta(minutes=minutes_ago)).isoformat(), **fields)
        return lesson["id"]

    free = await started(300)
    imported = await started(240)
    held = await started(180, status="held")
    ended = await started(61)
    running = await started(59)
    for lesson_id in (free, imported):
        await _as_the_import_cancels(session, {"id": lesson_id})
    await _patch(client, {"id": free}, billable=False)

    not_confirmed = (await client.get("/lessons", params={"ended": "true", "confirmed": "false"})).json()

    assert [lesson["id"] for lesson in not_confirmed["items"]] == [imported, ended]
    assert not_confirmed["total"] == 2
    assert await _ids(client, ended="false") == [running]
    assert await _ids(client, confirmed="true") == [free, held]
    assert await _ids(client, billable="true") == [held]
    assert await _ids(client, payer_id=str(student)) == [held]
    assert await _ids(client, payer_id=str(uuid.uuid4())) == []


@pytest.mark.parametrize(
    ("flags", "state"),
    [({}, "in_calendar"), ({"changed": True}, "changed"), ({"changed": True, "vanished": True}, "vanished")],
    ids=["in-calendar", "changed", "vanished"],
)
async def test_a_lessons_calendar_state_follows_its_occurrence_as_last_seen(
    client: AsyncClient, session: AsyncSession, student: uuid.UUID, flags: dict[str, bool], state: str
):
    lesson = await _with_occurrence(session, student, **flags)

    read = (await client.get(f"/lessons/{lesson.id}")).json()

    assert (read["calendar_state"], read["planned_starts_at"], read["planned_minutes"]) == (
        state,
        "2026-11-02T14:45:00Z",
        50,
    )


async def test_a_page_of_lessons_names_and_prices_its_rows_at_a_fixed_number_of_statements(
    client: AsyncClient, session: AsyncSession, statements: list[str]
):
    """BIL-23, BIL-29: names, payers, rates, manual marks and charges are read once per page, not once per row."""

    async def new_student() -> uuid.UUID:
        role = StudentRoleData(preferred_meeting_tool=PreferredMeetingTool.DISCORD)
        lastname = f"{chr(ord('A') + len(names_given))}"
        names_given.append(lastname)
        return (await persons.create_person(session, firstname="Student", lastname=lastname, student=role)).id

    names_given: list[str] = []
    first = await new_student()
    ticked = await _with_occurrence(session, first)
    assert (await _patch(client, {"id": str(ticked.id)}, status="held")).status_code == 200

    async def measured() -> tuple[list[dict[str, Any]], int]:
        statements.clear()
        response = await client.get("/lessons", params={"limit": 50})
        return response.json()["items"], len(statements)

    _, alone = await measured()
    student = first
    for day in range(49):
        student = await new_student() if day % 7 == 0 else student
        starts_at = f"2026-11-{day % 28 + 1:02d}T{8 + day // 28:02d}:00:00+01:00"
        await _add(client, student, starts_at=starts_at, status="held")
        if day == 0:
            await _with_occurrence(session, student)
    items, full = await measured()

    assert (len(items), full) == (50, alone)
    students = {uuid.UUID(item["student_id"]) for item in items}
    names = {party_id: party_detail(await load_party(session, party_id)).display_name for party_id in students}
    assert len(students) == 8
    assert [item["student_name"] for item in items] == [names[uuid.UUID(item["student_id"])] for item in items]


# --- held only from shortly before the start (SF2-8, decision AO; BIL-53) ---

TICK_START = datetime(2026, 11, 10, 15, tzinfo=UTC)
RAN = TICK_START - timedelta(days=1)


@pytest.mark.parametrize("ahead", [timedelta(minutes=30), timedelta(minutes=30, seconds=1)], ids=["30m", "30m1s"])
@pytest.mark.parametrize(
    ("first", "change", "refused"),
    [
        (None, None, []),
        ({"starts_at": TICK_START}, {"status": LessonStatus.HELD}, [(TICK_START, LessonStatus.PLANNED, False)]),
        ({"starts_at": RAN, "status": LessonStatus.HELD}, {"starts_at": TICK_START}, [(RAN, LessonStatus.HELD, True)]),
    ],
    ids=["create", "tick", "move"],
)
async def test_a_lesson_is_held_only_from_30_minutes_before_its_start(
    session: AsyncSession, student: uuid.UUID, first: Any, change: Any, refused: list[Any], ahead: timedelta
):
    await open_prepaid_account(session, student, opened_on=date(2026, 11, 1), charging=CHARGING)
    new = partial(lessons.create_lesson, session, student_id=student, subject="Mathe", minutes=60, charging=CHARGING)
    late, now = ahead > timedelta(minutes=30), TICK_START - ahead
    with pytest.raises(LessonNotStartedError) if late else nullcontext():
        if first is None:
            await new(starts_at=TICK_START, status=LessonStatus.HELD, now=now)
        else:
            lesson = await new(**first)
            await lessons.update_lesson(session, lesson.id, now=now, charging=CHARGING, **change)
    stored = await session.execute(
        select(Lesson.starts_at, Lesson.status, LessonCharge.id.is_not(None))
        .outerjoin(LessonCharge, (LessonCharge.lesson_id == Lesson.id) & LessonCharge.voided_at.is_(None))
        .where(Lesson.student_party_id == student)
    )
    assert list(stored.tuples()) == (refused if late else [(TICK_START, LessonStatus.HELD, True)])


async def test_the_routes_refuse_a_tick_ahead_and_never_a_cancellation(client: AsyncClient, student: uuid.UUID):
    ahead = (datetime.now(UTC) + timedelta(hours=2)).replace(second=0, microsecond=0).isoformat()
    created = await client.post("/lessons", json=_body(student, starts_at=ahead, status="held"))
    lesson = await _add(client, student, starts_at=ahead)
    refused = [created, await _patch(client, lesson, status="held")]
    put = f"/lessons/{lesson['id']}/cancellation"
    cancelled = [await client.put(put, json={"kind": "family", "status": s}) for s in ("cancelled", "not_held")]
    assert [(r.status_code, _error(r)) for r in refused] == [(422, "lesson_not_started")] * 2
    assert [(r.status_code, r.json()["status"]) for r in cancelled] == [(200, "cancelled"), (200, "not_held")]
    assert await _ids(client, student_id=str(student)) == [lesson["id"]]


@pytest.mark.parametrize("ahead", [timedelta(minutes=30), timedelta(minutes=30, seconds=1)], ids=["30m", "30m1s"])
async def test_the_list_and_the_quote_call_holdable_what_a_tick_would_take(
    session: AsyncSession, student: uuid.UUID, ahead: timedelta
):
    """Decision AO: the boundary of `test_a_lesson_is_held_only_from_30_minutes_before_its_start`, on the same clock;
    `holdable` splits the undecided lessons into those a tick would take and the rest."""
    now = TICK_START - ahead
    new = partial(lessons.create_lesson, session, student_id=student, subject="Mathe", minutes=60, charging=CHARGING)
    await new(starts_at=RAN - timedelta(days=1), status=LessonStatus.HELD, decided=True, now=now)
    ran, next_up = [(await new(starts_at=at)).id for at in (RAN, TICK_START)]

    async def listed(holdable: bool) -> list[uuid.UUID]:
        page = await lessons.list_lessons(
            session, limit=10, offset=0, student_id=student, confirmed=False, holdable=holdable, now=now
        )
        return [lesson.id for lesson in page[0]]

    quote = await lessons.quote_lesson(
        session, student_id=student, starts_at=TICK_START, minutes=60, default_cents_per_hour=3000, now=now
    )

    late = ahead > timedelta(minutes=30)
    assert (await listed(True), await listed(False)) == (([ran], [next_up]) if late else ([ran, next_up], []))
    assert quote.holdable is not late


async def test_the_routes_answer_holdable_on_the_apis_clock(client: AsyncClient, student: uuid.UUID):
    minute = datetime.now(UTC).replace(second=0, microsecond=0)
    starts = [(minute + ahead).isoformat() for ahead in (timedelta(minutes=30), timedelta(hours=2))]
    soon, later = [(await _add(client, student, starts_at=at))["id"] for at in starts]
    quotes = [
        await client.post("/lessons/quote", json={"student_id": str(student), "starts_at": at, "minutes": 60})
        for at in starts
    ]
    listed = [await _ids(client, holdable=value, confirmed="false") for value in ("true", "false")]
    assert listed == [[soon], [later]]
    assert [quote.json()["holdable"] for quote in quotes] == [True, False]
