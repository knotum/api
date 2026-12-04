# /// script
# requires-python = ">=3.14"
# dependencies = ["httpx>=0.28,<1", "msal>=1.35,<2"]
# ///
"""Probe Microsoft Graph for the calendar arc: SP-1 to SP-3 of ``docs/specs/calendar-categories.md``.

Only the maintainer runs this, on the maintainer's machine, after wave 1 is deployed and
``exchange-rbac-calendar.ps1 -Group`` has granted the three roles; agents never run it against Microsoft Graph.
It signs in exactly as ``record_calendar.py`` does (app-only, a certificate, the same env file outside the
repository; ``GRAPH__MAILBOX`` must be a member of the group) and runs one probe per call:

    uv run scripts/graph/probe_notifications.py --env-file ~/.config/knotum/graph-spike.env sp3
    uv run scripts/graph/probe_notifications.py --env-file ~/.config/knotum/graph-spike.env sp1 \\
        --notification-url https://<host>/graph/notifications --lifecycle-url https://<host>/graph/lifecycle \\
        [--second-notification-url <url>] [--outside <address outside both scopes>]
    uv run scripts/graph/probe_notifications.py --env-file ~/.config/knotum/graph-spike.env sp2

- ``sp1`` creates a subscription on ``users/{GRAPH__MAILBOX}/events`` (``created,updated``, 60 minutes, a random
  ``clientState``), then - if that worked - a second one with another ``notificationUrl``, lists
  ``GET /subscriptions`` and, with ``--outside``, tries the same on a mailbox outside the scope. The URLs must reach
  the deployed ``/graph/notifications`` and ``/graph/lifecycle``: Graph answers ``400`` when the endpoint fails the
  validation handshake, and such a run is inconclusive. The second URL defaults to the first with
  ``probe=second`` in its query.
- ``sp2`` creates a weekly test series of three occurrences, about five years ahead, in the default calendar -
  titled as a probe, free, no attendees, no reminder, no online meeting - gives its second occurrence
  ``Abgesagt``, moves its third to a synthetic location (an exception without a category), sets the master to
  ``Discord`` and reads the occurrences right after that and about 30 seconds later. It then sends one ``PATCH``
  with the master's etag from before that change and one with its current etag. Before that it reads the master
  once more with ``MASTER_WITH_EXCEPTIONS_QUERY`` (whether a nested ``$select`` is honoured) and says whether
  every event id it saw fits ``EVENT_ID_ALPHABET``.
- ``sp3`` only reads: the four categories of the spec with their colour presets, and whether the calendar named
  ``GRAPH__CALENDAR_NAME`` is the default calendar and belongs to the mailbox.

Every probe deletes what it knows it created, also when it fails or is interrupted, and prints a hint for
everything it could not delete: a subscription expires by itself within 60 minutes, the test series is found by its
title prefix ``knotum API probe SP-2`` and its date. A deleted series lands in the mailbox's Deleted Items. A write
is sent once; only a cleanup ``DELETE`` answered ``429`` - which Graph did not carry out - is sent once more.
The output holds no address, token, ``clientState``, id (an id is shown as a short hash) or title of the mailbox -
only the probe's own category names and, in a cleanup hint, its own title prefix - so it is safe to paste into an
agent chat; read it before you share it.

The inline metadata above gives ``uv run`` its own environment, so the project gains no runtime dependency.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import secrets
import sys
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit, urlunsplit

import httpx

# The sign-in, the env file and the error rules are the recorder's, so both scripts reach the tenant one way. ty
# checks a PEP 723 script against its own environment, which knows neither spelling.
if __package__:  # imported by the tests, from the repository root
    from scripts.graph import record_calendar as rc  # ty: ignore[import-not-found]
else:  # ``uv run`` puts this directory first on sys.path
    import record_calendar as rc  # ty: ignore[import-not-found]

# region Constants

GRAPH_BASE_URL = rc.GRAPH_BASE_URL

CHANGE_TYPE = "created,updated"
SUBSCRIPTION_MINUTES = 60  # Graph raises anything under 45 minutes to 45
SECOND_URL_QUERY = ("probe", "second")

PROBE_TITLE = "knotum API probe SP-2 - synthetic series, safe to delete"
PROBE_LOCATION = "knotum API probe location"
FAR_FUTURE_DAYS = 5 * 365
SERIES_OCCURRENCES = 3
SERIES_START_UTC = "10:00:00"
SERIES_END_UTC = "10:30:00"
SECOND_READING_SECONDS = 30.0

CANCELLED = "Abgesagt"
MASTER_CATEGORY = "Discord"
SPEC_CATEGORIES = ("Discord", "Teams", "Telefon", "Abgesagt")
CHANGE_TYPES = frozenset({"created", "updated", "deleted"})

# The calendar client's read of a series master: only two fields of each exception, if Graph honours the nested
# ``$select``. Learn documents neither that nor the id alphabet below; SP-2 shows both.
MASTER_WITH_EXCEPTIONS_QUERY: dict[str, str] = {
    "$select": "id,type,subject,categories,isOnlineMeeting,onlineMeetingProvider,location,seriesMasterId",
    "$expand": "exceptionOccurrences($select=id,categories)",
}
EVENT_ID_ALPHABET = re.compile(r"[A-Za-z0-9+/=_-]{1,512}", re.ASCII)

_COLOR = re.compile(r"^(none|preset\d{1,2})$", re.IGNORECASE)
_GUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)

ProbeError = rc.RecorderError

# endregion


# region Microsoft Graph


def _json_object(response: httpx.Response) -> dict[str, Any]:
    """The JSON object of a successful answer; any other answer is a ``GraphError`` with status and code only."""
    if not response.is_success:
        raise rc.GraphError(response.status_code, rc._error_code(response))
    try:
        body = response.json()
    except ValueError:
        raise ProbeError("Microsoft Graph returned no JSON") from None
    if not isinstance(body, dict):
        raise ProbeError("Microsoft Graph returned no JSON object")
    return body


def _dict(item: object) -> dict[str, Any]:
    return item if isinstance(item, dict) else {}


class ProbeClient:
    """Microsoft Graph for the probes: a read repeats a 429 a bounded number of times, a write is sent once."""

    def __init__(
        self,
        token: str,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._http = httpx.Client(
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
                "Prefer": 'outlook.timezone="UTC"',
            },
            timeout=rc.HTTP_TIMEOUT_SECONDS,
            transport=transport,
        )
        self.sleep = sleep

    def __enter__(self) -> ProbeClient:
        return self

    def __exit__(self, *_: object) -> None:
        self._http.close()

    def _send(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, str] | None = None,
        json: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        if not url.startswith(f"{GRAPH_BASE_URL}/"):
            raise ProbeError("refusing to send the token outside Microsoft Graph")
        try:
            return self._http.request(method, url, params=params, json=json, headers=headers)
        except httpx.HTTPError as error:
            # The exception text would carry the URL, and with it the mailbox.
            raise ProbeError(f"request to Microsoft Graph failed: {type(error).__name__}") from None

    def get(self, url: str, params: dict[str, str] | None = None) -> httpx.Response:
        for attempt in range(rc.MAX_RETRIES + 1):
            response = self._send("GET", url, params=params)
            if response.status_code == 429 and attempt < rc.MAX_RETRIES:
                delay = rc._retry_after(response)
                rc._warn(f"throttled by Microsoft Graph; retry {attempt + 1}/{rc.MAX_RETRIES} in {delay:g}s")
                self.sleep(delay)
                continue
            return response
        raise AssertionError("unreachable")

    def read(self, url: str, params: dict[str, str] | None = None) -> dict[str, Any]:
        return _json_object(self.get(url, params))

    def values(self, url: str, params: dict[str, str] | None = None) -> Iterator[dict[str, Any]]:
        next_url: str | None = url
        while next_url:
            page = self.read(next_url, params)
            values = page.get("value")
            if not isinstance(values, list):
                raise ProbeError('Microsoft Graph returned a page without a "value" list')
            yield from (value for value in values if isinstance(value, dict))
            next_url = page.get("@odata.nextLink")
            params = None  # the next link carries every query parameter

    def write(
        self, method: str, url: str, *, json: dict[str, Any] | None = None, headers: dict[str, str] | None = None
    ) -> httpx.Response:
        """One attempt, never repeated (ADR 0010, point 3): the caller reads the status."""
        return self._send(method, url, json=json, headers=headers)

    def delete(self, url: str) -> httpx.Response:
        """A cleanup ``DELETE``: a ``429`` means Graph did not carry it out, so it is sent once more after
        ``Retry-After`` - no write is repeated."""
        response = self._send("DELETE", url)
        if response.status_code == 429:
            self.sleep(rc._retry_after(response))
            response = self._send("DELETE", url)
        return response


def _segment(value: str) -> str:
    return quote(value, safe="")


def short_ref(value: object) -> str:
    """A short hash that tells ids apart in the output without showing one."""
    return hashlib.sha256(str(value).encode()).hexdigest()[:8]


def _status(response: httpx.Response) -> str:
    """``HTTP 403 (ErrorAccessDenied)`` - the code only: Graph's message may name the mailbox."""
    code = rc._error_code(response)
    return f"HTTP {response.status_code}" + (f" ({code})" if code else "")


def outcome(response: httpx.Response, *, success: str) -> str:
    return f"{success} ({_status(response)})" if response.is_success else f"failed: {_status(response)}"


@dataclass(frozen=True, slots=True)
class _Leftover:
    what: str
    remove: Callable[[], tuple[bool, str]]  # (gone, what happened)
    if_left: str


class Cleanup:
    """What a probe created, removed in reverse order whatever happened; what stays is named with a hint."""

    def __init__(self, client: ProbeClient) -> None:
        self._client = client
        self._items: list[_Leftover] = []

    def add(self, what: str, url: str, *, if_left: str) -> None:
        def remove() -> tuple[bool, str]:
            response = self._client.delete(url)
            if response.status_code == 404:
                return True, f"already gone ({_status(response)})"
            return response.is_success, "deleted" if response.is_success else _status(response)

        self._items.append(_Leftover(what, remove, if_left))

    def add_lookup(self, what: str, remove: Callable[[], tuple[bool, str]], *, if_left: str) -> None:
        self._items.append(_Leftover(what, remove, if_left))

    def run(self) -> bool:
        """Whether everything is gone. A failure is named and the rest still removed; an interrupt names every
        item it leaves and is raised again."""
        items, self._items = list(reversed(self._items)), []
        clean = True
        for index, item in enumerate(items):
            try:
                gone, note = item.remove()
            except ProbeError as error:  # its text is the script's own: a status, a code or a type
                gone, note = False, str(error)
            except Exception as error:
                gone, note = False, type(error).__name__
            except BaseException:
                for rest in items[index:]:
                    print(f"cleanup: interrupted, {rest.what} NOT deleted; {rest.if_left}")
                raise
            if gone:
                print(f"cleanup: {item.what} {note}")
            else:
                clean = False
                print(f"cleanup: FAILED to delete {item.what} ({note}); {item.if_left}")
        return clean


# endregion


# region SP-1 - subscriptions


def _expiration(now: datetime) -> str:
    return f"{now + timedelta(minutes=SUBSCRIPTION_MINUTES):%Y-%m-%dT%H:%M:%S}Z"


def subscription_outcome(response: httpx.Response) -> str:
    """What a create says - only a 403 is a refusal by authorisation; a 400 is the endpoint's validation."""
    status = response.status_code
    if status == 201:
        return f"created ({_status(response)})"
    if status == 403:
        return f"refused by authorisation ({_status(response)})"
    if status == 409:
        return f"refused as a duplicate ({_status(response)})"
    if status == 400:
        return f"endpoint validation failed or bad request - inconclusive ({_status(response)})"
    return f"inconclusive ({_status(response)})"


def create_subscription(
    client: ProbeClient,
    cleanup: Cleanup,
    *,
    resource: str,
    notification_url: str,
    lifecycle_url: str,
    label: str,
    now: datetime,
) -> tuple[httpx.Response, str | None]:
    """One create with a fresh random ``clientState``; a created subscription is handed to the cleanup at once."""
    if_left = f"it expires by itself within {SUBSCRIPTION_MINUTES} minutes"
    try:
        response = client.write(
            "POST",
            f"{GRAPH_BASE_URL}/subscriptions",
            json={
                "changeType": CHANGE_TYPE,
                "notificationUrl": notification_url,
                "lifecycleNotificationUrl": lifecycle_url,
                "resource": resource,
                "expirationDateTime": _expiration(now),
                "clientState": secrets.token_urlsafe(48),
            },
        )
        # The answer echoes the clientState: only the id is taken from it.
        subscription_id = _json_object(response).get("id") if response.status_code == 201 else None
    except BaseException:
        print(f"{label}: outcome unknown - a subscription may exist; {if_left}")
        raise
    if response.status_code >= 500:
        print(f"{label}: a server error leaves the outcome unknown - a subscription may exist; {if_left}")
    if response.status_code == 201 and not (isinstance(subscription_id, str) and subscription_id):
        print(f"{label}: created, but the answer named no id; {if_left}")
        return response, None
    if subscription_id:
        cleanup.add(
            f"{label} [{short_ref(subscription_id)}]",
            f"{GRAPH_BASE_URL}/subscriptions/{_segment(subscription_id)}",
            if_left=if_left,
        )
    return response, subscription_id


def spell_resource(resource: object, addresses: dict[str, str]) -> str:
    """How Graph spells a resource, with the given addresses as placeholders and GUIDs as ``{id}``; anything that
    still holds an address, also percent-encoded, is withheld."""
    text = unquote(str(resource))
    for address, placeholder in addresses.items():
        text = re.sub(re.escape(address), placeholder, text, flags=re.IGNORECASE)
    text = _GUID.sub("{id}", text)
    if "@" in text or "%40" in text.casefold() or len(text) > 200:
        return "(withheld: it holds another address)"
    return text


def _change_type(value: object) -> str:
    parts = str(value).split(",")
    return str(value) if all(part in CHANGE_TYPES for part in parts) else "(other)"


def print_listing(client: ProbeClient, created: dict[str, str], addresses: dict[str, str]) -> None:
    listed = list(client.values(f"{GRAPH_BASE_URL}/subscriptions"))
    print(f"GET /subscriptions: {len(listed)} subscription(s) of this app")
    by_id = {item.get("id"): item for item in listed}
    ours = set(created.values())
    for label, subscription_id in created.items():
        item = by_id.get(subscription_id)
        if item is None:
            print(f"  {label}: not in the listing")
            continue
        state = "absent" if item.get("clientState") in (None, "") else "present (withheld)"
        print(
            f"  {label}: resource spelled {spell_resource(item.get('resource'), addresses)!r},"
            f" changeType {_change_type(item.get('changeType'))!r}, clientState {state}"
        )
    spelled = {spell_resource(item.get("resource"), addresses).casefold() for item in listed if item.get("id") in ours}
    others = [
        item
        for item in listed
        if item.get("id") not in ours and spell_resource(item.get("resource"), addresses).casefold() in spelled
    ]
    print(f"  other subscriptions on the same resource: {len(others)}")


def probe_subscriptions(
    client: ProbeClient, cleanup: Cleanup, config: rc.GraphConfig, args: argparse.Namespace
) -> None:
    print("knotum API Graph probe SP-1 - subscriptions under the Exchange grants (read it before you share it)")
    now = datetime.now(UTC)
    addresses = {config.mailbox: "{mailbox}"} | ({args.outside: "{outside}"} if args.outside else {})
    resource = f"users/{config.mailbox}/events"
    created: dict[str, str] = {}

    response, first_id = create_subscription(
        client,
        cleanup,
        resource=resource,
        notification_url=args.notification_url,
        lifecycle_url=args.lifecycle_url,
        label="subscription 1",
        now=now,
    )
    print(f"create on users/{{mailbox}}/events: {subscription_outcome(response)}")
    if not first_id:
        print("second create: not run (the first create made no subscription)")
        print("create on a mailbox outside the scope: not run - it proves nothing without subscription 1")
        return
    created["subscription 1"] = first_id

    # Learn calls a create with the changeType and resource of an existing subscription a duplicate (409),
    # whatever its URL; this create shows what Graph does.
    response, second_id = create_subscription(
        client,
        cleanup,
        resource=resource,
        notification_url=args.second_notification_url,
        lifecycle_url=args.lifecycle_url,
        label="subscription 2",
        now=now,
    )
    print(f"second create, same resource and changeType, another notificationUrl: {subscription_outcome(response)}")
    if second_id:
        created["subscription 2"] = second_id
        print(f"  the same id as subscription 1: {'yes' if second_id == first_id else 'no'}")

    print_listing(client, created, addresses)

    if args.outside:
        response, outside_id = create_subscription(
            client,
            cleanup,
            resource=f"users/{args.outside}/events",
            notification_url=args.notification_url,
            lifecycle_url=args.lifecycle_url,
            label="the --outside subscription",
            now=now,
        )
        verdict = (
            "NOT refused" if outside_id else "as expected" if response.status_code == 403 else "not a refusal by RBAC"
        )
        print(f"create on users/{{outside}}/events: {subscription_outcome(response)} - {verdict}")
    else:
        print("create on a mailbox outside the scope: not run (no --outside)")


# endregion


# region SP-2 - series and exceptions


def far_future_monday(today: date) -> date:
    day = today + timedelta(days=FAR_FUTURE_DAYS)
    return day + timedelta(days=(7 - day.weekday()) % 7)


def series_body(first_day: date, transaction_id: str) -> dict[str, Any]:
    """A synthetic weekly series: marked as a probe, free, no attendees, no reminder, no meeting, no category.

    ``transactionId`` finds it again when the create's outcome is unknown.
    """
    return {
        "subject": PROBE_TITLE,
        "start": {"dateTime": f"{first_day.isoformat()}T{SERIES_START_UTC}", "timeZone": "UTC"},
        "end": {"dateTime": f"{first_day.isoformat()}T{SERIES_END_UTC}", "timeZone": "UTC"},
        "isReminderOn": False,
        "isOnlineMeeting": False,
        "showAs": "free",
        "attendees": [],
        "categories": [],
        "transactionId": transaction_id,
        "recurrence": {
            "pattern": {"type": "weekly", "interval": 1, "daysOfWeek": ["monday"]},
            "range": {
                "type": "numbered",
                "startDate": first_day.isoformat(),
                "numberOfOccurrences": SERIES_OCCURRENCES,
            },
        },
    }


def describe_categories(categories: object) -> str:
    """The probe's own category names as they are; anything else only counted."""
    names = [name for name in categories if isinstance(name, str)] if isinstance(categories, list) else []
    known = [name for name in names if name in (CANCELLED, MASTER_CATEGORY)]
    others = len(names) - len(known)
    return "[" + ", ".join([*known, *([f"{others} other"] if others else [])]) + "]"


def _keys(item: object) -> str:
    """An object's keys - property names, never values."""
    return ", ".join(sorted(item)) if isinstance(item, dict) else "(no object)"


def _union_keys(items: list[Any]) -> str:
    return ", ".join(sorted({key for item in items for key in _dict(item)})) or "(none)"


def _window(first_day: date) -> dict[str, str]:
    return {
        "startDateTime": f"{first_day.isoformat()}T00:00:00Z",
        "endDateTime": f"{(first_day + timedelta(weeks=SERIES_OCCURRENCES)).isoformat()}T00:00:00Z",
    }


def _instances(client: ProbeClient, master_url: str, first_day: date) -> list[dict[str, Any]]:
    """The series' instances in start order."""
    params = _window(first_day) | {"$select": "id,type,categories,start"}
    items = list(client.values(f"{master_url}/instances", params))
    return sorted(items, key=lambda item: str(_dict(item.get("start")).get("dateTime", "")))


def _require(response: httpx.Response) -> None:
    if not response.is_success:
        raise rc.GraphError(response.status_code, rc._error_code(response))


def _series_lookup(
    client: ProbeClient, user_url: str, first_day: date, transaction_id: str
) -> Callable[[], tuple[bool, str]]:
    """Finds the series by its ``transactionId`` in the probe's far-future window and deletes only that one."""

    def remove() -> tuple[bool, str]:
        params = _window(first_day) | {"$select": "id,type,seriesMasterId"}
        masters = {
            master
            for item in client.values(f"{user_url}/calendar/calendarView", params)
            if isinstance(master := item.get("seriesMasterId"), str) and master
        }
        for master_id in sorted(masters):
            master_url = f"{user_url}/events/{_segment(master_id)}"
            if client.read(master_url, {"$select": "id,transactionId"}).get("transactionId") == transaction_id:
                response = client.delete(master_url)
                gone = response.is_success or response.status_code == 404
                return gone, "found by its transactionId and deleted" if gone else _status(response)
        return False, "not found by its transactionId"

    return remove


def category_verdict(categories: object, own: list[str]) -> str:
    """Whether an exception kept its own categories or took the master's."""
    if categories == own:
        return "kept its own"
    if categories == [MASTER_CATEGORY]:
        return "took the master's"
    return "neither its own nor the master's"


_EXCEPTIONS = ((1, "occurrence 2 (Abgesagt)", [CANCELLED]), (2, "occurrence 3 (moved, no category)", []))


def _report_exceptions(occurrences: list[dict[str, Any]], before: dict[int, Any], reading: str) -> None:
    for position, label, own in _EXCEPTIONS:
        item = occurrences[position] if len(occurrences) > position else {}
        categories = item.get("categories")
        same_id = "yes" if item.get("id") == before.get(position) else "no"
        print(
            f"  {reading}: {label}: type {item.get('type')}, categories {describe_categories(categories)}"
            f" - {category_verdict(categories, own)}; same id as before {same_id}"
        )


def _ids(items: list[Any]) -> list[object]:
    return [_dict(item).get("id") for item in items]


def id_alphabet(ids: list[object]) -> str:
    """Whether every id fits ``EVENT_ID_ALPHABET``: a verdict, a count and the offending characters - never an id."""
    checked = {value for value in ids if isinstance(value, str)}
    if all(EVENT_ID_ALPHABET.fullmatch(value) for value in checked):
        return f"true ({len(checked)} checked)"
    offending = sorted({char for value in checked for char in value if not EVENT_ID_ALPHABET.fullmatch(char)})
    named = ", ".join(repr(char) for char in offending) or "none (a length outside 1 to 512)"
    return f"false ({len(checked)} checked); offending characters: {named}"


def _read_with_nested_select(client: ProbeClient, master_url: str) -> list[object]:
    """The master read as the calendar client reads it; a refusal is a result, not a failure. Its ids are returned."""
    label = MASTER_WITH_EXCEPTIONS_QUERY["$expand"]
    response = client.get(master_url, MASTER_WITH_EXCEPTIONS_QUERY)
    print(f"GET of the master with $expand={label}: {outcome(response, success='answered')}")
    if not response.is_success:
        return []
    master = _json_object(response)
    items = master.get("exceptionOccurrences")
    items = items if isinstance(items, list) else []
    print(f"  master keys: {_keys(master)}")
    print(f"  exceptionOccurrences: {len(items)} item(s); keys: {_union_keys(items)}")
    print(f"  exceptionOccurrences@odata.nextLink: {str('exceptionOccurrences@odata.nextLink' in master).lower()}")
    return [master.get("id"), *_ids(items)]


def probe_series(client: ProbeClient, cleanup: Cleanup, config: rc.GraphConfig, *, today: date) -> None:
    print("knotum API Graph probe SP-2 - series and exceptions (read it before you share it)")
    user_url = rc._user_url(config.mailbox)
    events_url = f"{user_url}/events"
    first_day = far_future_monday(today)
    transaction_id = secrets.token_hex(16)
    if_left = (
        "delete it by hand in the lesson mailbox: its title starts with 'knotum API probe SP-2',"
        f" its first occurrence is on {first_day.isoformat()}"
    )

    def look_up() -> None:
        lookup = _series_lookup(client, user_url, first_day, transaction_id)
        cleanup.add_lookup("the test series", lookup, if_left=if_left)

    try:
        response = client.write("POST", events_url, json=series_body(first_day, transaction_id))
        master_id = _json_object(response).get("id") if response.is_success else None
    except BaseException:
        # A timeout, a dropped connection, an interrupt or an unreadable answer: the series may exist.
        print("create the test series: outcome unknown - the cleanup looks for it by its transactionId")
        look_up()
        raise
    print(f"create the test series in the default calendar: {outcome(response, success='created')}")
    if response.status_code >= 500:
        print("  a server error leaves the outcome unknown - the cleanup looks for it by its transactionId")
        look_up()
    _require(response)
    if not isinstance(master_id, str) or not master_id:
        look_up()
        raise ProbeError("the series was created but the answer named no id")
    master_url = f"{events_url}/{_segment(master_id)}"
    cleanup.add(f"the test series [{short_ref(master_id)}]", master_url, if_left=if_left)

    occurrences = _instances(client, master_url, first_day)
    seen: list[object] = [master_id, *_ids(occurrences)]  # every event id the probe saw, for the alphabet check
    print(f"occurrences: {len(occurrences)} ({', '.join(str(item.get('type')) for item in occurrences)})")
    if len(occurrences) < SERIES_OCCURRENCES or not all(isinstance(item.get("id"), str) for item in occurrences):
        raise ProbeError(f"the series has fewer than {SERIES_OCCURRENCES} occurrences")

    response = client.write("PATCH", f"{events_url}/{_segment(occurrences[1]['id'])}", json={"categories": [CANCELLED]})
    print(f"occurrence 2 set to {CANCELLED}: {outcome(response, success='done')}")
    _require(response)
    response = client.write(
        "PATCH", f"{events_url}/{_segment(occurrences[2]['id'])}", json={"location": {"displayName": PROBE_LOCATION}}
    )
    print(f"occurrence 3 moved to a synthetic location, no category: {outcome(response, success='done')}")
    _require(response)

    marked = _instances(client, master_url, first_day)
    seen += _ids(marked)
    before = {position: item.get("id") for position, item in enumerate(marked)}
    print("before the master change:")
    _report_exceptions(marked, before, "reading 0")

    master = client.read(master_url, {"$select": "id,categories"})
    seen.append(master.get("id"))
    stale_etag = master.get("@odata.etag")
    print(f"  master categories: {describe_categories(master.get('categories'))}")
    response = client.write("PATCH", master_url, json={"categories": [MASTER_CATEGORY]})
    print(f"master set to {MASTER_CATEGORY}: {outcome(response, success='done')}")
    _require(response)

    print("after the master change:")
    master = client.read(master_url, {"$select": "id,categories"})
    seen.append(master.get("id"))
    print(f"  master categories: {describe_categories(master.get('categories'))}")
    reading = _instances(client, master_url, first_day)
    seen += _ids(reading)
    _report_exceptions(reading, before, "reading 1, at once")
    client.sleep(SECOND_READING_SECONDS)
    reading = _instances(client, master_url, first_day)
    seen += _ids(reading)
    _report_exceptions(reading, before, f"reading 2, {SECOND_READING_SECONDS:g} s later")

    response = client.get(
        master_url,
        {"$select": "id,type,categories,exceptionOccurrences", "$expand": "exceptionOccurrences"},
    )
    print(f"GET of the master with $expand=exceptionOccurrences: {outcome(response, success='answered')}")
    if response.is_success:
        expanded = _json_object(response)
        items = expanded.get("exceptionOccurrences")
        items = items if isinstance(items, list) else []
        print(f"  master keys: {_keys(expanded)}")
        print(f"  exceptionOccurrences: {len(items)} item(s); keys: {_union_keys(items)}")
        print(f"  their categories: {'; '.join(describe_categories(_dict(i).get('categories')) for i in items)}")
        seen += [expanded.get("id"), *_ids(items)]

    seen += _read_with_nested_select(client, master_url)
    print(f"event ids fit {EVENT_ID_ALPHABET.pattern}: {id_alphabet(seen)}")

    probe_if_match(client, master_url, stale_etag)


def probe_if_match(client: ProbeClient, master_url: str, stale_etag: object) -> None:
    """A stale etag must be refused and the current one accepted: only both together show ``If-Match`` works.

    Both send the master's current categories, so neither changes the series.
    """
    if not (isinstance(stale_etag, str) and stale_etag):
        print("If-Match: not run (the master's read had no @odata.etag)")
        return
    body = {"categories": [MASTER_CATEGORY]}
    stale = client.write("PATCH", master_url, json=body, headers={"If-Match": stale_etag})
    print(f"PATCH of the master with its etag from before the change (If-Match): {_status(stale)}")
    current_etag = client.read(master_url, {"$select": "id"}).get("@odata.etag")
    if not (isinstance(current_etag, str) and current_etag):
        print("PATCH with the current etag: not run (no @odata.etag); If-Match honoured: inconclusive")
        return
    current = client.write("PATCH", master_url, json=body, headers={"If-Match": current_etag})
    print(f"PATCH of the master with its current etag (If-Match): {_status(current)}")
    honoured = (
        "yes"
        if stale.status_code == 412 and current.is_success
        else "no"
        if stale.is_success and current.is_success
        else "inconclusive"
    )
    print(f"If-Match honoured: {honoured}")


# endregion


# region SP-3 - categories and calendar


def _color(value: object) -> str:
    return str(value) if _COLOR.fullmatch(str(value)) else "(unknown colour value)"


def probe_categories(client: ProbeClient, config: rc.GraphConfig) -> None:
    print("knotum API Graph probe SP-3 - categories and calendar, read-only (read it before you share it)")
    user_url = rc._user_url(config.mailbox)

    categories = list(client.values(f"{user_url}/outlook/masterCategories"))
    by_name: dict[str, dict[str, Any]] = {}
    for item in categories:
        name = item.get("displayName")
        if isinstance(name, str):
            by_name.setdefault(name.casefold(), item)
    print(f"master categories: {len(categories)}")
    for name in SPEC_CATEGORIES:
        item = by_name.get(name.casefold())
        if item is None:
            print(f"  {name}: missing")
            continue
        case = "" if item.get("displayName") == name else " (spelled in another case)"
        print(f"  {name}: present, {_color(item.get('color'))}{case}")
    spec = {name.casefold() for name in SPEC_CATEGORIES}
    print(f"  other categories: {len([key for key in by_name if key not in spec])} (names withheld)")

    calendars = list(client.values(f"{user_url}/calendars", {"$select": "name,isDefaultCalendar,owner"}))
    mailbox = config.mailbox.casefold()

    def owned(calendar: dict[str, Any]) -> str:
        owner = _dict(calendar.get("owner")).get("address")
        return "true" if isinstance(owner, str) and owner.casefold() == mailbox else "false"

    named: list[dict[str, Any]] = []
    for matches in (
        [c for c in calendars if c.get("name") == config.calendar_name],
        [c for c in calendars if str(c.get("name", "")).casefold() == config.calendar_name.casefold()],
    ):
        if matches:
            named = matches
            break
    print(f"calendars: {len(calendars)}")
    if len(named) == 1:
        is_default = str(named[0].get("isDefaultCalendar") is True).lower()
        print(
            f"  the calendar named GRAPH__CALENDAR_NAME: isDefaultCalendar {is_default},"
            f" owner equals the mailbox {owned(named[0])}"
        )
    else:
        print(f"  the calendar named GRAPH__CALENDAR_NAME: {'not found' if not named else f'{len(named)} matches'}")
    defaults = [c for c in calendars if c.get("isDefaultCalendar") is True]
    if len(defaults) == 1:
        print(f"  the default calendar: owner equals the mailbox {owned(defaults[0])}")
    else:
        print(f"  the default calendar: {len(defaults)} found")


# endregion


# region CLI


def _https_url(value: str, option: str) -> str:
    parts = urlsplit(value)
    if parts.scheme != "https" or not parts.hostname or parts.fragment:
        raise ProbeError(f"{option} must be an https URL without a fragment")
    return value


def second_url(notification_url: str) -> str:
    """The notification URL with ``probe=second`` in its query: another URL that reaches the same route."""
    parts = urlsplit(notification_url)
    query = urlencode([*parse_qsl(parts.query, keep_blank_values=True), SECOND_URL_QUERY])
    return urlunsplit(parts._replace(query=query))


def _refuse_under_test_or_ci() -> None:
    """The probes write to a live mailbox: never from a test run (as ``app/integrations/guards.py``) or CI."""
    if "pytest" in sys.modules or "PYTEST_VERSION" in os.environ or os.environ.get("CI"):
        raise ProbeError("refusing to reach Microsoft Graph under pytest or CI; the probes are the maintainer's")


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = rc._QuietParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--env-file", type=Path, required=True, help="the Graph config (mode 600)")
    probes = parser.add_subparsers(dest="probe", required=True, metavar="{sp1,sp2,sp3}")
    sp1 = probes.add_parser("sp1", help="subscriptions under the Exchange grants")
    sp1.add_argument("--notification-url", required=True, help="https URL of the deployed /graph/notifications")
    sp1.add_argument("--lifecycle-url", required=True, help="https URL of the deployed /graph/lifecycle")
    sp1.add_argument("--second-notification-url", help="the second create's URL (default: probe=second added)")
    sp1.add_argument("--outside", help="a mailbox outside both scopes; expects a refusal")
    probes.add_parser("sp2", help="series and exceptions (writes a synthetic series and deletes it)")
    probes.add_parser("sp3", help="categories and calendar (read-only)")
    return parser.parse_args(argv)


def _check_sp1(args: argparse.Namespace, config: rc.GraphConfig) -> None:
    args.notification_url = _https_url(args.notification_url, "--notification-url")
    args.lifecycle_url = _https_url(args.lifecycle_url, "--lifecycle-url")
    args.second_notification_url = _https_url(
        args.second_notification_url or second_url(args.notification_url), "--second-notification-url"
    )
    if args.second_notification_url == args.notification_url:
        raise ProbeError("--second-notification-url must differ from --notification-url")
    if args.outside is not None and ("@" not in args.outside or args.outside.casefold() == config.mailbox.casefold()):
        raise ProbeError("--outside must be the address of another mailbox")


def main(
    argv: Sequence[str] | None = None,
    *,
    token_provider: Callable[[rc.GraphConfig], str] = rc.acquire_token,
    transport: httpx.BaseTransport | None = None,
    sleep: Callable[[float], None] = time.sleep,
    today: Callable[[], date] = date.today,
) -> int:
    args = _parse_args(argv)
    clean = True
    try:
        # Exactly a mock transport reaches no network (``_is_mock`` in ``app/integrations/transport.py``).
        if type(transport) is not httpx.MockTransport:
            _refuse_under_test_or_ci()
        config = rc.load_config(args.env_file)
        if args.probe == "sp1":
            _check_sp1(args, config)
        with ProbeClient(token_provider(config), transport=transport, sleep=sleep) as client:
            cleanup = Cleanup(client)
            try:
                if args.probe == "sp1":
                    probe_subscriptions(client, cleanup, config, args)
                elif args.probe == "sp2":
                    probe_series(client, cleanup, config, today=today())
                else:
                    probe_categories(client, config)
            finally:
                clean = cleanup.run()
    except KeyboardInterrupt:
        # No traceback: it would show local paths, and with them the account name.
        print("error: interrupted; see the cleanup lines for anything left behind", file=sys.stderr)
        return 130
    except ProbeError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except Exception as error:
        # The type only: the text of an unexpected error may carry an address, an id or a tenant id.
        print(f"error: unexpected {type(error).__name__}; its message is withheld", file=sys.stderr)
        return 1
    if not clean:
        print("error: the probe left something behind; see the cleanup lines", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

# endregion
