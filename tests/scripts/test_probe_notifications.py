"""The notification probes (``scripts/graph/probe_notifications.py``) with synthetic data and mocked HTTP only.

No test reaches the network: every Graph request goes to an ``httpx.MockTransport`` and the token comes from a
stub, so ``msal`` is never imported.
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

from app.integrations.graph import client as graph_client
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
OTHER_MASTER_ID = "AAMkSyntheticOtherMaster=="
OCCURRENCE_IDS = ["AAMkSyntheticOcc1==", "AAMkSyntheticOcc2==", "AAMkSyntheticOcc3=="]
ODD_ID = "AAMkSynthetic.Odd%2F=="  # outside the assumed alphabet: '.' and '%'
STALE_ETAG = 'W/"synthetic-etag-1"'
CURRENT_ETAG = 'W/"synthetic-etag-2"'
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
    leaks = [*secrets, *client_states, *transactions, *ids, STALE_ETAG, CURRENT_ETAG, "Erika", "Privat"]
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

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "POST" and path == SUBSCRIPTIONS:
            body = json.loads(request.content)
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
                "clientState": None,
                "notificationUrl": NOTIFICATION_URL,
            }
            other = listed | {"id": "99999999-9999-9999-9999-999999999999"}
            return httpx.Response(200, json={"value": [listed, other]})
        if request.method == "DELETE" and path.startswith(f"{SUBSCRIPTIONS}/"):
            return httpx.Response(204)
        raise AssertionError(f"unexpected {request.method} {path}")

    return handler


SP1_ARGS = ("sp1", "--notification-url", NOTIFICATION_URL, "--lifecycle-url", LIFECYCLE_URL)


def test_sp1_creates_twice_lists_and_deletes_what_it_created(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    status, recorded = _run(tmp_path, _sp1_handler(), *SP1_ARGS, "--outside", OUTSIDE)

    output = capsys.readouterr().out
    assert status == 0
    assert recorded.calls() == [
        ("POST", SUBSCRIPTIONS),
        ("POST", SUBSCRIPTIONS),
        ("GET", SUBSCRIPTIONS),
        ("POST", SUBSCRIPTIONS),
        ("DELETE", f"{SUBSCRIPTIONS}/{SUBSCRIPTION_ID}"),
    ]
    first, second, outside = recorded.bodies("POST")
    assert first["resource"] == second["resource"] == f"users/{MAILBOX}/events"
    assert outside["resource"] == f"users/{OUTSIDE}/events"
    assert {body["changeType"] for body in (first, second, outside)} == {"created,updated"}
    assert first["notificationUrl"] == NOTIFICATION_URL
    assert second["notificationUrl"] == f"{NOTIFICATION_URL}?probe=second"
    assert {body["lifecycleNotificationUrl"] for body in (first, second, outside)} == {LIFECYCLE_URL}
    assert len({body["clientState"] for body in (first, second, outside)}) == 3
    assert all(len(body["clientState"]) <= 128 for body in (first, second, outside))

    assert "create on users/{mailbox}/events: created (HTTP 201)" in output
    assert "another notificationUrl: refused as a duplicate (HTTP 409 (Conflict))" in output
    assert "resource spelled 'Users/{mailbox}/Events', changeType 'created,updated', clientState absent" in output
    assert "other subscriptions on the same resource: 1" in output
    assert "users/{outside}/events: refused by authorisation (HTTP 403 (ExtensionError)) - as expected" in output
    assert "cleanup: subscription 1 [" in output
    _assert_safe(output, recorded)


def test_sp1_deletes_a_subscription_outside_the_scope_that_was_not_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    outside = httpx.Response(201, json={"id": SECOND_SUBSCRIPTION_ID})

    status, recorded = _run(tmp_path, _sp1_handler(outside=outside), *SP1_ARGS, "--outside", OUTSIDE)

    output = capsys.readouterr().out
    assert status == 0
    assert "create on users/{outside}/events: created (HTTP 201) - NOT refused" in output
    assert recorded.deletes() == [f"{SUBSCRIPTIONS}/{SECOND_SUBSCRIPTION_ID}", f"{SUBSCRIPTIONS}/{SUBSCRIPTION_ID}"]
    _assert_safe(output, recorded)


def test_sp1_does_not_call_a_400_outside_the_scope_a_refusal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    outside = _graph_error(400, "InvalidRequest")

    status, _ = _run(tmp_path, _sp1_handler(outside=outside), *SP1_ARGS, "--outside", OUTSIDE)

    output = capsys.readouterr().out
    assert status == 0
    assert "users/{outside}/events: endpoint validation failed or bad request - inconclusive" in output
    assert "- not a refusal by RBAC" in output


def test_sp1_reports_a_second_create_that_returned_the_same_subscription(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = _sp1_handler(second=httpx.Response(201, json={"id": SUBSCRIPTION_ID}))
    deletes = iter([httpx.Response(204), _graph_error(404, "ResourceNotFound")])

    def handler(request: httpx.Request) -> httpx.Response:
        return next(deletes) if request.method == "DELETE" else base(request)

    status, recorded = _run(tmp_path, handler, *SP1_ARGS)

    output = capsys.readouterr().out
    assert status == 0
    assert "  the same id as subscription 1: yes" in output
    # The second DELETE meets the subscription already gone: a 404 counts as deleted.
    assert recorded.deletes() == [f"{SUBSCRIPTIONS}/{SUBSCRIPTION_ID}"] * 2
    assert "already gone (HTTP 404 (ResourceNotFound))" in output


def test_sp1_stops_after_a_first_create_that_failed_validation(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    first = _graph_error(400, "ValidationError")

    status, recorded = _run(tmp_path, _sp1_handler(first=first), *SP1_ARGS, "--outside", OUTSIDE)

    output = capsys.readouterr().out
    assert status == 0
    assert recorded.calls() == [("POST", SUBSCRIPTIONS)]
    assert "users/{mailbox}/events: endpoint validation failed or bad request - inconclusive (HTTP 400" in output
    assert "second create: not run" in output
    assert "outside the scope: not run - it proves nothing without subscription 1" in output
    _assert_safe(output, recorded)


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (403, "refused by authorisation (HTTP 403"),
        (409, "refused as a duplicate (HTTP 409"),
        (400, "endpoint validation failed or bad request - inconclusive (HTTP 400"),
        (404, "inconclusive (HTTP 404"),
    ],
)
def test_a_subscription_outcome_names_only_a_403_a_refusal_by_authorisation(answer: int, expected: str) -> None:
    assert pn.subscription_outcome(_graph_error(answer, "Code")).startswith(expected)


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


def test_sp1_names_what_its_cleanup_left_behind(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    base = _sp1_handler()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "DELETE":
            return _graph_error(500, "InternalServerError")
        return base(request)

    status, recorded = _run(tmp_path, handler, *SP1_ARGS)

    captured = capsys.readouterr()
    assert status == 1
    assert "cleanup: FAILED to delete subscription 1 [" in captured.out
    assert "(HTTP 500 (InternalServerError)); it expires by itself within 60 minutes" in captured.out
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


def test_a_cleanup_delete_answered_404_counts_as_gone(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    base = _sp1_handler()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "DELETE":
            return _graph_error(404, "ResourceNotFound")
        return base(request)

    status, _ = _run(tmp_path, handler, *SP1_ARGS)

    output = capsys.readouterr().out
    assert status == 0
    assert "] already gone (HTTP 404 (ResourceNotFound))" in output


def test_a_cleanup_delete_answered_429_is_sent_once_more(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    base = _sp1_handler()
    answers = iter([httpx.Response(429, headers={"Retry-After": "3"}), httpx.Response(429), httpx.Response(204)])

    def handler(request: httpx.Request) -> httpx.Response:
        return next(answers) if request.method == "DELETE" else base(request)

    status, recorded = _run(tmp_path, handler, *SP1_ARGS)

    output = capsys.readouterr().out
    assert status == 1  # one retry only: the second 429 stays a failure
    assert recorded.deletes() == [f"{SUBSCRIPTIONS}/{SUBSCRIPTION_ID}"] * 2
    assert recorded.sleeps == [3.0]
    assert "FAILED to delete subscription 1 [" in output


def test_a_write_is_sent_once_even_when_throttled(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        return httpx.Response(429, headers={"Retry-After": "0"})

    status, recorded = _run(tmp_path, handler, *SP1_ARGS)

    assert status == 0
    assert recorded.calls() == [("POST", SUBSCRIPTIONS)]
    assert recorded.sleeps == []
    assert "inconclusive (HTTP 429)" in capsys.readouterr().out


def test_a_read_answered_429_is_repeated(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    base = _sp1_handler()
    throttled = iter([True])

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and next(throttled, False):
            return httpx.Response(429, headers={"Retry-After": "2"})
        return base(request)

    status, recorded = _run(tmp_path, handler, *SP1_ARGS)

    assert status == 0
    assert [call for call in recorded.calls() if call[0] == "GET"] == [("GET", SUBSCRIPTIONS)] * 2
    assert recorded.sleeps == [2.0]
    assert "GET /subscriptions: 2 subscription(s)" in capsys.readouterr().out


def test_sp1_names_a_create_with_an_unknown_outcome(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout(f"no answer for {MAILBOX}", request=request)

    status, recorded = _run(tmp_path, handler, *SP1_ARGS)

    captured = capsys.readouterr()
    assert status == 1
    assert recorded.calls() == [("POST", SUBSCRIPTIONS)]
    assert "subscription 1: outcome unknown - a subscription may exist; it expires by itself within 60" in captured.out
    assert captured.err.strip() == "error: request to Microsoft Graph failed: ReadTimeout"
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


def test_sp1_names_a_server_error_on_create_as_unknown(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    status, _ = _run(tmp_path, _sp1_handler(first=_graph_error(503, "ServiceUnavailable")), *SP1_ARGS)

    output = capsys.readouterr().out
    assert status == 0
    assert "subscription 1: a server error leaves the outcome unknown - a subscription may exist" in output
    assert "inconclusive (HTTP 503 (ServiceUnavailable))" in output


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


def test_the_second_url_keeps_an_existing_query() -> None:
    assert pn.second_url("https://forge.example.org/graph/notifications?a=1") == (
        "https://forge.example.org/graph/notifications?a=1&probe=second"
    )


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

# The calendar client's read, spelled out: the constant must not drift from it.
NESTED_QUERY = {
    "$select": "id,type,subject,categories,isOnlineMeeting,onlineMeetingProvider,location,seriesMasterId",
    "$expand": "exceptionOccurrences($select=id,categories)",
}


def _nested_master(*exceptions: dict[str, Any], **extra: Any) -> dict[str, Any]:
    """The master as Graph would answer the nested read; the subject and location must never reach the output."""
    exceptions = exceptions or (
        {"@odata.etag": CURRENT_ETAG, "id": OCCURRENCE_IDS[1], "categories": ["Abgesagt", "Privat Erika"]},
        {"id": OCCURRENCE_IDS[2], "categories": []},
    )
    master = {
        "@odata.etag": CURRENT_ETAG,
        "id": MASTER_ID,
        "type": "seriesMaster",
        "subject": "Privat Erika",
        "categories": ["Discord"],
        "isOnlineMeeting": False,
        "onlineMeetingProvider": "unknown",
        "location": {"displayName": "Privat Erika"},
        "seriesMasterId": None,
    }
    return master | {"exceptionOccurrences": list(exceptions)} | extra


class Series:
    """A synthetic series in a mocked mailbox: what the probe changes, Graph's answers can be set per case."""

    def __init__(
        self,
        *,
        create: Callable[[httpx.Request], httpx.Response] | None = None,
        after_master: tuple[list[str], list[str]] = (["Abgesagt"], []),
        later: tuple[list[str], list[str]] | None = None,
        stale_patch: httpx.Response | None = None,
        current_patch: httpx.Response | None = None,
        fail: tuple[str, str] | None = None,
        listed: bool = True,
        nested: httpx.Response | None = None,
    ) -> None:
        self.create = create
        self.nested = nested
        self.after_master = after_master
        self.later = later or after_master
        self.stale_patch = stale_patch or _graph_error(412, "ErrorIrresolvableConflict")
        self.current_patch = current_patch or httpx.Response(200, json={"id": MASTER_ID})
        self.fail = fail
        self.listed = listed
        self.marked = self.moved = self.master_changed = False
        self.readings_after = 0
        self.transaction_id: str | None = None

    def _occurrences(self) -> list[dict[str, Any]]:
        categories: tuple[list[str], list[str]] = (["Abgesagt"], [])
        if self.master_changed:
            self.readings_after += 1
            categories = self.after_master if self.readings_after == 1 else self.later
        items: list[dict[str, Any]] = [
            {"id": OCCURRENCE_IDS[0], "type": "occurrence", "categories": ["Discord"] if self.master_changed else []},
            {"id": OCCURRENCE_IDS[1], "type": "exception" if self.marked else "occurrence"},
            {"id": OCCURRENCE_IDS[2], "type": "exception" if self.moved else "occurrence"},
        ]
        items[1]["categories"] = categories[0] if self.marked else []
        items[2]["categories"] = categories[1]
        for week, item in enumerate(items):
            item["start"] = {"dateTime": f"2031-12-{1 + 7 * week:02d}T10:00:00.0000000", "timeZone": "UTC"}
        return list(reversed(items))  # Graph promises no order: the probe sorts by start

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
            return httpx.Response(200, json={"value": self._occurrences()})
        if method == "PATCH" and path == f"{EVENTS}/{OCCURRENCE_IDS[1]}":
            self.marked = True
            return httpx.Response(200, json={"id": OCCURRENCE_IDS[1]})
        if method == "PATCH" and path == f"{EVENTS}/{OCCURRENCE_IDS[2]}":
            self.moved = True
            return httpx.Response(200, json={"id": OCCURRENCE_IDS[2]})
        if method == "GET" and path == MASTER and params.get("$expand") == NESTED_QUERY["$expand"]:
            return self.nested or httpx.Response(200, json=_nested_master())
        if method == "GET" and path == MASTER and "$expand" in params:
            exception = {"id": OCCURRENCE_IDS[1], "type": "exception", "categories": ["Abgesagt", "Privat Erika"]}
            master_body = {"@odata.etag": CURRENT_ETAG, "id": MASTER_ID, "type": "seriesMaster"}
            return httpx.Response(200, json=master_body | {"exceptionOccurrences": [exception]})
        if method == "GET" and path == MASTER:
            etag = CURRENT_ETAG if self.master_changed else STALE_ETAG
            categories = ["Discord"] if self.master_changed else []
            body = {"@odata.etag": etag, "id": MASTER_ID, "categories": categories}
            return httpx.Response(200, json=body | {"transactionId": self.transaction_id})
        if method == "GET" and path.startswith(f"{EVENTS}/") and params.get("$select") == "id,transactionId":
            return httpx.Response(200, json={"id": OTHER_MASTER_ID, "transactionId": "someone else's"})
        if method == "PATCH" and path == MASTER:
            if_match = request.headers.get("If-Match")
            if if_match is None:
                self.master_changed = True
                return httpx.Response(200, json={"id": MASTER_ID})
            return self.stale_patch if if_match == STALE_ETAG else self.current_patch
        if method == "GET" and path == f"/v1.0/users/{MAILBOX}/calendar/calendarView":
            view = [{"id": "AAMkSyntheticView==", "type": "occurrence", "seriesMasterId": OTHER_MASTER_ID}]
            if self.listed:
                view.append({"id": OCCURRENCE_IDS[0], "type": "occurrence", "seriesMasterId": MASTER_ID})
            return httpx.Response(200, json={"value": view})
        if method == "DELETE" and path == MASTER:
            return httpx.Response(204)
        raise AssertionError(f"unexpected {method} {path}")


def test_sp2_marks_two_exceptions_changes_the_master_reads_twice_and_deletes_the_series(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    status, recorded = _run(tmp_path, Series(), "sp2")

    output = capsys.readouterr().out
    assert status == 0
    assert recorded.calls() == [
        ("POST", EVENTS),
        ("GET", f"{MASTER}/instances"),
        ("PATCH", f"{EVENTS}/{OCCURRENCE_IDS[1]}"),
        ("PATCH", f"{EVENTS}/{OCCURRENCE_IDS[2]}"),
        ("GET", f"{MASTER}/instances"),
        ("GET", MASTER),
        ("PATCH", MASTER),
        ("GET", MASTER),
        ("GET", f"{MASTER}/instances"),
        ("GET", f"{MASTER}/instances"),
        ("GET", MASTER),
        ("GET", MASTER),
        ("PATCH", MASTER),
        ("GET", MASTER),
        ("PATCH", MASTER),
        ("DELETE", MASTER),
    ]
    assert recorded.sleeps == [30.0]
    created = recorded.bodies("POST")[0]
    assert created["subject"].startswith("knotum API probe SP-2")
    assert " mit " not in created["subject"]  # no rule of the spec may ever match the probe's series
    assert created["isReminderOn"] is False
    assert created["isOnlineMeeting"] is False
    assert created["showAs"] == "free"
    assert created["attendees"] == [] and created["categories"] == []
    assert len(created["transactionId"]) >= 32
    assert created["recurrence"]["pattern"] == {"type": "weekly", "interval": 1, "daysOfWeek": ["monday"]}
    first_day = date.fromisoformat(created["recurrence"]["range"]["startDate"])
    assert first_day.weekday() == 0 and first_day.year >= TODAY.year + 5
    assert created["recurrence"]["range"]["numberOfOccurrences"] == 3
    assert recorded.bodies("PATCH") == [
        {"categories": ["Abgesagt"]},
        {"location": {"displayName": pn.PROBE_LOCATION}},
        {"categories": ["Discord"]},
        {"categories": ["Discord"]},
        {"categories": ["Discord"]},
    ]
    patches = [request for request in recorded.requests if request.method == "PATCH"]
    assert [request.headers.get("If-Match") for request in patches] == [None, None, None, STALE_ETAG, CURRENT_ETAG]
    expand = recorded.requests[10].url.params
    assert expand["$expand"] == "exceptionOccurrences"
    assert "exceptionOccurrences" in expand["$select"].split(",")

    assert "occurrences: 3 (occurrence, occurrence, occurrence)" in output
    assert "reading 0: occurrence 2 (Abgesagt): type exception, categories [Abgesagt] - kept its own" in output
    assert "reading 0: occurrence 3 (moved, no category): type exception, categories [] - kept its own" in output
    assert output.count("  master categories: []") == 1 and output.count("  master categories: [Discord]") == 1
    for reading in ("reading 1, at once", "reading 2, 30 s later"):
        assert f"{reading}: occurrence 2 (Abgesagt): type exception, categories [Abgesagt] - kept its own;" in output
        assert f"{reading}: occurrence 3 (moved, no category): type exception, categories [] - kept its own" in output
    assert "same id as before no" not in output
    assert "GET of the master with $expand=exceptionOccurrences: answered (HTTP 200)" in output
    assert "master keys: @odata.etag, exceptionOccurrences, id, type" in output
    assert "exceptionOccurrences: 1 item(s); keys: categories, id, type" in output
    assert "their categories: [Abgesagt, 1 other]" in output
    assert "etag from before the change (If-Match): HTTP 412 (ErrorIrresolvableConflict)" in output
    assert "its current etag (If-Match): HTTP 200" in output
    assert "If-Match honoured: yes" in output
    _assert_safe(output, recorded)


def _sp2_read(recorded: Recorded, expand: str) -> int:
    """The position of the master read with this ``$expand``."""
    matches = [
        index
        for index, request in enumerate(recorded.requests)
        if (request.method, request.url.path) == ("GET", MASTER) and request.url.params.get("$expand") == expand
    ]
    assert len(matches) == 1
    return matches[0]


def test_sp2_reads_the_master_with_a_nested_select_between_the_expand_and_if_match(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    status, recorded = _run(tmp_path, Series(), "sp2")

    output = capsys.readouterr().out
    assert status == 0
    assert pn.MASTER_WITH_EXCEPTIONS_QUERY == NESTED_QUERY
    nested = _sp2_read(recorded, NESTED_QUERY["$expand"])
    assert dict(recorded.requests[nested].url.params) == NESTED_QUERY
    assert nested == _sp2_read(recorded, "exceptionOccurrences") + 1
    assert recorded.requests[nested + 1].headers.get("If-Match") == STALE_ETAG  # probe_if_match comes next
    assert [method for method, _ in recorded.calls()].count("PATCH") == 5  # no new write

    lines = output.splitlines()
    start = lines.index(
        "GET of the master with $expand=exceptionOccurrences($select=id,categories): answered (HTTP 200)"
    )
    assert lines[start + 1 : start + 5] == [
        "  master keys: @odata.etag, categories, exceptionOccurrences, id, isOnlineMeeting, location,"
        " onlineMeetingProvider, seriesMasterId, subject, type",
        "  exceptionOccurrences: 2 item(s); keys: @odata.etag, categories, id",
        "  exceptionOccurrences@odata.nextLink: false",
        "event ids fit [A-Za-z0-9+/=_-]{1,512}: true (4 checked)",
    ]
    assert lines[start + 5].startswith("PATCH of the master with its etag from before the change (If-Match)")
    _assert_safe(output, recorded)


def test_sp2_shows_exceptions_that_ignored_the_nested_select_and_a_next_link(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    exception = {
        "id": OCCURRENCE_IDS[1],
        "type": "exception",
        "subject": "Privat Erika",
        "categories": ["Abgesagt"],
        "start": {"dateTime": "2031-12-08T10:00:00.0000000", "timeZone": "UTC"},
    }
    next_link = f"https://graph.microsoft.com/v1.0/users/{MAILBOX}/events/{MASTER_ID}/exceptionOccurrences?$skip=1"
    answer = _nested_master(exception, **{"exceptionOccurrences@odata.nextLink": next_link})

    status, recorded = _run(tmp_path, Series(nested=httpx.Response(200, json=answer)), "sp2")

    output = capsys.readouterr().out
    assert status == 0
    assert "  exceptionOccurrences: 1 item(s); keys: categories, id, start, subject, type" in output
    assert "  exceptionOccurrences@odata.nextLink: true" in output
    assert "exceptionOccurrences@odata.nextLink, id, isOnlineMeeting" in output  # among the master's keys
    _assert_safe(output, recorded)


def test_sp2_takes_a_refused_nested_select_as_a_result_and_goes_on(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    status, recorded = _run(tmp_path, Series(nested=_graph_error(400, "BadRequest")), "sp2")

    output = capsys.readouterr().out
    assert status == 0
    assert "$expand=exceptionOccurrences($select=id,categories): failed: HTTP 400 (BadRequest)" in output
    assert "exceptionOccurrences@odata.nextLink" not in output
    assert "event ids fit [A-Za-z0-9+/=_-]{1,512}: true (4 checked)" in output
    assert "If-Match honoured: yes" in output
    assert recorded.calls()[-1] == ("DELETE", MASTER)
    assert "cleanup: the test series [" in output
    _assert_safe(output, recorded)


def test_sp2_names_the_characters_of_an_id_outside_the_alphabet_but_never_the_id(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    answer = _nested_master({"id": ODD_ID, "categories": ["Abgesagt"]})

    status, recorded = _run(tmp_path, Series(nested=httpx.Response(200, json=answer)), "sp2")

    output = capsys.readouterr().out
    assert status == 0
    assert "event ids fit [A-Za-z0-9+/=_-]{1,512}: false (5 checked); offending characters: '%', '.'" in output
    assert "Odd" not in output
    _assert_safe(output, recorded)


@pytest.mark.parametrize(
    ("ids", "expected"),
    [
        ([MASTER_ID, "AAMk-_+/9=", None, 7], "true (2 checked)"),
        ([MASTER_ID, MASTER_ID], "true (1 checked)"),
        (["AAMk Odd\n"], "false (1 checked); offending characters: '\\n', ' '"),
        (["AAMkü"], "false (1 checked); offending characters: 'ü'"),
        (["A" * 513], "false (1 checked); offending characters: none (a length outside 1 to 512)"),
        ([""], "false (1 checked); offending characters: none (a length outside 1 to 512)"),
    ],
    ids=["fits", "counted once", "space and newline", "not ascii", "too long", "empty"],
)
def test_the_id_alphabet_check_names_characters_only(ids: list[object], expected: str) -> None:
    assert pn.id_alphabet(ids) == expected


def test_sp2_reports_exceptions_that_took_the_masters_category_late_and_an_ignored_if_match(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    series = Series(later=(["Discord"], ["Discord"]), stale_patch=httpx.Response(200, json={"id": MASTER_ID}))

    status, _ = _run(tmp_path, series, "sp2")

    output = capsys.readouterr().out
    assert status == 0
    assert "reading 1, at once: occurrence 2 (Abgesagt): type exception, categories [Abgesagt] - kept its own" in output
    assert "reading 2, 30 s later: occurrence 2 (Abgesagt): type exception, categories [Discord] - took" in output
    assert "reading 2, 30 s later: occurrence 3 (moved, no category): type exception, categories [Discord]" in output
    assert "etag from before the change (If-Match): HTTP 200" in output
    assert "If-Match honoured: no" in output


def test_sp2_shows_a_conflict_on_the_current_etag_as_inconclusive(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    series = Series(current_patch=_graph_error(409, "ErrorIrresolvableConflict"))

    status, _ = _run(tmp_path, series, "sp2")

    output = capsys.readouterr().out
    assert status == 0
    assert "its current etag (If-Match): HTTP 409 (ErrorIrresolvableConflict)" in output
    assert "If-Match honoured: inconclusive" in output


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


def test_sp2_deletes_nothing_when_the_create_was_refused(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    series = Series(create=lambda request: _graph_error(403, "ErrorAccessDenied"))

    status, recorded = _run(tmp_path, series, "sp2")

    captured = capsys.readouterr()
    assert status == 1
    assert recorded.calls() == [("POST", EVENTS)]
    assert "create the test series in the default calendar: failed: HTTP 403 (ErrorAccessDenied)" in captured.out


def _raising(make: Callable[[httpx.Request], BaseException]) -> Callable[[httpx.Request], httpx.Response]:
    def create(request: httpx.Request) -> httpx.Response:
        raise make(request)

    return create


@pytest.mark.parametrize(
    "create",
    [
        _raising(lambda request: httpx.ReadTimeout("timed out", request=request)),
        lambda request: httpx.Response(201, text="not json"),
        lambda request: _graph_error(504, "GatewayTimeout"),
        _raising(lambda request: KeyboardInterrupt()),
    ],
    ids=["timeout", "no json", "server error", "interrupt"],
)
def test_sp2_finds_a_series_with_an_unknown_outcome_by_its_transaction_id(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], create: Callable[[httpx.Request], httpx.Response]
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


def test_sp2_names_a_series_with_an_unknown_outcome_it_could_not_find(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def create(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    status, recorded = _run(tmp_path, Series(create=create, listed=False), "sp2")

    output = capsys.readouterr().out
    assert status == 1
    assert recorded.deletes() == []
    assert "cleanup: FAILED to delete the test series (not found by its transactionId); delete it by hand" in output
    assert "its title starts with 'knotum API probe SP-2', its first occurrence is on 2031-" in output


def test_sp2_names_the_series_it_could_not_delete(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    status, recorded = _run(tmp_path, Series(fail=("DELETE", MASTER)), "sp2")

    captured = capsys.readouterr()
    assert status == 1
    assert "cleanup: FAILED to delete the test series [" in captured.out
    assert "its title starts with 'knotum API probe SP-2', its first occurrence is on 20" in captured.out
    _assert_safe(captured.out + captured.err, recorded)


# endregion


# region SP-3


def _sp3_handler(*calendars: dict[str, Any], paged: bool = True) -> Handler:
    categories = [
        {"displayName": "Discord", "color": "preset4"},
        {"displayName": "teams", "color": "preset8"},
        {"displayName": "Telefon", "color": "Erika Mustermann"},
        {"displayName": "Erika Mustermann", "color": "preset1"},
    ]
    next_link = f"https://graph.microsoft.com/v1.0/users/{MAILBOX}/outlook/masterCategories?$skiptoken=2"

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        path = request.url.path
        if path == f"/v1.0/users/{MAILBOX}/outlook/masterCategories":
            if not paged:
                return httpx.Response(200, json={"value": categories})
            if "$skiptoken" in request.url.params:
                return httpx.Response(200, json={"value": categories[2:]})
            return httpx.Response(200, json={"value": categories[:2], "@odata.nextLink": next_link})
        if path == f"/v1.0/users/{MAILBOX}/calendars":
            assert request.url.params["$select"] == "name,isDefaultCalendar,owner"
            return httpx.Response(200, json={"value": list(calendars)})
        raise AssertionError(f"unexpected {path}")

    return handler


def test_sp3_reads_the_categories_and_the_calendar_without_naming_anything_else(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    calendars = (
        {"name": CALENDAR_NAME, "isDefaultCalendar": True, "owner": {"address": MAILBOX.upper()}},
        {"name": "Privat Erika", "isDefaultCalendar": False, "owner": {"address": OUTSIDE}},
    )

    status, recorded = _run(tmp_path, _sp3_handler(*calendars), "sp3")

    output = capsys.readouterr().out
    assert status == 0
    assert {method for method, _ in recorded.calls()} == {"GET"}
    assert len(recorded.requests) == 3  # two pages of categories, one of calendars
    assert "master categories: 4" in output
    assert "  Discord: present, preset4" in output
    assert "  Teams: present, preset8 (spelled in another case)" in output
    assert "  Telefon: present, (unknown colour value)" in output
    assert "  Abgesagt: missing" in output
    assert "  other categories: 1 (names withheld)" in output
    assert "GRAPH__CALENDAR_NAME: isDefaultCalendar true, owner equals the mailbox true" in output
    assert "the default calendar: owner equals the mailbox true" in output
    _assert_safe(output, recorded)


def test_sp3_says_when_the_calendar_is_neither_the_default_nor_the_mailboxs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    calendars = (
        {"name": CALENDAR_NAME, "isDefaultCalendar": False, "owner": {"address": OUTSIDE}},
        {"name": "Kalender", "isDefaultCalendar": True, "owner": {"address": OUTSIDE}},
    )

    status, recorded = _run(tmp_path, _sp3_handler(*calendars, paged=False), "sp3")

    output = capsys.readouterr().out
    assert status == 0
    assert "GRAPH__CALENDAR_NAME: isDefaultCalendar false, owner equals the mailbox false" in output
    assert "the default calendar: owner equals the mailbox false" in output
    _assert_safe(output, recorded)


def test_a_next_link_to_another_host_gets_no_token(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        page = {"value": [], "@odata.nextLink": "https://graph.example.org/v1.0/steal"}
        return httpx.Response(200, json=page)

    status, recorded = _run(tmp_path, handler, "sp3")

    captured = capsys.readouterr()
    assert status == 1
    assert len(recorded.requests) == 1
    assert captured.err.strip() == "error: refusing to send the token outside Microsoft Graph"


# endregion


# region Guards


def test_without_a_mock_transport_the_probe_refuses_to_run_under_pytest(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    status = pn.main(
        ["--env-file", str(_env_file(tmp_path)), "sp3"],
        token_provider=lambda config: pytest.fail("no token expected"),
    )

    assert status == 1
    assert "refusing to reach Microsoft Graph under pytest or CI" in capsys.readouterr().err


def test_a_transport_that_only_derives_from_the_mock_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    class Derived(httpx.MockTransport):
        pass

    status = pn.main(
        ["--env-file", str(_env_file(tmp_path)), "sp3"],
        token_provider=lambda config: pytest.fail("no token expected"),
        transport=Derived(lambda request: pytest.fail("no request expected")),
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
    def handler(request: httpx.Request) -> httpx.Response:
        raise RuntimeError(f"cannot read {MAILBOX}")

    status, _ = _run(tmp_path, handler, "sp3")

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


def test_sp2_asks_what_the_calendar_client_asks() -> None:
    """A probe run confirms the client's master read and its id alphabet only while both spell them alike."""
    assert pn.MASTER_WITH_EXCEPTIONS_QUERY == {
        "$select": ",".join(graph_client.TAGGING_FIELDS),
        "$expand": f"{graph_client.EXCEPTION_OCCURRENCES}($select={','.join(graph_client.EXCEPTION_FIELDS)})",
    }
    assert (pn.EVENT_ID_ALPHABET.pattern, pn.EVENT_ID_ALPHABET.flags) == (
        graph_client.GRAPH_ID.pattern,
        graph_client.GRAPH_ID.flags,
    )
