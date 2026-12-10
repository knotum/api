"""The ``calendar.tag_event`` handler (calendar-categories spec, P0-9; "Rules", decisions N, P and V; ADR 0011,
point 4) on Postgres, against Microsoft Graph behind ``FakeGraph``'s ``httpx.MockTransport``.

Every doubt ends without a write: each test asserts the requests the fake saw, by name, and the body of every write.
The worker's side - retries, the report, a storm of notifications - is in ``test_calendar_tagging_worker.py``.
"""

import asyncio
import dataclasses
import json
import uuid
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest

from app.core.config import CalendarCategory, CalendarRule, CalendarSettings
from app.core.logging import LogFormat, LoggingSettings, LogLevel, configure_logging
from app.integrations.config import IntegrationMode
from app.integrations.errors import (
    IdentityCheckError,
    IntegrationError,
    IntegrationRejectedError,
    OutcomeUnknownError,
)
from app.integrations.graph.credential import TokenCache
from app.services.calendar.tagging import EXCEPTION_CATEGORY_CHANGED, EXCEPTION_CATEGORY_UNCHECKED, tag_event
from app.services.jobs.handler import JobContext
from tests.db.calendar.tagging_support import (
    CONNECT,
    EVENT_PATH,
    EXPANDED,
    GONE,
    IDENTITY,
    PRIVATE,
    READ,
    WRITE,
    WRITTEN,
    add_mailbox,
    calls,
    handler,
    job_context,
    master,
    payload,
    single,
    written,
)
from tests.integrations.graph.fake_graph import DEFAULT_CALENDAR_PATH, FakeGraph, default_calendar

pytestmark = pytest.mark.db

NOT_TEAMS = {"isOnlineMeeting": False, "onlineMeetingProvider": None}
PHONE = {"displayName": "+49 170 0000000", "locationType": "default"}


async def _run(context: JobContext, fake: FakeGraph, *, rules: Any = None) -> str | None:
    mailbox_id = await add_mailbox(context.database, rules=rules)
    return await handler(fake)(context, payload(mailbox_id))


# --- decision N and the table of "Rules": every doubt ends without a write ---


@pytest.mark.parametrize(
    "event",
    [
        single(categories=["Abgesagt"]),
        single(type="occurrence", seriesMasterId="AAMkSyntheticMasterId=="),
        master(categories=["Abgesagt"]),
        GONE,
        single(location=None, **NOT_TEAMS),
    ],
    ids=["category", "occurrence", "tagged-master", "vanished", "no-location"],
)
async def test_an_event_the_rules_leave_alone_is_read_once_and_never_written(
    tagging: JobContext, fake: FakeGraph, event: httpx.Response
):
    fake.on("GET", EVENT_PATH, event)

    assert await _run(tagging, fake) is None

    assert calls(fake) == [*CONNECT, READ]
    assert written(fake) == []


@pytest.mark.parametrize("gone", [False, True], ids=["inactive", "gone"])
async def test_an_inactive_or_missing_mailbox_reaches_no_graph(tagging: JobContext, fake: FakeGraph, gone: bool):
    mailbox_id = uuid.uuid4() if gone else await add_mailbox(tagging.database, active=False)

    assert await handler(fake)(tagging, payload(mailbox_id)) is None

    assert fake.requests == []


# --- the default rules on a single instance ---


@pytest.mark.parametrize(
    ("event", "category"),
    [
        (single(location=PHONE, **NOT_TEAMS), "Telefon"),
        (single(isOnlineMeeting=False), "Teams"),
        (single(onlineMeetingProvider="unknown"), "Teams"),
    ],
    ids=["phone", "teams-by-provider", "teams-by-flag"],
)
async def test_a_single_instance_gets_the_one_category_of_the_first_matching_rule(
    tagging: JobContext, fake: FakeGraph, event: httpx.Response, category: str
):
    """Each row reads one field Graph answers into the rules' event; the rules themselves are unit tests."""
    fake.on("GET", EVENT_PATH, event)
    fake.on("PATCH", EVENT_PATH, WRITTEN)

    assert await _run(tagging, fake) is None

    assert calls(fake) == [*CONNECT, READ, WRITE]
    assert written(fake) == [{"categories": [category]}]


@pytest.mark.parametrize(
    ("rules", "written_"),
    [([{"title": "physik mit *", "category": "Discord"}], [{"categories": ["Discord"]}]), ([], [])],
    ids=["own-rule", "no-rule"],
)
async def test_a_mailboxs_own_rules_replace_the_global_ones(
    tagging: JobContext, fake: FakeGraph, rules: list[dict[str, str]], written_: list[dict[str, list[str]]]
):
    fake.on("GET", EVENT_PATH, single())
    fake.on("PATCH", EVENT_PATH, WRITTEN)

    await _run(tagging, fake, rules=rules)

    assert written(fake) == written_


@pytest.mark.parametrize("category", ["Abgesagt", "Discord"], ids=["manual", "configured-no-longer"])
async def test_stored_rules_that_no_longer_pass_fail_the_job_before_any_graph_request(
    db, graph_credential, tagging: JobContext, fake: FakeGraph, category: str
):
    """The rules passed when they were stored; the configuration now has ``Discord`` no more, and never lets a rule
    set the manual ``Abgesagt``."""
    calendar = CalendarSettings(
        _env_file=None,
        categories=(
            CalendarCategory(name="Teams", color="preset8"),
            CalendarCategory(name="Abgesagt", color="preset12", manual=True),
        ),
        rules=(CalendarRule(title="* mit *", category="Teams"),),
    )
    context = job_context(db, graph_credential, calendar=calendar)

    with pytest.raises(ValueError):
        await _run(context, fake, rules=[{"title": "* mit *", "category": category}])

    assert fake.requests == []


async def test_a_rule_that_names_a_manual_category_never_reaches_graph_even_past_the_settings(
    db, graph_credential, tagging: JobContext, fake: FakeGraph
):
    """Settings built without validation - the promise of decision N holds in the handler as well."""
    calendar = CalendarSettings.model_construct(
        categories=(CalendarCategory(name="Abgesagt", color="preset12", manual=True),),
        rules=(CalendarRule(title="* mit *", category="Abgesagt"),),
    )
    context = job_context(db, graph_credential, calendar=calendar)
    fake.on("GET", EVENT_PATH, single())

    with pytest.raises(ValueError):
        await _run(context, fake)

    assert written(fake) == []


# --- the echo of its own write, and repeating ---


async def test_the_job_for_the_echo_of_its_own_write_writes_nothing(tagging: JobContext, fake: FakeGraph):
    fake.on("GET", EVENT_PATH, single(), single(categories=["Teams"]))
    fake.on("PATCH", EVENT_PATH, WRITTEN)
    mailbox_id = await add_mailbox(tagging.database)
    tag = handler(fake, TokenCache())

    await tag(tagging, payload(mailbox_id))
    await tag(tagging, payload(mailbox_id))

    assert calls(fake) == [*CONNECT, READ, WRITE, IDENTITY, READ]
    assert written(fake) == [{"categories": ["Teams"]}]


# --- decision P: a series master ---


async def test_a_master_is_read_read_with_its_exceptions_written_and_read_again(tagging: JobContext, fake: FakeGraph):
    exceptions = {"AAMkSyntheticExceptionA==": ["Abgesagt"], "AAMkSyntheticExceptionB==": []}
    fake.on(
        "GET",
        EVENT_PATH,
        master(),
        master(exceptions=exceptions),
        master(categories=["Teams"], exceptions=exceptions),
    )
    fake.on("PATCH", EVENT_PATH, WRITTEN)

    assert await _run(tagging, fake) is None

    assert calls(fake) == [*CONNECT, READ, EXPANDED, WRITE, EXPANDED]
    assert written(fake) == [{"categories": ["Teams"]}]


@pytest.mark.parametrize(
    "expanded",
    [
        master(categories=["Abgesagt"], exceptions={}),
        master(exceptions={}, location=PHONE, isOnlineMeeting=False, onlineMeetingProvider=None),
        single(exceptionOccurrences=[]),
        GONE,
    ],
    ids=["category-appeared", "other-rule", "no-longer-a-master", "vanished"],
)
async def test_a_master_is_decided_on_the_read_with_its_exceptions(
    tagging: JobContext, fake: FakeGraph, expanded: httpx.Response
):
    fake.on("GET", EVENT_PATH, master(), expanded)
    fake.on("PATCH", EVENT_PATH, WRITTEN)

    assert await _run(tagging, fake) is None

    assert calls(fake) == [*CONNECT, READ, EXPANDED]
    assert written(fake) == []


@pytest.mark.parametrize(
    ("after", "finding"),
    [
        ({"AAMkSyntheticExceptionA==": ["Abgesagt"], "AAMkSyntheticExceptionB==": []}, None),
        (
            {
                "AAMkSyntheticExceptionA==": ["Abgesagt"],
                "AAMkSyntheticExceptionB==": [],
                "AAMkSyntheticExceptionC==": ["Teams"],
            },
            None,
        ),
        ({"AAMkSyntheticExceptionA==": ["Teams"], "AAMkSyntheticExceptionB==": []}, EXCEPTION_CATEGORY_CHANGED),
        ({"AAMkSyntheticExceptionB==": []}, EXCEPTION_CATEGORY_CHANGED),
    ],
    ids=["unchanged", "new-exception", "category-replaced", "exception-vanished"],
)
async def test_an_exception_whose_categories_differ_after_the_write_is_the_finding_and_nothing_is_written_back(
    tagging: JobContext, fake: FakeGraph, after: dict[str, list[str]], finding: str | None
):
    before = {"AAMkSyntheticExceptionA==": ["Abgesagt"], "AAMkSyntheticExceptionB==": []}
    fake.on("GET", EVENT_PATH, master(), master(exceptions=before), master(categories=["Teams"], exceptions=after))
    fake.on("PATCH", EVENT_PATH, WRITTEN)

    assert await _run(tagging, fake) == finding

    assert calls(fake) == [*CONNECT, READ, EXPANDED, WRITE, EXPANDED]
    assert written(fake) == [{"categories": ["Teams"]}]


async def test_a_master_that_is_gone_after_the_write_ends_without_a_finding(tagging: JobContext, fake: FakeGraph):
    fake.on("GET", EVENT_PATH, master(), master(exceptions={"AAMkSyntheticExceptionA==": ["Abgesagt"]}), GONE)
    fake.on("PATCH", EVENT_PATH, WRITTEN)

    assert await _run(tagging, fake) is None

    assert calls(fake) == [*CONNECT, READ, EXPANDED, WRITE, EXPANDED]


# --- decision V: dry_run ---


@pytest.mark.parametrize(
    ("answers", "expected"),
    [
        ([single()], [*CONNECT, READ]),
        ([master(), master(exceptions={"AAMkSyntheticExceptionA==": ["Abgesagt"]})], [*CONNECT, READ, EXPANDED]),
    ],
    ids=["single", "master"],
)
async def test_in_dry_run_the_job_logs_the_category_it_would_set_and_succeeds(
    db, graph_credential, tagging: JobContext, fake: FakeGraph, restore_logging, capsys, answers, expected
):
    configure_logging(LoggingSettings(level=LogLevel.DEBUG, format=LogFormat.JSON))
    capsys.readouterr()
    context = job_context(db, graph_credential, mode=IntegrationMode.DRY_RUN)
    fake.on("GET", EVENT_PATH, *answers)

    assert await _run(context, fake) is None

    assert calls(fake) == expected
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    (planned,) = [line for line in lines if line["event"] == "calendar_tag_planned"]
    assert planned["category"] == "Teams"
    assert planned["kind"] == "calendar.tag_event"
    assert not [line for line in lines if line["event"] == "calendar_event_tagged"]
    for line in lines:
        text = json.dumps(line)
        assert "PlannedRequest" not in text
        for private in (*PRIVATE, "AAMkSyntheticExceptionA==", "Abgesagt"):
            assert private not in text


# --- errors propagate for the worker's retry ---


@pytest.mark.parametrize(
    ("route", "answer", "error"),
    [
        (("PATCH", EVENT_PATH), httpx.Response(429, headers={"Retry-After": "120"}), IntegrationRejectedError),
        (("PATCH", EVENT_PATH), httpx.ReadTimeout("synthetic"), OutcomeUnknownError),
        (("GET", DEFAULT_CALENDAR_PATH), default_calendar("someone-else@example.org"), IdentityCheckError),
    ],
    ids=["throttled-write", "write-timeout", "identity"],
)
async def test_an_integration_error_propagates_unchanged(
    tagging: JobContext, fake: FakeGraph, route: tuple[str, str], answer, error: type[Exception]
):
    fake.on("GET", EVENT_PATH, single())
    fake.on(*route, answer)

    with pytest.raises(error):
        await _run(tagging, fake)

    assert len(written(fake)) <= 1


# --- logs ---


async def test_no_log_line_names_the_event_the_address_a_subject_or_a_location(
    tagging: JobContext, fake: FakeGraph, restore_logging, capsys, caplog
):
    configure_logging(LoggingSettings(level=LogLevel.DEBUG, format=LogFormat.JSON))
    capsys.readouterr()
    exceptions = {"AAMkSyntheticExceptionA==": ["Abgesagt"]}
    fake.on(
        "GET",
        EVENT_PATH,
        single(location=PHONE, **NOT_TEAMS),
        single(categories=["Telefon"]),
        GONE,
        master(),
        master(exceptions=exceptions),
        master(categories=["Teams"], exceptions={}),
    )
    fake.on("PATCH", EVENT_PATH, WRITTEN)
    mailbox_id = await add_mailbox(tagging.database)
    tag = handler(fake)

    results = [await tag(tagging, payload(mailbox_id)) for _ in range(4)]

    assert results == [None, None, None, EXCEPTION_CATEGORY_CHANGED]
    output = capsys.readouterr().out
    lines = [json.loads(line) for line in output.splitlines()]
    tagged = [line for line in lines if line["event"] == "calendar_event_tagged"]
    assert [(line["category"], line["event_type"]) for line in tagged] == [
        ("Telefon", "singleInstance"),
        ("Teams", "seriesMaster"),
    ]
    assert {line["mailbox_id"] for line in tagged} == {str(mailbox_id)}
    assert [line["reason"] for line in lines if line["event"] == "calendar_event_left"] == [
        "not_classified",
        "event_gone",
    ]
    assert [line["event"] for line in lines if line["event"] == "calendar_exception_category_changed"]
    for text in (output, caplog.text):
        for private in (*PRIVATE, "+49 170 0000000", "AAMkSyntheticExceptionA==", "Abgesagt"):
            assert private not in text


# --- the read after a master's write fails: the finding is that nothing could be compared ---


@pytest.mark.parametrize(
    "after",
    [
        httpx.Response(503),
        httpx.ConnectError("synthetic"),
        httpx.Response(200, json={"id": "AAMkSyntheticEventId7f3a==", "type": "seriesMaster"}),
        master(
            categories=["Teams"],
            exceptions={"AAMkSyntheticExceptionA==": ["Abgesagt"]},
            **{"exceptionOccurrences@odata.nextLink": "https://graph.microsoft.com/v1.0/next"},
        ),
    ],
    ids=["5xx", "transport", "unreadable", "paged-exceptions"],
)
async def test_a_failing_read_after_the_masters_write_is_reported_as_unchecked(
    tagging: JobContext, fake: FakeGraph, restore_logging, capsys, after
):
    configure_logging(LoggingSettings(level=LogLevel.DEBUG, format=LogFormat.JSON))
    capsys.readouterr()
    fake.on("GET", EVENT_PATH, master(), master(exceptions={"AAMkSyntheticExceptionA==": ["Abgesagt"]}), after)
    fake.on("PATCH", EVENT_PATH, WRITTEN)

    assert await _run(tagging, fake) == EXCEPTION_CATEGORY_UNCHECKED

    assert written(fake) == [{"categories": ["Teams"]}]
    assert calls(fake)[-3:] == [EXPANDED, WRITE, EXPANDED]
    output = capsys.readouterr().out
    (line,) = [json.loads(line) for line in output.splitlines() if "calendar_exception_check_failed" in line]
    assert line["error"] in {"IntegrationUnavailableError", "IntegrationRejectedError", "UnexpectedResponseError"}
    for private in PRIVATE:
        assert private not in output


async def test_a_read_after_the_write_that_is_cancelled_is_never_caught(tagging: JobContext, fake: FakeGraph):
    def cancelled(request: httpx.Request) -> httpx.Response:
        raise asyncio.CancelledError

    fake.on("GET", EVENT_PATH, master(), master(exceptions={}), cancelled)
    fake.on("PATCH", EVENT_PATH, WRITTEN)

    with pytest.raises(asyncio.CancelledError):
        await _run(tagging, fake)


async def test_an_error_of_the_read_after_the_write_that_is_no_integration_error_propagates(
    tagging: JobContext, fake: FakeGraph
):
    """Only an ``IntegrationError`` is the finding ``ExceptionCategoryUnchecked``; a bug is no finding."""

    def broken(request: httpx.Request) -> httpx.Response:
        raise RuntimeError("synthetic")

    fake.on("GET", EVENT_PATH, master(), master(exceptions={}), broken)
    fake.on("PATCH", EVENT_PATH, WRITTEN)

    with pytest.raises(RuntimeError):
        await _run(tagging, fake)


async def test_an_error_before_the_write_still_propagates(tagging: JobContext, fake: FakeGraph):
    fake.on("GET", EVENT_PATH, master(), httpx.Response(503))

    with pytest.raises(IntegrationError):
        await _run(tagging, fake)

    assert written(fake) == []


# --- no connection is held while Graph is called ---


async def test_no_database_connection_is_checked_out_during_any_graph_request(db, tagging: JobContext, fake: FakeGraph):
    held: list[int] = []

    def watched(request: httpx.Request) -> httpx.Response:
        held.append(db.engine.pool.checkedout())
        return fake(request)

    exceptions = {"AAMkSyntheticExceptionA==": ["Abgesagt"]}
    fake.on(
        "GET", EVENT_PATH, master(), master(exceptions=exceptions), master(categories=["Teams"], exceptions=exceptions)
    )
    fake.on("PATCH", EVENT_PATH, WRITTEN)
    mailbox_id = await add_mailbox(tagging.database)

    await tag_event(tagging, payload(mailbox_id), transport=httpx.MockTransport(watched), tokens=TokenCache())

    assert calls(fake) == [*CONNECT, READ, EXPANDED, WRITE, EXPANDED]
    assert held == [0] * len(fake.requests)


# --- a payload of another shape fails before any database or Graph call ---


class _NoDatabase:
    def __init__(self) -> None:
        self.sessions = 0

    @asynccontextmanager
    async def session(self, **options: object):
        self.sessions += 1
        raise AssertionError("no session for a malformed payload")
        yield


@pytest.mark.parametrize(
    ("job_payload", "error"),
    [
        (None, TypeError),
        ({"mailbox_id": "not-a-uuid", "event_id": "AAMkSyntheticEventId7f3a=="}, ValueError),
        ({"mailbox_id": str(uuid.uuid4()), "event_id": 42}, TypeError),
        ({"mailbox_id": str(uuid.uuid4()), "event_id": ""}, ValueError),
        ({"mailbox_id": str(uuid.uuid4())}, TypeError),
    ],
    ids=["none", "bad-uuid", "int-event", "empty-event", "no-event"],
)
async def test_a_malformed_payload_fails_before_any_session_or_graph_request(
    tagging: JobContext, fake: FakeGraph, job_payload, error: type[Exception]
):
    database = _NoDatabase()
    context = dataclasses.replace(tagging, database=database)

    with pytest.raises(error) as raised:
        await handler(fake)(context, job_payload)

    assert database.sessions == 0
    assert fake.requests == []
    assert "not-a-uuid" not in str(raised.value)
    assert "AAMkSyntheticEventId7f3a==" not in str(raised.value)
