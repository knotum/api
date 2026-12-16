"""The calendar routes (billing spec, SF4-3), on Postgres, with Graph behind a mocked transport.

`POST /calendar/import` answers with counts only and maps every failure of the calendar to `502
calendar_unavailable`, writing nothing; `GET /calendar/events` lists what waits or changed; `assign` and `dismiss`
act on one occurrence. Every name is synthetic.
"""

import datetime as dt
import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.billing.params import get_calendar_reader
from app.core.db.models import CalendarAlias, CalendarEvent, Lesson
from app.core.logging import LogFormat, LoggingSettings, LogLevel, configure_logging
from app.integrations.graph import client as graph_client
from app.integrations.graph.client import READ_DEADLINE_SECONDS
from app.integrations.graph.config import GraphSettings
from app.main import app
from app.services.billing import calendar, lessons
from app.services.billing.errors import CalendarEventNotAssignableError
from app.services.crm import companies
from tests.db.billing.calendar_support import (
    MAX,
    answer_view,
    fixture_events,
    graph_event,
    graph_settings,
    new_student,
    reader,
    snapshot,
)
from tests.integrations.graph.fake_graph import (
    CALENDARS,
    GRAPH_HOST,
    TOKEN_REQUEST,
    VIEW_PATH,
    Credential,
    FakeGraph,
    answer,
)

pytestmark = pytest.mark.db

IMPORT = "/calendar/import"
EVENTS = "/calendar/events"
SYNC_STATUS = "/sync-status"
G2_RANGE = {"first_day": "2026-11-23", "last_day": "2026-12-13"}
DAY = dt.date(2026, 12, 2)
ONE_DAY = {"first_day": DAY.isoformat(), "last_day": DAY.isoformat()}
START = dt.datetime(2026, 12, 2, 15, tzinfo=dt.UTC)
UNAVAILABLE = {"detail": "The lesson calendar could not be read", "code": "calendar_unavailable"}


@pytest.fixture(scope="module")
def credential() -> Credential:
    return Credential.generate()


@pytest.fixture
def fake() -> FakeGraph:
    return FakeGraph()


@pytest.fixture
def settings(credential: Credential) -> GraphSettings:
    return graph_settings(credential)


@pytest.fixture
async def api(client: AsyncClient, fake: FakeGraph, settings: GraphSettings) -> AsyncIterator[AsyncClient]:
    """The billing client, its import reading the fake; ``client`` clears the override afterwards."""
    app.dependency_overrides[get_calendar_reader] = lambda: reader(fake, settings)
    yield client


@pytest.fixture
def restore_logging():
    yield
    configure_logging(LoggingSettings())


async def _import(api: AsyncClient, days: dict[str, str]) -> dict[str, Any]:
    response = await api.post(IMPORT, json=days)
    assert response.status_code == 200, response.text
    return response.json()


async def _event_id(session: AsyncSession, external_id: str) -> uuid.UUID:
    return (await session.scalars(select(CalendarEvent.id).where(CalendarEvent.external_id == external_id))).one()


async def _waiting(api: AsyncClient, fake: FakeGraph, session: AsyncSession) -> uuid.UUID:
    """One occurrence of `DAY` that waits for an assignment: its name matches nobody."""
    answer_view(fake, [graph_event("waiting", "Mathe mit Student Z", START)])
    await _import(api, ONE_DAY)
    return await _event_id(session, "waiting")


# --- import ---


async def test_the_import_and_the_sync_status_answer_with_counts_only_and_log_no_name(
    api: AsyncClient, fake: FakeGraph, session: AsyncSession, restore_logging, capsys, caplog
):
    """A successful import is the calendar's last sync; a failing one changes nothing there (BIL-27)."""
    configure_logging(LoggingSettings(level=LogLevel.DEBUG, format=LogFormat.JSON))
    capsys.readouterr()
    await new_student(session, MAX)
    answer_view(fake, [*fixture_events("g2-series-first-read"), graph_event("waiting", "Mathe mit Student Z", START)])
    never = (await api.get(SYNC_STATUS)).json()

    response = await api.post(IMPORT, json=G2_RANGE)
    synced = await api.get(SYNC_STATUS)
    fake.on("GET", VIEW_PATH, answer("g6-mailbox-outside-scope"))
    failed = await api.post(IMPORT, json=G2_RANGE)
    after_failure = await api.get(SYNC_STATUS)

    counts = {
        "occurrences": 4,
        "lessons_created": 3,
        "lessons_updated": 0,
        "lessons_removed": 0,
        "changed": 0,
        "unassigned": 1,
        "deleted": 0,
    }
    assert response.status_code == 200
    assert response.json() == counts
    assert (failed.status_code, failed.json()) == (502, UNAVAILABLE)
    assert never == {
        source: {"source": source, "succeeded_at": None, "attempted_at": None, "failure": None, "counts": None}
        for source in ("calendar_import", "invoice_refresh")
    }
    calendar_import = synced.json()["calendar_import"]
    assert calendar_import == {
        "source": "calendar_import",
        "succeeded_at": calendar_import["attempted_at"],
        "attempted_at": calendar_import["attempted_at"],
        "failure": None,
        "counts": counts,
    }
    assert calendar_import["attempted_at"] is not None
    assert synced.json()["invoice_refresh"] == never["invoice_refresh"]
    assert after_failure.json() == synced.json()
    output = capsys.readouterr().out + caplog.text
    assert '"calendar_imported"' in output and '"calendar_unavailable"' in output
    for text in (response.text, failed.text, synced.text, output):
        for name in ("Max", "Mustermann", "Student Z", "Mathematik", "Mathe mit"):
            assert name not in text


@pytest.mark.parametrize(
    "failure",
    ["refused", "identity", "unavailable", "transport", "unexpected", "token", "settings"],
)
async def test_every_failure_of_the_calendar_is_502_calendar_unavailable_and_writes_nothing(
    api: AsyncClient, fake: FakeGraph, session: AsyncSession, failure: str
):
    await new_student(session, MAX)
    answer_view(fake, fixture_events("g2-series-first-read"))
    await _import(api, G2_RANGE)
    answer_view(fake, fixture_events("g2-series-second-read"))
    before = await snapshot(session)
    match failure:
        case "refused":
            fake.on("GET", VIEW_PATH, answer("g6-mailbox-outside-scope"))
        case "identity":
            fake.on("GET", CALENDARS["request"]["path"], httpx.Response(200, json={"value": []}))
        case "unavailable":
            fake.on("GET", VIEW_PATH, httpx.Response(503, json={"error": {"code": "ServiceUnavailable"}}))
        case "transport":
            fake.on("GET", VIEW_PATH, httpx.ConnectError("connection refused"))
        case "unexpected":
            fake.on("GET", VIEW_PATH, httpx.Response(200, content=b"<html>not json</html>"))
        case "token":
            fake.on("POST", TOKEN_REQUEST["path"], answer("g7-token-error"))
        case "settings":
            app.dependency_overrides[get_calendar_reader] = lambda: reader(fake, GraphSettings(_env_file=None))

    response = await api.post(IMPORT, json=G2_RANGE)

    assert (response.status_code, response.json()) == (502, UNAVAILABLE)
    assert await snapshot(session) == before


class Clock:
    """A monotonic clock the test moves - the Graph client's deadline reads it."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.mark.parametrize("bound", ["deadline-mid-listing", "deadline-at-the-token", "page-cap"])
async def test_a_read_cut_by_the_graph_clients_bounds_is_502_and_hands_over_nothing(
    api: AsyncClient,
    fake: FakeGraph,
    session: AsyncSession,
    settings: GraphSettings,
    monkeypatch: pytest.MonkeyPatch,
    bound: str,
):
    """The client ends one read within its deadline and refuses a listing past its page cap - never cut short. Each
    page holds G2's second read, which would move a lesson: no row changes, so no partial listing reached the
    import."""
    await new_student(session, MAX)
    answer_view(fake, fixture_events("g2-series-first-read"))
    await _import(api, G2_RANGE)
    before = await snapshot(session)
    clock = Clock()
    page = {
        "value": fixture_events("g2-series-second-read"),
        "@odata.nextLink": f"https://{GRAPH_HOST}{VIEW_PATH}?$skip=1",
    }

    def slow_page(request: httpx.Request) -> httpx.Response:
        clock.now += 50
        return httpx.Response(200, json=page)

    def slow_token(request: httpx.Request) -> httpx.Response:
        clock.now += READ_DEADLINE_SECONDS
        return answer("g7-token-response")

    match bound:
        case "deadline-mid-listing":
            fake.on("GET", VIEW_PATH, slow_page)
        case "deadline-at-the-token":
            fake.on("POST", TOKEN_REQUEST["path"], slow_token)
        case "page-cap":
            monkeypatch.setattr(graph_client, "MAX_PAGES", 3)
            fake.on("GET", VIEW_PATH, httpx.Response(200, json=page))
    app.dependency_overrides[get_calendar_reader] = lambda: reader(fake, settings, clock)

    response = await api.post(IMPORT, json=G2_RANGE)

    assert (response.status_code, response.json()) == (502, UNAVAILABLE)
    assert await snapshot(session) == before
    views = sum(request.url.path == VIEW_PATH for request in fake.requests)
    assert views == {"deadline-mid-listing": 1 + 3, "deadline-at-the-token": 1, "page-cap": 1 + 3}[bound]


# --- the list ---


async def test_the_list_holds_what_waits_and_what_changed_by_start(
    api: AsyncClient, fake: FakeGraph, session: AsyncSession
):
    await new_student(session, MAX)
    first_read = fixture_events("g2-series-first-read")
    waiting = graph_event("waiting", "Mathe mit Student Z", dt.datetime(2026, 11, 30, 15, tzinfo=dt.UTC))
    phone = graph_event("phone", "Mathe mit Student Y", START, categories=["Telefon"])
    answer_view(fake, [*first_read, waiting, phone])
    await _import(api, G2_RANGE)
    ticked = (await session.scalars(select(Lesson).order_by(Lesson.starts_at).offset(1))).first()
    assert ticked is not None
    patched = await api.patch(f"/lessons/{ticked.id}", json={"status": "held"})
    assert patched.status_code == 200
    answer_view(fake, [*fixture_events("g2-series-second-read"), waiting, phone])
    await _import(api, G2_RANGE)

    listed = (await api.get(EVENTS)).json()

    assert listed["total"] == 2
    first, second = listed["items"]
    assert first == {
        "id": str(await _event_id(session, "waiting")),
        "starts_at": "2026-11-30T15:00:00Z",
        "ends_at": "2026-11-30T16:00:00Z",
        "title_subject": "Mathe",
        "title_name": "Student Z",
        "cancelled": False,
        "reason": "unmatched",
        "changed": False,
        "vanished": False,
        "lesson_id": None,
        "student_name": None,
        "minutes": 60,
        "last_seen_at": first["last_seen_at"],
    }
    assert (
        second["starts_at"],
        second["changed"],
        second["lesson_id"],
        second["title_name"],
        second["student_name"],
        second["minutes"],
    ) == ("2026-12-03T14:00:00Z", True, str(ticked.id), None, "Max Mustermann", 60)


BERLIN_DAY_START = dt.datetime(2026, 12, 1, 23, tzinfo=dt.UTC)


@pytest.mark.parametrize(
    ("reads", "listed"),
    [
        ([[graph_event("e", "Mathe mit Student Z", START, 45)]], ("unmatched", 45, None)),
        ([[graph_event("e", "Mathe Student Z", START, 90)]], ("no_title_pattern", 90, None)),
        ([[graph_event("e", "Mathe mit Student Z", START, 50)]], ("duration", None, None)),
        (
            [[graph_event("e", "Mathe mit Student Z", START + dt.timedelta(seconds=30))]],
            ("duration", None, None),
        ),
        (
            [
                [graph_event("e", "Mathe mit Max Mustermann", START)],
                [graph_event("e", "Mathe mit Max Mustermann", BERLIN_DAY_START, 1440, all_day=True)],
            ],
            ("all_day", None, "Max Mustermann"),
        ),
    ],
    ids=["a-lesson-length", "without-the-title-pattern", "off-the-quarter-hour", "off-the-minute", "all-day"],
)
async def test_the_list_gives_the_appointments_length_as_a_lessons_minutes_and_the_lessons_student(
    api: AsyncClient,
    fake: FakeGraph,
    session: AsyncSession,
    reads: list[list[dict[str, Any]]],
    listed: tuple[str, int | None, str | None],
):
    """BIL-49: `null` minutes where no lesson can last that long, or for an all-day entry - whose 1440 minutes
    would pass as one - and the student's name only beside a lesson; the all-day row's lesson is flagged."""
    await new_student(session, MAX)
    for read in reads:
        answer_view(fake, read)
        await _import(api, ONE_DAY)

    (item,) = (await api.get(EVENTS)).json()["items"]

    assert (item["reason"], item["minutes"], item["student_name"]) == listed


async def test_the_list_names_its_students_at_a_fixed_number_of_statements(
    api: AsyncClient, fake: FakeGraph, session: AsyncSession, statements: list[str]
):
    """BIL-49: the names of a page's students are read once per page, not once per row."""
    students = [("Student", f"Name{index}") for index in range(5)]
    for student in students:
        await new_student(session, student)
    names = [" ".join(student) for student in students]
    for all_day in (False, True):
        answer_view(
            fake,
            [
                graph_event(
                    f"e{index}",
                    f"Mathe mit {name}",
                    BERLIN_DAY_START if all_day else START,
                    60 * 24 if all_day else 60,
                    all_day=all_day,
                )
                for index, name in enumerate(names)
            ],
        )
        await _import(api, ONE_DAY)

    async def measured(limit: int) -> tuple[list[str], int]:
        statements.clear()
        items = (await api.get(EVENTS, params={"limit": limit})).json()["items"]
        return [item["student_name"] for item in items], len(statements)

    _, alone = await measured(1)
    listed, full = await measured(len(names))

    assert (sorted(listed), full) == (names, alone)


# --- assign ---


async def test_assign_creates_the_lesson_through_the_lesson_services_and_clears_the_name(
    api: AsyncClient, fake: FakeGraph, session: AsyncSession
):
    student = await new_student(session, ("Moritz", "Beispiel"))
    event_id = await _waiting(api, fake, session)

    response = await api.post(
        f"{EVENTS}/{event_id}/assign",
        json={"student_id": str(student), "subject": " Mathe ", "minutes": 45, "alias": "Student Z"},
    )

    assert response.status_code == 201
    lesson = response.json()
    assert response.headers["location"] == f"/api/v1/billing/lessons/{lesson['id']}"
    assert (lesson["student_id"], lesson["subject"], lesson["minutes"], lesson["status"]) == (
        str(student),
        "Mathe",
        45,
        "planned",
    )
    assert lesson["starts_at"] == "2026-12-02T15:00:00Z"
    event = await session.get(CalendarEvent, event_id, populate_existing=True)
    # The name goes (PD13); the reason it waited for stays, as the rules' answer the assignment acknowledged.
    assert event is not None and (event.title_name, event.reason) == (None, "unmatched")
    assert (await api.get(EVENTS)).json()["total"] == 0
    aliases = list(await session.scalars(select(CalendarAlias.name_normalized)))
    assert aliases == ["student z"]
    # The alias holds for the next import: the occurrence keeps its one lesson, and the rules now agree with it -
    # no difference, though the lesson is 45 minutes and the appointment 60.
    counts = await _import(api, ONE_DAY)
    assert (counts["lessons_created"], counts["changed"]) == (0, 0)


async def test_assign_of_a_cancelled_occurrence_creates_a_cancelled_lesson(
    api: AsyncClient, fake: FakeGraph, session: AsyncSession
):
    student = await new_student(session, ("Moritz", "Beispiel"))
    answer_view(fake, [graph_event("late", "Mathe mit Student Z", START, categories=["Abgesagt"])])
    await _import(api, ONE_DAY)

    response = await api.post(
        f"{EVENTS}/{await _event_id(session, 'late')}/assign",
        json={"student_id": str(student), "subject": "Mathe", "minutes": 60},
    )

    lesson = response.json()
    assert (response.status_code, lesson["status"], lesson["billable"], lesson["confirmed_at"]) == (
        201,
        "cancelled",
        False,
        None,
    )


async def test_a_second_assign_is_calendar_event_already_assigned(
    api: AsyncClient, fake: FakeGraph, session: AsyncSession
):
    student = await new_student(session, ("Moritz", "Beispiel"))
    event_id = await _waiting(api, fake, session)
    body = {"student_id": str(student), "subject": "Mathe", "minutes": 60}
    assert (await api.post(f"{EVENTS}/{event_id}/assign", json=body)).status_code == 201

    response = await api.post(f"{EVENTS}/{event_id}/assign", json={**body, "minutes": 45})

    assert (response.status_code, response.json()) == (
        409,
        {"detail": "The calendar event already has a lesson", "code": "calendar_event_already_assigned"},
    )
    assert await session.scalar(select(func.count()).select_from(Lesson)) == 1


async def test_assign_of_an_occurrence_the_import_matched_is_calendar_event_already_assigned(
    api: AsyncClient, fake: FakeGraph, session: AsyncSession
):
    student = await new_student(session, MAX)
    answer_view(fake, [graph_event("matched", "Mathe mit Max Mustermann", START)])
    await _import(api, ONE_DAY)

    response = await api.post(
        f"{EVENTS}/{await _event_id(session, 'matched')}/assign",
        json={"student_id": str(student), "subject": "Mathe", "minutes": 60},
    )

    assert response.json()["code"] == "calendar_event_already_assigned"


async def test_assign_of_an_unknown_occurrence_is_calendar_event_not_found(api: AsyncClient, student: uuid.UUID):
    response = await api.post(
        f"{EVENTS}/{uuid.uuid4()}/assign", json={"student_id": str(student), "subject": "Mathe", "minutes": 60}
    )

    assert (response.status_code, response.json()) == (
        404,
        {"detail": "Calendar event not found", "code": "calendar_event_not_found"},
    )


async def test_assign_to_a_party_that_is_no_student_is_unknown_student_and_writes_nothing(
    api: AsyncClient, fake: FakeGraph, session: AsyncSession
):
    company = await companies.create_company(session, name="Company A")
    event_id = await _waiting(api, fake, session)
    before = await snapshot(session)

    for party_id in (company.id, uuid.uuid4()):
        response = await api.post(
            f"{EVENTS}/{event_id}/assign",
            json={"student_id": str(party_id), "subject": "Mathe", "minutes": 60, "alias": "Student Z"},
        )
        assert (response.status_code, response.json()["code"]) == (422, "unknown_student")

    assert await snapshot(session) == before
    assert await session.scalar(select(func.count()).select_from(CalendarAlias)) == 0


async def test_assign_with_an_alias_that_exists_writes_nothing(
    api: AsyncClient, fake: FakeGraph, session: AsyncSession
):
    student = await new_student(session, ("Moritz", "Beispiel"))
    stored = await api.post("/calendar/aliases", json={"name": "Student Z", "student_id": str(student)})
    assert stored.status_code == 201
    other = await new_student(session, ("Lena", "Beispiel"))
    answer_view(fake, [graph_event("waiting", "Mathe mit Student Q", START)])
    await _import(api, ONE_DAY)
    before = await snapshot(session)

    response = await api.post(
        f"{EVENTS}/{await _event_id(session, 'waiting')}/assign",
        json={"student_id": str(other), "subject": "Mathe", "minutes": 60, "alias": "student-z"},
    )

    assert (response.status_code, response.json()["code"]) == (409, "calendar_alias_already_exists")
    assert await snapshot(session) == before


def _graph_time(moment: dt.datetime) -> dict[str, str]:
    """Graph's ``dateTimeTimeZone`` with all seven fractional digits, so a fraction of a second reaches the import."""
    return {"dateTime": f"{moment:%Y-%m-%dT%H:%M:%S}.{moment.microsecond:06d}0", "timeZone": "UTC"}


async def _waiting_at(
    api: AsyncClient, fake: FakeGraph, session: AsyncSession, start: dt.timedelta, end: dt.timedelta
) -> uuid.UUID:
    """One occurrence of `DAY` from `START` to an hour later, moved by ``start`` and ``end``; it waits as `duration`."""
    event = graph_event("odd", "Mathe mit Student Z", START)
    answer_view(
        fake,
        [{**event, "start": _graph_time(START + start), "end": _graph_time(START + dt.timedelta(hours=1) + end)}],
    )
    await _import(api, ONE_DAY)
    return await _event_id(session, "odd")


@pytest.mark.parametrize(
    "offset", [dt.timedelta(seconds=30), dt.timedelta(milliseconds=500)], ids=["seconds", "milliseconds"]
)
async def test_assign_of_an_occurrence_that_starts_off_the_minute_is_calendar_event_not_assignable(
    api: AsyncClient, fake: FakeGraph, session: AsyncSession, student: uuid.UUID, offset: dt.timedelta
):
    """Its lesson would start at `16:00:30` beside one set at `16:00`: nothing is written - no alias, no lesson, no
    acknowledgment - and the occurrence still waits."""
    event_id = await _waiting_at(api, fake, session, offset, offset)
    before = await snapshot(session)

    response = await api.post(
        f"{EVENTS}/{event_id}/assign",
        json={"student_id": str(student), "subject": "Mathe", "minutes": 60, "alias": "Student Z"},
    )

    assert (response.status_code, response.json()) == (
        422,
        {
            "detail": "The calendar event cannot become a lesson: its start is not on a whole minute",
            "code": "calendar_event_not_assignable",
        },
    )
    assert await snapshot(session) == before
    assert await session.scalar(select(func.count()).select_from(CalendarAlias)) == 0
    listed = (await api.get(EVENTS)).json()["items"]
    assert [(item["id"], item["reason"], item["lesson_id"]) for item in listed] == [(str(event_id), "duration", None)]


async def test_assign_refuses_a_start_off_the_minute_before_it_stores_the_alias(
    api: AsyncClient, fake: FakeGraph, session: AsyncSession, student: uuid.UUID
):
    """The service writes nothing first - not only the request's rollback keeps the alias out."""
    event_id = await _waiting_at(api, fake, session, dt.timedelta(seconds=30), dt.timedelta(seconds=30))

    with pytest.raises(CalendarEventNotAssignableError):
        await calendar.assign_event(
            session, event_id, student_id=student, subject="Mathe", minutes=60, alias="Student Z"
        )

    assert await session.scalar(select(func.count()).select_from(CalendarAlias)) == 0


async def test_assign_of_an_occurrence_off_the_minute_that_has_a_lesson_is_calendar_event_already_assigned(
    api: AsyncClient, fake: FakeGraph, session: AsyncSession, student: uuid.UUID
):
    """A lesson at `16:00:30`, as the import stored it before the minute rule: that it has one is the answer."""
    off = dt.timedelta(seconds=30)
    event_id = await _waiting_at(api, fake, session, off, off)
    await lessons.create_lesson(
        session, student_id=student, subject="Mathe", starts_at=START + off, minutes=60, calendar_event_id=event_id
    )

    response = await api.post(
        f"{EVENTS}/{event_id}/assign", json={"student_id": str(student), "subject": "Mathe", "minutes": 60}
    )

    assert (response.status_code, response.json()["code"]) == (409, "calendar_event_already_assigned")


async def test_assign_of_an_occurrence_that_only_ends_off_the_minute_starts_its_lesson_at_the_minute(
    api: AsyncClient, fake: FakeGraph, session: AsyncSession, student: uuid.UUID
):
    """`minutes` comes from the request: only the start becomes the lesson's, so `16:00` to `17:00:30` is assignable."""
    event_id = await _waiting_at(api, fake, session, dt.timedelta(), dt.timedelta(seconds=30))

    response = await api.post(
        f"{EVENTS}/{event_id}/assign", json={"student_id": str(student), "subject": "Mathe", "minutes": 60}
    )

    assert response.status_code == 201, response.text
    assert (response.json()["starts_at"], response.json()["minutes"]) == ("2026-12-02T15:00:00Z", 60)


# --- dismiss ---


async def test_dismiss_takes_an_occurrence_off_the_list_and_is_idempotent(
    api: AsyncClient, fake: FakeGraph, session: AsyncSession
):
    event_id = await _waiting(api, fake, session)
    assert (await api.get(EVENTS)).json()["total"] == 1

    first = await api.post(f"{EVENTS}/{event_id}/dismiss")
    after_first = await snapshot(session)
    second = await api.post(f"{EVENTS}/{event_id}/dismiss")

    assert (first.status_code, second.status_code) == (204, 204)
    assert await snapshot(session) == after_first
    assert (await api.get(EVENTS)).json() == {"items": [], "total": 0, "limit": 50, "offset": 0}
    event = await session.get(CalendarEvent, event_id, populate_existing=True)
    assert event is not None and (event.dismissed, event.title_name) == (True, None)


async def test_dismiss_of_an_unknown_occurrence_is_calendar_event_not_found(api: AsyncClient):
    response = await api.post(f"{EVENTS}/{uuid.uuid4()}/dismiss")

    assert (response.status_code, response.json()) == (
        404,
        {"detail": "Calendar event not found", "code": "calendar_event_not_found"},
    )
