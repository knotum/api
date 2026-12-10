"""The refusals and safety defaults of the calendar spike recorder (``scripts/graph/record_calendar.py``).

Synthetic data and mocked HTTP only: every Graph request goes to an ``httpx.MockTransport`` and the token comes from
a stub, so ``msal`` is never imported. How faithfully the recorder reads Graph and how true to life its fixture is
are the maintainer's to check by hand; these tests guard the pseudonymisation, the output guards and what it never
echoes (DP-3, DP-4, DP-6 in ``docs/testing.md``).
"""

from __future__ import annotations

import base64
import json
import re
import stat
import sys
import types
import unicodedata
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from scripts.graph import record_calendar as rc

SALT = bytes(range(32))
MAILBOX = "calendar@example.org"
OTHER_MAILBOX = "someone-else@example.org"
TENANT_ID = "00000000-0000-0000-0000-00000000aaaa"
CLIENT_ID = "00000000-0000-0000-0000-00000000bbbb"
CALENDAR_NAME = "Unterricht"
CALENDAR_ID = "synthetic-calendar-id"

SYNTHETIC_NAMES = ["Erika Mustermann", "Max Mustermann", "Anna-Lena Beispiel", "Jörg Testmann", "Erika Musterman"]
NAME_TOKENS = {token.casefold() for name in SYNTHETIC_NAMES for token in re.findall(r"[^\W_]+", name)}

Handler = Callable[[httpx.Request], httpx.Response]


def _name_tokens(text: str) -> set[str]:
    """The synthetic input's name tokens found in ``text``."""
    return NAME_TOKENS & {token.casefold() for token in re.findall(r"[^\W_]+", text)}


def _event(event_id: str, subject: str, start: str, end: str, **fields: Any) -> dict[str, Any]:
    return {
        "@odata.etag": 'W/"synthetic"',
        "id": event_id,
        "iCalUId": f"ical-{event_id}",
        "seriesMasterId": None,
        "type": "singleInstance",
        "subject": subject,
        "start": {"dateTime": f"{start}.0000000", "timeZone": "UTC"},
        "end": {"dateTime": f"{end}.0000000", "timeZone": "UTC"},
        "isAllDay": False,
        "isCancelled": False,
        "isOnlineMeeting": False,
        "onlineMeetingProvider": "unknown",
        "location": {"displayName": "", "locationType": "default"},
        "categories": [],
        "showAs": "busy",
        "lastModifiedDateTime": "2026-03-01T09:30:00.1234567Z",
    } | fields


def _graph_error(status: int, code: str) -> httpx.Response:
    return httpx.Response(status, json={"error": {"code": code, "message": f"Access to {MAILBOX} denied"}})


def _client(handler: Handler) -> rc.GraphClient:
    return rc.GraphClient("synthetic-token", transport=httpx.MockTransport(handler), sleep=lambda _: None)


# region Pseudonymization


def test_name_pseudonyms_are_keyed_by_the_salt() -> None:
    pseudonym = rc.Pseudonymizer(SALT).pseudo_name("Anna-Lena Beispiel")

    assert pseudonym == rc.Pseudonymizer(SALT).pseudo_name("Anna-Lena Beispiel")
    assert rc.Pseudonymizer(bytes(32)).pseudo_name("Anna-Lena Beispiel") != pseudonym
    assert not _name_tokens(pseudonym)


@pytest.mark.parametrize("name", ["प्रिया शर्मा", "q̈uentin Beispiel"])
def test_marks_that_nfc_cannot_compose_stay_inside_their_word(name: str) -> None:
    """A mark split off its word would survive the replacement: a part of the name in the fixture."""
    pseudonym = rc.Pseudonymizer(SALT).pseudo_name(name)

    assert pseudonym.isascii()
    assert len(pseudonym.split()) == 2


@pytest.mark.parametrize(
    ("subject", "prefix"),
    [
        ("Mathe mit Erika Mustermann", "Mathe"),
        ("Kennenlernen mit Max Mustermann", "Kennenlernen"),
        ("Abgesagt: Physik mit Jörg Testmann", "Abgesagt: Physik"),
        ("Mathe/Physik mit Anna-Lena Beispiel", "Mathe/Physik"),
        ("Klavier mit Erika Mustermann", "[subject]"),
        ("Mathe 10 mit Erika Mustermann", "[subject]"),
        ("Erika mit Max Mustermann", "[subject]"),
        ("Mathe (Physik) mit Erika Mustermann", "[subject]"),
        ("Mathe \N{TELEPHONE RECEIVER} mit Erika Mustermann", "[subject]"),
    ],
)
def test_subject_prefix_survives_only_on_the_allowlist(subject: str, prefix: str) -> None:
    pseudonym = rc.Pseudonymizer(SALT).pseudo_subject(subject)

    assert rc.subject_prefix(pseudonym) == prefix
    assert not _name_tokens(pseudonym)


@pytest.mark.parametrize("subject", ["Zahnarzt", "Termin Erika Mustermann", "", None, "Mathe mit ", "Mathematik"])
def test_titles_without_a_name_become_the_unmatched_placeholder(subject: str | None) -> None:
    assert rc.Pseudonymizer(SALT).pseudo_subject(subject) == "[unmatched]"


@pytest.mark.parametrize(
    ("location", "expected"),
    [
        ({"displayName": "", "locationType": "default"}, "empty"),
        (None, "empty"),
        ({"displayName": "+49 170 0000000"}, "phone"),
        ({"displayName": "0170/000 00 00"}, "phone"),
        ({"displayName": "Microsoft Teams-Besprechung"}, "teams"),
        ({"displayName": "Online", "locationUri": "https://teams.microsoft.com/l/meetup-join/synthetic"}, "teams"),
        ({"displayName": "https://meet.example.org/synthetic"}, "url"),
        ({"displayName": "Musterweg 1, 12345 Musterstadt", "address": {"street": "Musterweg 1"}}, "other"),
        ({"displayName": "Raum 12"}, "other"),
    ],
)
def test_locations_are_replaced_by_a_synthetic_value_of_the_same_class(location: Any, expected: str) -> None:
    event = rc.Pseudonymizer(SALT).event(
        _event("e1", "Mathe mit Max Mustermann", "2026-03-25T15:00:00", "2026-03-25T16:00:00", location=location)
    )

    assert rc.classify_location(location) == expected
    assert event["location"]["displayName"] == rc.SYNTHETIC_LOCATIONS[expected]
    assert rc.classify_location(event["location"]) == expected
    assert set(event["location"]) == {"displayName", "locationType"}


@pytest.mark.parametrize(
    ("location_type", "expected"),
    [("streetAddress", "streetAddress"), ("Erika Mustermann", "default"), (None, "default")],
)
def test_the_location_type_survives_only_from_graphs_enum(location_type: str | None, expected: str) -> None:
    location = {"displayName": "Raum 12", "locationType": location_type}

    event = rc.Pseudonymizer(SALT).event(
        _event("e1", "Mathe mit Max Mustermann", "2026-03-25T15:00:00", "2026-03-25T16:00:00", location=location)
    )

    assert event["location"]["locationType"] == expected


@pytest.mark.parametrize("category", ["Blue category", "Spät abgesagt"])
def test_allowlisted_categories_stay(category: str) -> None:
    assert rc.Pseudonymizer(SALT, extra_categories=["Spät abgesagt"]).pseudo_category(category) == category


@pytest.mark.parametrize("category", ["Familie Mustermann", "Erika M.", unicodedata.normalize("NFD", "Jörg")])
def test_other_categories_are_pseudonymized_like_names(category: str) -> None:
    pseudonymizer = rc.Pseudonymizer(SALT)

    pseudonym = pseudonymizer.pseudo_category(category)

    assert pseudonym == f"[category] {pseudonymizer.pseudo_name(category)}"
    assert not _name_tokens(pseudonym)


@pytest.mark.parametrize(
    ("field", "value", "expected"),
    [
        ("type", "exception", "exception"),
        ("type", "Erika Mustermann", "unknown"),
        ("showAs", "oof", "oof"),
        ("showAs", "Erika", "unknown"),
        ("onlineMeetingProvider", "teamsForBusiness", "teamsForBusiness"),
        ("onlineMeetingProvider", "Erika", "unknown"),
        ("isCancelled", "Erika", None),
        ("isCancelled", True, True),
    ],
)
def test_enum_and_boolean_fields_survive_only_with_graphs_values(field: str, value: Any, expected: Any) -> None:
    event = rc.Pseudonymizer(SALT).event(
        _event("e1", "Mathe mit Max Mustermann", "2026-03-25T15:00:00", "2026-03-25T16:00:00", **{field: value})
    )

    assert event[field] == expected


def test_ids_are_keyed_hashes_that_preserve_equality() -> None:
    pseudonymizer = rc.Pseudonymizer(SALT)
    occurrence = pseudonymizer.event(
        _event("occ-1", "Mathe mit Max Mustermann", "2026-03-25T15:00:00", "2026-03-25T16:00:00", seriesMasterId="m-1")
    )

    assert occurrence["seriesMasterId"] == pseudonymizer.pseudo_id("m-1")
    assert occurrence["id"] == rc.Pseudonymizer(SALT).pseudo_id("occ-1") != pseudonymizer.pseudo_id("occ-2")
    assert occurrence["id"] != "occ-1"
    assert occurrence["iCalUId"] == pseudonymizer.pseudo_id("ical-occ-1")
    assert rc.Pseudonymizer(bytes(32)).pseudo_id("occ-1") != occurrence["id"]


def test_events_keep_only_the_selected_fields() -> None:
    raw = _event("e1", "Mathe mit Max Mustermann", "2026-03-25T15:00:00", "2026-03-25T16:00:00")
    raw |= {"body": {"content": "Max Mustermann"}, "attendees": [{"emailAddress": {"address": MAILBOX}}]}

    event = rc.Pseudonymizer(SALT).event(raw)

    assert list(event) == list(rc.FIXTURE_EVENT_FIELDS)
    assert "Mustermann" not in json.dumps(event)


# endregion


# region Dates


@pytest.mark.parametrize(
    ("start", "all_day"),
    [
        ("2026-03-27T15:00:00", False),  # the Friday before the spring change
        ("2026-10-23T14:00:00", False),  # the Friday before the autumn change
        ("2026-03-29T00:00:00", True),  # an all-day date is a floating midnight, never on the Berlin clock
    ],
    ids=["before spring change", "before autumn change", "all-day"],
)
def test_the_secret_offset_moves_by_whole_weeks_and_keeps_the_local_clock(start: str, all_day: bool) -> None:
    """A shift that lands in the other DST regime an hour off would give the real season, and the date, away."""
    original = datetime.fromisoformat(start)

    for _ in range(40):  # random offsets: about half land in the other DST regime; all 40 missing it is negligible
        shifted = rc.Pseudonymizer(SALT).shift_datetime_tz(
            {"dateTime": f"{start}.0000000", "timeZone": "UTC"}, all_day=all_day
        )
        moved = datetime.fromisoformat(shifted["dateTime"])
        before, after = (
            (original, moved)
            if all_day
            else (moment.replace(tzinfo=UTC).astimezone(rc.LOCAL_TZ) for moment in (original, moved))
        )
        assert (after.weekday(), after.time()) == (before.weekday(), before.time())
        weeks, days = divmod((after.date() - before.date()).days, 7)
        assert days == 0
        assert rc.MIN_OFFSET_WEEKS <= abs(weeks) <= rc.MAX_OFFSET_WEEKS


def test_the_offset_is_drawn_per_recording_not_from_the_salt() -> None:
    offsets = [rc.Pseudonymizer(SALT)._week_offset for _ in range(40)]

    assert all(rc.MIN_OFFSET_WEEKS <= abs(offset) <= rc.MAX_OFFSET_WEEKS for offset in offsets)
    assert len(set(offsets)) > 1  # one salt, several offsets; all 40 equal is practically impossible
    assert {offset > 0 for offset in offsets} == {True, False}


# endregion


# region Microsoft Graph


@pytest.mark.parametrize(
    "next_link",
    [
        "https://example.org/steal",
        "https://graph.microsoft.com.example.org/v1.0/users",
        "https://graph.microsoft.com@example.org/v1.0/users",
        "https://graph.microsoft.com:8443/v1.0/users",
        "http://graph.microsoft.com/v1.0/users",
        "https://graph.microsoft.com/beta/users",
    ],
)
def test_a_next_link_outside_graph_is_refused(next_link: str) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if len(requests) > 1:  # a weakened guard followed the link; end the paging so the test fails, not hangs
            return httpx.Response(200, json={"value": []})
        return httpx.Response(200, json={"value": [], "@odata.nextLink": next_link})

    with _client(handler) as client, pytest.raises(rc.RecorderError, match="outside Microsoft Graph"):
        list(client.iter_values(f"{rc.GRAPH_BASE_URL}/users/{MAILBOX}/calendars"))

    assert len(requests) == 1


@pytest.mark.parametrize(
    ("response", "restricted"),
    [
        (_graph_error(403, "ErrorAccessDenied"), "yes"),
        (_graph_error(400, "ErrorInvalidRequest"), "inconclusive (HTTP 400)"),
        (httpx.Response(200, json={"value": [{"id": "x"}]}), "no"),
    ],
    ids=["403", "400", "200"],
)
def test_only_a_403_reads_as_a_restricted_mailbox(response: httpx.Response, restricted: str) -> None:
    with _client(lambda _: response) as client:
        assert rc.probe_mailbox(client, OTHER_MAILBOX) == restricted


def _unreachable(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError(f"cannot reach {request.url}")


@pytest.mark.parametrize(
    ("handler", "message"),
    [
        (lambda request: _graph_error(403, "ErrorAccessDenied"), "Microsoft Graph answered 403 (ErrorAccessDenied)"),
        (_unreachable, "request to Microsoft Graph failed: ConnectError"),
    ],
    ids=["graph error", "transport error"],
)
def test_graph_and_transport_errors_name_the_code_or_type_but_not_the_message_or_url(
    handler: Handler, message: str
) -> None:
    with _client(handler) as client, pytest.raises(rc.RecorderError) as raised:
        client.get_json(f"{rc.GRAPH_BASE_URL}/users/{MAILBOX}/calendars")

    assert str(raised.value) == message


# endregion


# region Config, salt and output


class _RefusingApp:
    """Stands in for ``msal.ConfidentialClientApplication``: the token is refused, the description names the tenant."""

    def __init__(self, client_id: str, *, authority: str, client_credential: dict[str, str]) -> None:
        pass

    def acquire_token_for_client(self, scopes: list[str]) -> dict[str, Any]:
        description = f"AADSTS700027: synthetic description naming tenant {TENANT_ID}"
        return {"error": "invalid_client", "error_codes": [700027], "error_description": description}


class _UnreachableApp:
    """Stands in for ``msal.ConfidentialClientApplication`` when the authority cannot be reached."""

    def __init__(self, client_id: str, *, authority: str, client_credential: dict[str, str]) -> None:
        raise ConnectionError(f"Max retries exceeded with url: {authority}/v2.0/.well-known/openid-configuration")


def _config(tmp_path: Path) -> rc.GraphConfig:
    body = base64.encodebytes(b"synthetic certificate").decode()
    (tmp_path / "cert.pem").write_text(f"-----BEGIN CERTIFICATE-----\n{body}-----END CERTIFICATE-----\n")
    (tmp_path / "key.pem").write_text("synthetic key")
    return rc.GraphConfig(
        tenant_id=TENANT_ID,
        client_id=CLIENT_ID,
        certificate_path=tmp_path / "cert.pem",
        private_key_path=tmp_path / "key.pem",
        mailbox=MAILBOX,
        calendar_name=CALENDAR_NAME,
    )


@pytest.mark.parametrize(
    ("app", "message"),
    [
        (_RefusingApp, "token request failed: invalid_client 700027; the app registration must list the certificate"),
        (_UnreachableApp, "token request failed: ConnectionError"),
    ],
    ids=["refused", "unreachable"],
)
def test_a_failed_token_request_names_codes_or_type_but_not_the_description(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app: type, message: str
) -> None:
    monkeypatch.setitem(sys.modules, "msal", types.SimpleNamespace(ConfidentialClientApplication=app))

    with pytest.raises(rc.RecorderError) as raised:
        rc.acquire_token(_config(tmp_path))

    assert str(raised.value).startswith(message)
    assert TENANT_ID not in str(raised.value)


def test_a_missing_key_is_named_without_echoing_values(tmp_path: Path) -> None:
    env_file = tmp_path / "graph.env"
    env_file.write_text(f'GRAPH__TENANT_ID="{TENANT_ID}"\nexport GRAPH__MAILBOX={MAILBOX}\n')

    with pytest.raises(rc.RecorderError) as raised:
        rc.load_config(env_file)

    assert "GRAPH__CLIENT_ID" in str(raised.value)
    assert TENANT_ID not in str(raised.value) and MAILBOX not in str(raised.value)


def test_unused_keys_are_counted_not_named(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    env_file = _env_file(tmp_path, extra=["SYNTHETICb64SECRETmaterialAAAA==", "OTHER_SETTING=1"])

    rc.load_config(env_file)

    warning = capsys.readouterr().err
    assert "2 unused key(s)" in warning
    assert "SYNTHETIC" not in warning and "OTHER_SETTING" not in warning


def test_the_salt_is_created_once_with_mode_600(tmp_path: Path) -> None:
    path = tmp_path / "config" / "graph-pseudonym.salt"

    salt = rc.load_or_create_salt(path)

    assert len(salt) == 32
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert rc.load_or_create_salt(path) == salt


@pytest.mark.parametrize("git", ["this repository", "directory", "file"])
def test_out_inside_any_git_work_tree_is_refused(tmp_path: Path, git: str) -> None:
    out = rc.REPO_ROOT / "tests" / "fixtures"
    if git != "this repository":
        repository = tmp_path / "other-checkout"
        repository.mkdir()
        if git == "directory":
            (repository / ".git").mkdir()
        else:
            (repository / ".git").write_text("synthetic pointer\n")  # a linked worktree's .git is a file
        out = repository / "not" / "yet" / "created"

    with pytest.raises(rc.RecorderError, match="git work tree"):
        rc.check_out_dir(out, force=True)


def test_an_existing_fixture_needs_force(tmp_path: Path) -> None:
    (tmp_path / rc.FIXTURE_NAME).write_text("{}")

    with pytest.raises(rc.RecorderError, match="--force"):
        rc.check_out_dir(tmp_path, force=False)
    assert rc.check_out_dir(tmp_path, force=True) == (tmp_path / rc.FIXTURE_NAME).resolve()


def test_a_fixture_symlink_is_refused_even_with_force(tmp_path: Path) -> None:
    target = tmp_path / "elsewhere.json"
    target.write_text("{}")
    out = tmp_path / "out"
    out.mkdir()
    (out / rc.FIXTURE_NAME).symlink_to(target)

    with pytest.raises(rc.RecorderError, match="symbolic link"):
        rc.check_out_dir(out, force=True)
    with pytest.raises(rc.RecorderError, match="symbolic link"):
        rc.write_fixture(out / rc.FIXTURE_NAME, {"value": []})
    assert target.read_text() == "{}"


def test_an_overwritten_fixture_gets_mode_600_whatever_it_had(tmp_path: Path) -> None:
    fixture = tmp_path / rc.FIXTURE_NAME
    fixture.write_text("{}")
    fixture.chmod(0o644)

    rc.write_fixture(fixture, {"value": []})

    assert stat.S_IMODE(fixture.stat().st_mode) == 0o600
    assert json.loads(fixture.read_text()) == {"value": []}
    assert [path.name for path in tmp_path.iterdir()] == [rc.FIXTURE_NAME]


# endregion


# region End to end


RAW_EVENTS = [
    _event(
        "e1",
        "Mathe mit Erika Mustermann",
        "2026-03-24T15:00:00",
        "2026-03-24T16:00:00",
        type="occurrence",
        seriesMasterId="m1",
        lastModifiedDateTime="2026-04-07T18:00:00Z",
    ),
    _event(
        "e2",
        "Mathe mit Erika Mustermann",
        "2026-03-31T14:00:00",
        "2026-03-31T15:00:00",
        type="exception",
        seriesMasterId="m1",
        originalStart="2026-03-31T15:00:00Z",
        lastModifiedDateTime="2026-04-08T09:15:00.1234567Z",
    ),
    _event(
        "e3",
        "Englisch mit Max Mustermann",
        "2026-03-25T16:00:00",
        "2026-03-25T17:30:00",
        categories=["Spät abgesagt", "Familie Mustermann"],
        lastModifiedDateTime="2026-04-06T07:00:00Z",
    ),
    _event(
        "e4",
        "Physik mit Anna-Lena Beispiel",
        "2026-03-26T17:00:00",
        "2026-03-26T17:45:00",
        isOnlineMeeting=True,
        onlineMeetingProvider="teamsForBusiness",
        location={"displayName": "Microsoft Teams-Besprechung", "locationType": "default"},
        categories=["Blue category"],
    ),
    _event(
        "e5",
        "Kennenlernen mit Jörg Testmann",
        "2026-03-27T16:00:00",
        "2026-03-27T16:30:00",
        location={"displayName": "+49 170 0000000", "locationType": "default"},
    ),
    _event("e6", "Mathe mit Erika Musterman", "2026-03-28T09:00:00", "2026-03-28T10:00:00", isCancelled=True),
    _event(
        "e7",
        "Zahnarzt Erika Mustermann",
        "2026-03-30T07:00:00",
        "2026-03-30T08:00:00",
        location={"displayName": "Musterweg 1, 12345 Musterstadt", "locationType": "streetAddress"},
    ),
    _event("e8", "Urlaub", "2026-03-29T00:00:00", "2026-03-30T00:00:00", isAllDay=True, showAs="oof"),
]
# Every real date the input carries; none may survive in the fixture or the summary.
RAW_DATES = {
    value[:10]
    for raw in RAW_EVENTS
    for value in (
        raw["start"]["dateTime"],
        raw["end"]["dateTime"],
        raw.get("originalStart"),
        raw["lastModifiedDateTime"],
    )
    if value
} | {"2026-03-23", "2026-03-31"}


def _env_file(tmp_path: Path, extra: list[str] | None = None, **overrides: str) -> Path:
    for name in ("cert.pem", "key.pem"):
        (tmp_path / name).write_text("synthetic")
    settings = {
        "GRAPH__TENANT_ID": TENANT_ID,
        "GRAPH__CLIENT_ID": CLIENT_ID,
        "GRAPH__CERTIFICATE_PATH": str(tmp_path / "cert.pem"),
        "GRAPH__PRIVATE_KEY_PATH": str(tmp_path / "key.pem"),
        "GRAPH__MAILBOX": MAILBOX,
        "GRAPH__CALENDAR_NAME": CALENDAR_NAME,
    } | overrides
    env_file = tmp_path / "graph.env"
    env_file.write_text("\n".join([*(f"{key}={value}" for key, value in settings.items()), *(extra or [])]))
    for path in (env_file, tmp_path / "key.pem"):
        path.chmod(0o600)
    return env_file


def _salt_file(tmp_path: Path) -> Path:
    salt_file = tmp_path / "salt"
    salt_file.write_text(SALT.hex())
    salt_file.chmod(0o600)
    return salt_file


def _graph_handler(events: list[dict[str, Any]]) -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        assert request.url.host == "graph.microsoft.com"
        if path == f"/v1.0/users/{OTHER_MAILBOX}/calendars":
            return _graph_error(403, "ErrorAccessDenied")
        if path == f"/v1.0/users/{MAILBOX}/calendars":
            return httpx.Response(200, json={"value": [{"id": CALENDAR_ID, "name": CALENDAR_NAME}]})
        assert path == f"/v1.0/users/{MAILBOX}/calendars/{CALENDAR_ID}/calendarView"
        return httpx.Response(200, json={"value": events})

    return handler


def _record(tmp_path: Path, *extra: str, events: list[dict[str, Any]] = RAW_EVENTS) -> int:
    return rc.main(
        [
            *("--env-file", str(_env_file(tmp_path)), "--start", "2026-03-23", "--end", "2026-03-31"),
            *("--out", str(tmp_path / "out"), "--salt-file", str(_salt_file(tmp_path)), *extra),
        ],
        token_provider=lambda config: "synthetic-token",
        transport=httpx.MockTransport(_graph_handler(events)),
        sleep=lambda _: None,
    )


def test_record_writes_a_fixture_and_summary_free_of_the_synthetic_input(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    status = _record(tmp_path, "--probe-mailbox", OTHER_MAILBOX, "--category", "spät ABGESAGT")

    summary = capsys.readouterr().out
    fixture_path = tmp_path / "out" / rc.FIXTURE_NAME
    fixture_text = fixture_path.read_text()
    fixture = json.loads(fixture_text)
    assert status == 0
    assert stat.S_IMODE(fixture_path.stat().st_mode) == 0o600
    assert len(fixture["value"]) == len(RAW_EVENTS)

    for text in (summary, fixture_text):
        assert not _name_tokens(text)
        secrets = (MAILBOX, OTHER_MAILBOX, TENANT_ID, CLIENT_ID, CALENDAR_NAME, CALENDAR_ID, "Musterweg", "+49 170")
        quoted = set(re.findall(r'"([^"]+)"', text))
        # Lists of leaks, not ``x not in text``: pytest would diff the whole fixture for a failure.
        assert [secret for secret in secrets if secret in text] == []
        assert [raw["id"] for raw in RAW_EVENTS if raw["id"] in quoted] == []
        assert [day for day in sorted(RAW_DATES) if day in text] == []
    assert not re.search(r"\d{4}-\d{2}-\d{2}", summary)
    # Prefixes only: no subject with its (pseudonymized) name part reaches the summary.
    assert [line for line in summary.splitlines() if " mit " in line] == ["  lessons (<subject> mit <name>): 5"]
    assert not re.search(r"\d{4}-\d{2}-\d{2}", json.dumps(fixture["meta"]))
    assert "lastModifiedDateTime" not in json.dumps(fixture["meta"])
    assert fixture["meta"]["fields"] == list(rc.FIXTURE_EVENT_FIELDS)
    assert all(list(event) == list(rc.FIXTURE_EVENT_FIELDS) for event in fixture["value"])


def test_record_refuses_a_git_work_tree_before_any_request(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no request expected")

    status = rc.main(
        [
            *("--env-file", str(tmp_path / "missing.env"), "--start", "2026-03-01", "--end", "2026-03-31"),
            *("--out", str(rc.REPO_ROOT / "tests" / "fixtures"), "--salt-file", str(tmp_path / "salt")),
        ],
        token_provider=lambda config: pytest.fail("no token expected"),
        transport=httpx.MockTransport(handler),
    )

    assert status == 1
    assert not (tmp_path / "salt").exists()


def test_an_unexpected_error_prints_only_its_type(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    malformed = [_event("e1", "Mathe mit Erika Mustermann", "2026-03-24T15:00:00", "2026-03-24T16:00:00")]
    malformed[0]["start"] = {"dateTime": "2026-03-24T15:00:00 Erika Mustermann", "timeZone": "UTC"}

    status = _record(tmp_path, events=malformed)

    captured = capsys.readouterr()
    assert status == 1
    assert captured.err.splitlines()[-1] == "error: unexpected ValueError; its message is withheld"
    assert "2026-03-24" not in captured.err and "Mustermann" not in captured.err
    assert captured.out == ""
    assert not (tmp_path / "out" / rc.FIXTURE_NAME).exists()


def test_a_failing_token_provider_does_not_echo_its_message(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    def token_provider(config: rc.GraphConfig) -> str:
        raise OSError(f"cannot reach {rc.AUTHORITY_BASE_URL}/{config.tenant_id}")

    status = rc.main(
        [
            *("--env-file", str(_env_file(tmp_path)), "--start", "2026-03-23", "--end", "2026-03-31"),
            *("--out", str(tmp_path / "out"), "--salt-file", str(_salt_file(tmp_path))),
        ],
        token_provider=token_provider,
    )

    assert status == 1
    assert TENANT_ID not in capsys.readouterr().err


@pytest.mark.parametrize(
    ("arguments", "planted"),
    [
        (["--start", "2026-13-45", "--end", "2026-03-31"], "2026-13-45"),
        (["--start", "2026-03-01", "--end", "2026-03-31", "--probe-mailbx", OTHER_MAILBOX], OTHER_MAILBOX),
        (["--start", "2026-03-01", "--end", "2026-03-31", OTHER_MAILBOX], OTHER_MAILBOX),
    ],
)
def test_arguments_that_do_not_parse_are_not_echoed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], arguments: list[str], planted: str
) -> None:
    with pytest.raises(SystemExit) as raised:
        rc.main(["--env-file", "x", "--out", str(tmp_path), *arguments])

    captured = capsys.readouterr()
    assert raised.value.code == 2
    assert "the arguments do not parse" in captured.err
    assert planted not in captured.out + captured.err


@pytest.mark.parametrize(
    ("settings", "extra", "planted"),
    [
        ({}, ["SYNTHETIC LINE WITHOUT AN EQUALS SIGN"], "SYNTHETIC LINE"),
        ({"GRAPH__CALENDAR_NAME": "Privat"}, [], "Erika Mustermann"),
        ({"GRAPH__MAILBOX": "erika-mustermann"}, [], "erika-mustermann"),
        ({"GRAPH__CERTIFICATE_PATH": "{tmp}/erika-mustermann.pem"}, [], "erika-mustermann"),
        ({"GRAPH__PRIVATE_KEY_PATH": "{tmp}/erika-mustermann.key"}, [], "erika-mustermann"),
    ],
    ids=["malformed env line", "visible calendar names", "mailbox", "certificate path", "key path"],
)
def test_config_and_lookup_errors_do_not_echo_their_input(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], settings: dict[str, str], extra: list[str], planted: str
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == f"/v1.0/users/{MAILBOX}/calendars"
        return httpx.Response(
            200, json={"value": [{"id": "c1", "name": "Erika Mustermann"}, {"id": "c2", "name": "x"}]}
        )

    overrides = {key: value.format(tmp=tmp_path) for key, value in settings.items()}
    status = rc.main(
        [
            *("--env-file", str(_env_file(tmp_path, extra, **overrides))),
            *("--start", "2026-03-23", "--end", "2026-03-31"),
            *("--out", str(tmp_path / "out"), "--salt-file", str(_salt_file(tmp_path))),
        ],
        token_provider=lambda config: "synthetic-token",
        transport=httpx.MockTransport(handler),
    )

    captured = capsys.readouterr()
    assert status == 1
    assert captured.err.startswith("error: ")
    assert planted not in captured.out + captured.err


# endregion
