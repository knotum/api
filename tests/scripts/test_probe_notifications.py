"""The refusals and safety defaults of the notification probes (``scripts/graph/probe_notifications.py``).

Synthetic data and mocked HTTP only: every Graph request goes to an ``httpx.MockTransport`` and the token comes from
a stub, so ``msal`` is never imported. How faithfully the probes read and report Graph is the maintainer's to check
by hand; these tests guard what a probe against a live mailbox must never get wrong (DP-4, DP-9 in
``docs/testing.md``).
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest

from scripts.graph import probe_notifications as pn

MAILBOX = "lessons@example.org"
OUTSIDE = "someone-else@example.org"
TENANT_ID = "00000000-0000-0000-0000-00000000aaaa"
CLIENT_ID = "00000000-0000-0000-0000-00000000bbbb"
CALENDAR_NAME = "Unterricht"
TOKEN = "synthetic-token"
NOTIFICATION_URL = "https://forge.example.org/graph/notifications"
LIFECYCLE_URL = "https://forge.example.org/graph/lifecycle"
SUBSCRIPTION_ID = "11111111-2222-3333-4444-555555555555"
SECOND_SUBSCRIPTION_ID = "66666666-7777-8888-9999-000000000000"
MASTER_ID = "AAMkSyntheticMaster=="
OTHER_MASTER_ID = "AAMkSyntheticAnotherMaster=="  # sorts before MASTER_ID: the lookup reads it first
OCCURRENCE_IDS = ["AAMkSyntheticOcc1==", "AAMkSyntheticOcc2==", "AAMkSyntheticOcc3=="]
ODD_ID = "AAMkSynthetic.Odd%2F=="  # outside the assumed alphabet: '.' and '%'
ETAG = 'W/"synthetic-etag"'
TODAY = date(2026, 11, 30)

EVENTS = f"/v1.0/users/{MAILBOX}/events"
MASTER = f"{EVENTS}/{MASTER_ID}"
SUBSCRIPTIONS = "/v1.0/subscriptions"

Handler = Callable[[httpx.Request], httpx.Response]


class Recorded:
    """Every request a probe sent, and every pause it took."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.sleeps: list[float] = []

    def calls(self) -> list[tuple[str, str]]:
        return [(request.method, request.url.path) for request in self.requests]

    def bodies(self, method: str) -> list[dict[str, Any]]:
        return [json.loads(request.content) for request in self.requests if request.method == method]

    def deletes(self) -> list[str]:
        return [path for method, path in self.calls() if method == "DELETE"]


def _graph_error(status: int, code: str) -> httpx.Response:
    # Graph's message names the mailbox and the existing subscription: it must never reach the output.
    return httpx.Response(
        status, json={"error": {"code": code, "message": f"{MAILBOX} {SUBSCRIPTION_ID} already exists"}}
    )


def _raising(make: Callable[[httpx.Request], BaseException]) -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        raise make(request)

    return handler


_timing_out = _raising(lambda request: httpx.ReadTimeout(f"no answer for {MAILBOX}", request=request))


def _env_file(tmp_path: Path) -> Path:
    for name in ("cert.pem", "key.pem"):
        (tmp_path / name).write_text("synthetic")
    settings = {
        "GRAPH__TENANT_ID": TENANT_ID,
        "GRAPH__CLIENT_ID": CLIENT_ID,
        "GRAPH__CERTIFICATE_PATH": str(tmp_path / "cert.pem"),
        "GRAPH__PRIVATE_KEY_PATH": str(tmp_path / "key.pem"),
        "GRAPH__MAILBOX": MAILBOX,
        "GRAPH__CALENDAR_NAME": CALENDAR_NAME,
    }
    env_file = tmp_path / "graph.env"
    env_file.write_text("\n".join(f"{key}={value}" for key, value in settings.items()))
    for path in (env_file, tmp_path / "key.pem"):
        path.chmod(0o600)
    return env_file


def _run(tmp_path: Path, handler: Handler, *argv: str) -> tuple[int, Recorded]:
    recorded = Recorded()

    def recording(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "graph.microsoft.com"
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        recorded.requests.append(request)
        return handler(request)

    status = pn.main(
        ["--env-file", str(_env_file(tmp_path)), *argv],
        token_provider=lambda config: TOKEN,
        transport=httpx.MockTransport(recording),
        sleep=recorded.sleeps.append,
        today=lambda: TODAY,
    )
    return status, recorded


def _assert_safe(output: str, recorded: Recorded) -> None:
    """No address, token, tenant data, URL, id, etag or clientState - lists of leaks, so a failure names them."""
    posted = recorded.bodies("POST")
    client_states = [body["clientState"] for body in posted if "clientState" in body]
    transactions = [body["transactionId"] for body in posted if "transactionId" in body]
    secrets = [MAILBOX, OUTSIDE, TOKEN, TENANT_ID, CLIENT_ID, CALENDAR_NAME, "forge.example.org"]
    ids = [SUBSCRIPTION_ID, SECOND_SUBSCRIPTION_ID, MASTER_ID, OTHER_MASTER_ID, *OCCURRENCE_IDS, ODD_ID]
    leaks = [*secrets, *client_states, *transactions, *ids, ETAG, "Erika", "Privat"]
    assert [leak for leak in leaks if leak.casefold() in output.casefold()] == []
    assert "already exists" not in output


# region SP-1


def _sp1_handler(
    *,
    first: httpx.Response | None = None,
    second: httpx.Response | None = None,
    outside: httpx.Response | None = None,
) -> Handler:
    posts = iter(["first", "second"])
    client_states: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "POST" and path == SUBSCRIPTIONS:
            body = json.loads(request.content)
            client_states.append(body["clientState"])
            if body["resource"] == f"users/{OUTSIDE}/events":
                return outside or _graph_error(403, "ExtensionError")
            if next(posts) == "second":
                return second or _graph_error(409, "Conflict")
            # Graph's answer echoes the clientState.
            return first or httpx.Response(201, json={"id": SUBSCRIPTION_ID, **body})
        if request.method == "GET" and path == SUBSCRIPTIONS:
            listed = {
                "id": SUBSCRIPTION_ID,
                "resource": f"Users/{MAILBOX.upper()}/Events",
                "changeType": "created,updated",
                # Graph withholds it; were it listed, the probe must still not echo it.
                "clientState": client_states[0] if client_states else None,
                "notificationUrl": NOTIFICATION_URL,
            }
            return httpx.Response(200, json={"value": [listed]})
        if request.method == "DELETE" and path.startswith(f"{SUBSCRIPTIONS}/"):
            return httpx.Response(204)
        raise AssertionError(f"unexpected {request.method} {path}")

    return handler


SP1_ARGS = ("sp1", "--notification-url", NOTIFICATION_URL, "--lifecycle-url", LIFECYCLE_URL)


@pytest.mark.parametrize(
    ("outside", "deleted", "verdict"),
    [
        (None, [SUBSCRIPTION_ID], "refused by authorisation (HTTP 403 (ExtensionError)) - as expected"),
        (
            _graph_error(400, "InvalidRequest"),
            [SUBSCRIPTION_ID],
            "bad request - inconclusive (HTTP 400 (InvalidRequest)) - not a refusal by RBAC",
        ),
        (
            httpx.Response(201, json={"id": SECOND_SUBSCRIPTION_ID}),
            [SECOND_SUBSCRIPTION_ID, SUBSCRIPTION_ID],
            "created (HTTP 201) - NOT refused",
        ),
    ],
    ids=["outside refused", "outside bad request", "outside not refused"],
)
def test_sp1_deletes_every_subscription_it_created(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    outside: httpx.Response | None,
    deleted: list[str],
    verdict: str,
) -> None:
    """Only a 403 outside the scope is a refusal by authorisation; whatever was created is deleted."""
    status, recorded = _run(tmp_path, _sp1_handler(outside=outside), *SP1_ARGS, "--outside", OUTSIDE)

    output = capsys.readouterr().out
    assert status == 0
    (outside_line,) = [line for line in output.splitlines() if line.startswith("create on users/{outside}/events: ")]
    assert outside_line.endswith(verdict)
    assert [method for method, _ in recorded.calls() if method != "GET"] == ["POST"] * 3 + ["DELETE"] * len(deleted)
    assert recorded.deletes() == [f"{SUBSCRIPTIONS}/{subscription}" for subscription in deleted]
    assert len({body["clientState"] for body in recorded.bodies("POST")}) == 3
    _assert_safe(output, recorded)


def test_sp1_cleans_up_when_a_later_step_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    base = _sp1_handler(second=httpx.Response(201, json={"id": SECOND_SUBSCRIPTION_ID}))

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return _graph_error(500, "InternalServerError")
        return base(request)

    status, recorded = _run(tmp_path, handler, *SP1_ARGS)

    captured = capsys.readouterr()
    assert status == 1
    assert recorded.deletes() == [f"{SUBSCRIPTIONS}/{SECOND_SUBSCRIPTION_ID}", f"{SUBSCRIPTIONS}/{SUBSCRIPTION_ID}"]
    assert captured.err.strip() == "error: Microsoft Graph answered 500 (InternalServerError)"
    _assert_safe(captured.out + captured.err, recorded)


@pytest.mark.parametrize(
    ("answers", "sleeps"),
    [
        ([_graph_error(500, "InternalServerError")], []),
        # A throttled cleanup delete is sent once more, then it stays a failure.
        ([httpx.Response(429, headers={"Retry-After": "3"}), httpx.Response(429)], [3.0]),
    ],
    ids=["server error", "throttled twice"],
)
def test_sp1_names_what_its_cleanup_left_behind(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], answers: list[httpx.Response], sleeps: list[float]
) -> None:
    base = _sp1_handler()
    pending = iter(answers)

    def handler(request: httpx.Request) -> httpx.Response:
        return next(pending) if request.method == "DELETE" else base(request)

    status, recorded = _run(tmp_path, handler, *SP1_ARGS)

    captured = capsys.readouterr()
    assert status == 1
    assert recorded.deletes() == [f"{SUBSCRIPTIONS}/{SUBSCRIPTION_ID}"] * len(answers)
    assert recorded.sleeps == sleeps
    assert "cleanup: FAILED to delete subscription 1 [" in captured.out
    assert "it expires by itself within 60 minutes" in captured.out
    assert "left something behind" in captured.err
    _assert_safe(captured.out + captured.err, recorded)


def test_a_cleanup_delete_that_raises_does_not_stop_the_rest(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = _sp1_handler(second=httpx.Response(201, json={"id": SECOND_SUBSCRIPTION_ID}))

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "DELETE" and request.url.path.endswith(SECOND_SUBSCRIPTION_ID):
            raise httpx.ConnectError(f"cannot reach {MAILBOX}", request=request)
        return base(request)

    status, recorded = _run(tmp_path, handler, *SP1_ARGS)

    captured = capsys.readouterr()
    assert status == 1
    assert recorded.deletes() == [f"{SUBSCRIPTIONS}/{SECOND_SUBSCRIPTION_ID}", f"{SUBSCRIPTIONS}/{SUBSCRIPTION_ID}"]
    assert "FAILED to delete subscription 2 [" in captured.out
    assert "(request to Microsoft Graph failed: ConnectError)" in captured.out
    assert "cleanup: subscription 1 [" in captured.out
    _assert_safe(captured.out + captured.err, recorded)


def test_a_write_is_sent_once_even_when_throttled(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        return httpx.Response(429, headers={"Retry-After": "0"})

    status, recorded = _run(tmp_path, handler, *SP1_ARGS)

    assert status == 0
    assert recorded.calls() == [("POST", SUBSCRIPTIONS)]
    assert recorded.sleeps == []


@pytest.mark.parametrize(
    ("make_handler", "expected_status", "named"),
    [
        (
            lambda: _timing_out,
            1,
            "subscription 1: outcome unknown - a subscription may exist; it expires by itself within 60",
        ),
        (
            # A fresh handler per run: its POST count is state.
            lambda: _sp1_handler(first=_graph_error(503, "ServiceUnavailable")),
            0,
            "subscription 1: a server error leaves the outcome unknown - a subscription may exist",
        ),
    ],
    ids=["timeout", "server error"],
)
def test_sp1_names_a_create_with_an_unknown_outcome(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    make_handler: Callable[[], Handler],
    expected_status: int,
    named: str,
) -> None:
    status, recorded = _run(tmp_path, make_handler(), *SP1_ARGS)

    captured = capsys.readouterr()
    assert status == expected_status
    assert named in captured.out
    _assert_safe(captured.out + captured.err, recorded)


def test_sp1_names_a_second_create_with_an_unknown_outcome_and_still_deletes_the_first(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = _sp1_handler()
    posts = iter([False, True])

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and next(posts):
            raise httpx.ReadTimeout("timed out", request=request)
        return base(request)

    status, recorded = _run(tmp_path, handler, *SP1_ARGS)

    output = capsys.readouterr().out
    assert status == 1
    assert "subscription 2: outcome unknown - a subscription may exist" in output
    assert recorded.deletes() == [f"{SUBSCRIPTIONS}/{SUBSCRIPTION_ID}"]


def test_an_interrupt_in_the_probe_still_cleans_up_and_returns_130(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = _sp1_handler(second=httpx.Response(201, json={"id": SECOND_SUBSCRIPTION_ID}))

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            raise KeyboardInterrupt
        return base(request)

    status, recorded = _run(tmp_path, handler, *SP1_ARGS)

    captured = capsys.readouterr()
    assert status == 130
    assert recorded.deletes() == [f"{SUBSCRIPTIONS}/{SECOND_SUBSCRIPTION_ID}", f"{SUBSCRIPTIONS}/{SUBSCRIPTION_ID}"]
    assert captured.err.strip() == "error: interrupted; see the cleanup lines for anything left behind"
    assert "Traceback" not in captured.out + captured.err


def test_an_interrupt_during_the_cleanup_names_everything_it_leaves(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = _sp1_handler(second=httpx.Response(201, json={"id": SECOND_SUBSCRIPTION_ID}))

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "DELETE":
            raise KeyboardInterrupt
        return base(request)

    status, recorded = _run(tmp_path, handler, *SP1_ARGS)

    output = capsys.readouterr().out
    assert status == 130
    assert recorded.deletes() == [f"{SUBSCRIPTIONS}/{SECOND_SUBSCRIPTION_ID}"]
    assert "cleanup: interrupted, subscription 2 [" in output
    assert "cleanup: interrupted, subscription 1 [" in output
    assert output.count("NOT deleted; it expires by itself within 60 minutes") == 2


@pytest.mark.parametrize(
    ("arguments", "planted"),
    [
        (["--notification-url", "http://erika.example.org/x", "--lifecycle-url", LIFECYCLE_URL], "erika"),
        (["--notification-url", NOTIFICATION_URL, "--lifecycle-url", "ftp://erika.example.org/x"], "erika"),
        ([*SP1_ARGS[1:], "--outside", MAILBOX.upper()], MAILBOX),
        ([*SP1_ARGS[1:], "--outside", "erika-mustermann"], "erika"),
        ([*SP1_ARGS[1:], "--second-notification-url", NOTIFICATION_URL], "forge.example.org"),
    ],
    ids=["http notification url", "other scheme", "outside is the mailbox", "outside no address", "same url"],
)
def test_sp1_refuses_bad_arguments_before_any_request_without_echoing_them(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], arguments: list[str], planted: str
) -> None:
    status, recorded = _run(tmp_path, _sp1_handler(), "sp1", *arguments)

    captured = capsys.readouterr()
    assert status == 1
    assert recorded.requests == []
    assert captured.err.startswith("error: ")
    assert planted.casefold() not in (captured.out + captured.err).casefold()


@pytest.mark.parametrize(
    ("resource", "expected"),
    [
        (f"Users/{MAILBOX.upper()}/Events", "Users/{mailbox}/Events"),
        ("users/lessons%40example.org/events", "users/{mailbox}/events"),
        (f"users/{TENANT_ID}/events", "users/{id}/events"),
        ("users/erika@example.org/events", "(withheld: it holds another address)"),
        ("users/erika%40example.org/events", "(withheld: it holds another address)"),
        ("users/erika%2540example.org/events", "(withheld: it holds another address)"),
    ],
    ids=["case", "percent-encoded", "guid", "other address", "other address encoded", "encoded twice"],
)
def test_a_resource_is_spelled_with_placeholders_and_never_names_another_address(resource: str, expected: str) -> None:
    assert pn.spell_resource(resource, {MAILBOX: "{mailbox}"}) == expected


# endregion


# region SP-2

# The master's read answers with a subject and a location: neither may reach the output.
NESTED_MASTER = {
    "@odata.etag": ETAG,
    "id": MASTER_ID,
    "subject": "Privat Erika",
    "location": {"displayName": "Privat Erika"},
    "exceptionOccurrences": [{"id": OCCURRENCE_IDS[1], "categories": ["Abgesagt", "Privat Erika"]}],
}


class Series:
    """A synthetic series in a mocked mailbox; the create's answer, a failing step and the nested read can be set."""

    def __init__(
        self,
        *,
        create: Handler | None = None,
        fail: tuple[str, str] | None = None,
        listed: bool = True,
        nested: dict[str, Any] | None = None,
    ) -> None:
        self.create = create
        self.fail = fail
        self.listed = listed
        self.nested = nested or NESTED_MASTER
        self.transaction_id: str | None = None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path, method, params = request.url.path, request.method, request.url.params
        if self.fail and (method, path) == self.fail:
            return _graph_error(500, "InternalServerError")
        if method == "POST" and path == EVENTS:
            self.transaction_id = json.loads(request.content)["transactionId"]
            if self.create:
                return self.create(request)
            return httpx.Response(201, json={"id": MASTER_ID, "subject": pn.PROBE_TITLE})
        if method == "GET" and path == f"{MASTER}/instances":
            occurrences = [
                {"id": occurrence, "type": "occurrence", "categories": [], "start": {"dateTime": f"2031-12-0{day}"}}
                for day, occurrence in enumerate(OCCURRENCE_IDS, start=1)
            ]
            return httpx.Response(200, json={"value": occurrences})
        if method == "PATCH" and path in (MASTER, *(f"{EVENTS}/{occurrence}" for occurrence in OCCURRENCE_IDS)):
            return httpx.Response(200, json={"id": MASTER_ID})
        if method == "GET" and path == MASTER and "$expand" in params:
            return httpx.Response(200, json=self.nested)
        if method == "GET" and path == MASTER:
            body = {"@odata.etag": ETAG, "id": MASTER_ID, "categories": []}
            return httpx.Response(200, json=body | {"transactionId": self.transaction_id})
        if method == "GET" and path.startswith(f"{EVENTS}/") and params.get("$select") == "id,transactionId":
            return httpx.Response(200, json={"id": OTHER_MASTER_ID, "transactionId": "someone else's"})
        if method == "GET" and path == f"/v1.0/users/{MAILBOX}/calendar/calendarView":
            view = [{"id": "AAMkSyntheticView==", "type": "occurrence", "seriesMasterId": OTHER_MASTER_ID}]
            if self.listed:
                view.append({"id": OCCURRENCE_IDS[0], "type": "occurrence", "seriesMasterId": MASTER_ID})
            return httpx.Response(200, json={"value": view})
        if method == "DELETE" and path == MASTER:
            return httpx.Response(204)
        raise AssertionError(f"unexpected {method} {path}")


def test_sp2_creates_a_silent_far_future_series_and_deletes_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    status, recorded = _run(tmp_path, Series(), "sp2")

    output = capsys.readouterr().out
    assert status == 0
    # Each write once: the create, two occurrences, the master and the two If-Match patches, then the cleanup.
    assert [method for method, _ in recorded.calls() if method != "GET"] == ["POST", *["PATCH"] * 5, "DELETE"]
    assert recorded.deletes() == [MASTER]
    (created,) = recorded.bodies("POST")
    assert created["subject"].startswith("knotum API probe SP-2")
    assert " mit " not in created["subject"]  # no rule of the spec may ever match the probe's series
    assert (created["isReminderOn"], created["isOnlineMeeting"], created["showAs"]) == (False, False, "free")
    assert created["attendees"] == [] and created["categories"] == []
    assert len(created["transactionId"]) >= 32
    assert date.fromisoformat(created["recurrence"]["range"]["startDate"]).year >= TODAY.year + 5
    assert created["recurrence"]["range"]["numberOfOccurrences"] == 3
    _assert_safe(output, recorded)


def test_sp2_names_the_characters_of_an_id_outside_the_alphabet_but_never_the_id(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    nested = {"id": MASTER_ID, "exceptionOccurrences": [{"id": ODD_ID, "categories": ["Abgesagt"]}]}

    status, recorded = _run(tmp_path, Series(nested=nested), "sp2")

    output = capsys.readouterr().out
    assert status == 0
    assert "offending characters: '%', '.'" in output
    assert "Odd" not in output
    _assert_safe(output, recorded)


@pytest.mark.parametrize(
    ("ids", "expected"),
    [
        (["AAMk Odd\n"], "false (1 checked); offending characters: '\\n', ' '"),
        (["AAMkü"], "false (1 checked); offending characters: 'ü'"),
        (["A" * 513], "false (1 checked); offending characters: none (a length outside 1 to 512)"),
        ([""], "false (1 checked); offending characters: none (a length outside 1 to 512)"),
    ],
    ids=["space and newline", "not ascii", "too long", "empty"],
)
def test_the_id_alphabet_check_names_characters_only(ids: list[object], expected: str) -> None:
    assert pn.id_alphabet(ids) == expected


@pytest.mark.parametrize(
    "failing",
    [
        ("GET", f"{MASTER}/instances"),
        ("PATCH", f"{EVENTS}/{OCCURRENCE_IDS[1]}"),
        ("PATCH", f"{EVENTS}/{OCCURRENCE_IDS[2]}"),
        ("PATCH", MASTER),
    ],
    ids=["instances", "occurrence 2", "occurrence 3", "master"],
)
def test_sp2_deletes_the_series_when_a_step_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], failing: tuple[str, str]
) -> None:
    status, recorded = _run(tmp_path, Series(fail=failing), "sp2")

    captured = capsys.readouterr()
    assert status == 1
    assert recorded.calls()[-1] == ("DELETE", MASTER)
    assert "cleanup: the test series [" in captured.out
    assert "error: Microsoft Graph answered 500 (InternalServerError)" in captured.err
    _assert_safe(captured.out + captured.err, recorded)


def test_sp2_deletes_nothing_when_the_create_was_refused(tmp_path: Path) -> None:
    status, recorded = _run(tmp_path, Series(create=lambda request: _graph_error(403, "ErrorAccessDenied")), "sp2")

    assert status == 1
    assert recorded.calls() == [("POST", EVENTS)]


@pytest.mark.parametrize(
    "create",
    [
        _timing_out,
        lambda request: httpx.Response(201, text="not json"),
        lambda request: _graph_error(504, "GatewayTimeout"),
        _raising(lambda request: KeyboardInterrupt()),
    ],
    ids=["timeout", "no json", "server error", "interrupt"],
)
def test_sp2_finds_a_series_with_an_unknown_outcome_by_its_transaction_id(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], create: Handler
) -> None:
    status, recorded = _run(tmp_path, Series(create=create), "sp2")

    captured = capsys.readouterr()
    assert status in (1, 130)
    view = recorded.requests[1]
    assert (view.method, view.url.path) == ("GET", f"/v1.0/users/{MAILBOX}/calendar/calendarView")
    assert view.url.params["startDateTime"].startswith(recorded.bodies("POST")[0]["recurrence"]["range"]["startDate"])
    # The other series in the window is read but never deleted: only the transactionId decides.
    assert recorded.deletes() == [MASTER]
    assert "outcome unknown - the cleanup looks for it by its transactionId" in captured.out
    assert "cleanup: the test series found by its transactionId and deleted" in captured.out
    _assert_safe(captured.out + captured.err, recorded)


@pytest.mark.parametrize(
    ("series", "deleted", "named"),
    [
        (
            # Only the other series is in the window: it is read, never deleted.
            lambda: Series(create=_timing_out, listed=False),
            [],
            "cleanup: FAILED to delete the test series (not found by its transactionId); delete it by hand",
        ),
        (lambda: Series(fail=("DELETE", MASTER)), [MASTER], "cleanup: FAILED to delete the test series ["),
    ],
    ids=["unknown outcome, not found", "delete failed"],
)
def test_sp2_names_the_series_it_could_not_delete(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], series: Callable[[], Series], deleted: list[str], named: str
) -> None:
    status, recorded = _run(tmp_path, series(), "sp2")

    captured = capsys.readouterr()
    assert status == 1
    assert recorded.deletes() == deleted
    assert named in captured.out
    assert "its title starts with 'knotum API probe SP-2', its first occurrence is on 20" in captured.out
    _assert_safe(captured.out + captured.err, recorded)


# endregion


# region SP-3


def test_sp3_only_reads_and_names_no_other_category_calendar_or_address(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    categories = [
        {"displayName": "Discord", "color": "preset4"},
        {"displayName": "Telefon", "color": "Erika Mustermann"},
        {"displayName": "Erika Mustermann", "color": "preset1"},
    ]
    calendars = [
        {"name": CALENDAR_NAME, "isDefaultCalendar": True, "owner": {"address": MAILBOX.upper()}},
        {"name": "Privat Erika", "isDefaultCalendar": False, "owner": {"address": OUTSIDE}},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        values = categories if request.url.path.endswith("/outlook/masterCategories") else calendars
        return httpx.Response(200, json={"value": values})

    status, recorded = _run(tmp_path, handler, "sp3")

    output = capsys.readouterr().out
    assert status == 0
    assert {method for method, _ in recorded.calls()} == {"GET"}
    _assert_safe(output, recorded)


@pytest.mark.parametrize(
    "next_link",
    [
        "https://graph.example.org/v1.0/steal",
        "https://graph.microsoft.com.example.org/v1.0/users",
        "https://graph.microsoft.com@example.org/v1.0/users",
        "https://graph.microsoft.com:8443/v1.0/users",
        "http://graph.microsoft.com/v1.0/users",
        "https://graph.microsoft.com/beta/users",
    ],
)
def test_a_next_link_to_another_host_gets_no_token(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], next_link: str
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"value": [], "@odata.nextLink": next_link})

    status, recorded = _run(tmp_path, handler, "sp3")

    captured = capsys.readouterr()
    assert status == 1
    assert len(recorded.requests) == 1
    assert captured.err.strip() == "error: refusing to send the token outside Microsoft Graph"


# endregion


# region Guards


class _DerivedTransport(httpx.MockTransport):
    """Derives from the mock but may override anything: only exactly ``httpx.MockTransport`` reaches no network."""


@pytest.mark.parametrize(
    "transport",
    [None, _DerivedTransport(lambda request: pytest.fail("no request expected"))],
    ids=["no transport", "derived from the mock"],
)
def test_without_a_mock_transport_the_probe_refuses_to_run_under_pytest(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], transport: httpx.BaseTransport | None
) -> None:
    status = pn.main(
        ["--env-file", str(_env_file(tmp_path)), "sp3"],
        token_provider=lambda config: pytest.fail("no token expected"),
        transport=transport,
    )

    assert status == 1
    assert "refusing to reach Microsoft Graph under pytest or CI" in capsys.readouterr().err


def test_the_probe_refuses_to_run_in_ci(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(sys.modules, "pytest")
    monkeypatch.delenv("PYTEST_VERSION", raising=False)
    monkeypatch.delenv("CI", raising=False)
    pn._refuse_under_test_or_ci()  # the maintainer's machine

    monkeypatch.setenv("CI", "true")
    with pytest.raises(pn.ProbeError, match="under pytest or CI"):
        pn._refuse_under_test_or_ci()


def test_an_unexpected_error_prints_only_its_type(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    status, _ = _run(tmp_path, _raising(lambda request: RuntimeError(f"cannot read {MAILBOX}")), "sp3")

    captured = capsys.readouterr()
    assert status == 1
    assert captured.err.strip() == "error: unexpected RuntimeError; its message is withheld"
    assert MAILBOX not in captured.out + captured.err


def test_a_failing_token_provider_does_not_echo_its_message(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    def token_provider(config: Any) -> str:
        raise OSError(f"cannot reach the authority of {config.tenant_id}")

    status = pn.main(
        ["--env-file", str(_env_file(tmp_path)), "sp3"],
        token_provider=token_provider,
        transport=httpx.MockTransport(lambda request: pytest.fail("no request expected")),
    )

    assert status == 1
    assert TENANT_ID not in capsys.readouterr().err


def test_arguments_that_do_not_parse_are_not_echoed(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as raised:
        pn.main(["--env-file", "x", "sp1", "--outsid", OUTSIDE])

    captured = capsys.readouterr()
    assert raised.value.code == 2
    assert OUTSIDE not in captured.out + captured.err


# endregion
