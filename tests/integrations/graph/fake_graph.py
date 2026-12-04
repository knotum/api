"""A synthetic Microsoft Graph and login endpoint behind ``httpx.MockTransport``, answering from fixtures G1 to G7.

Every request is remembered; an answer can be a response, an exception, a callable or a queue of them, of which
the last one stays. The fixtures are synthetic (``tests/fixtures/graph/README.md``). The default calendar, the events,
the subscription, the category list and the delta of a lesson mailbox row (``ROW_MAILBOX``) have no fixture: they are
built here, from synthetic values that are easy to find in a log line or an error (``EVENT_ID``, ``SUBJECT``,
``LOCATION``, ``SUBSCRIPTION_ID``, ``CLIENT_STATE``, ``DELTA_TOKEN``).
"""

import base64
import datetime as dt
import hashlib
import json
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "graph"
LOGIN_HOST = "login.microsoftonline.com"
GRAPH_HOST = "graph.microsoft.com"

type Answer = httpx.Response | Exception | Callable[[httpx.Request], httpx.Response]


@cache
def fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / f"{name}.json").read_text())


def answer(name: str) -> httpx.Response:
    """The recorded response of a fixture."""
    response = fixture(name)["response"]
    return httpx.Response(response["status"], json=response["body"], headers=response["headers"])


TOKEN_REQUEST = fixture("g7-token-response")["request"]
TENANT_ID = TOKEN_REQUEST["path"].split("/")[1]
CLIENT_ID = TOKEN_REQUEST["body"]["client_id"]
ACCESS_TOKEN = fixture("g7-token-response")["response"]["body"]["access_token"]
CALENDARS = fixture("g1-calendars")
MAILBOX = CALENDARS["request"]["path"].split("/")[3]
CALENDAR_NAME, CALENDAR_ID = next(
    (calendar["name"], calendar["id"])
    for calendar in CALENDARS["response"]["body"]["value"]
    if calendar["name"] == "Unterricht"
)
VIEW = fixture("g1-calendar-view-page-1")["request"]
VIEW_PATH = VIEW["path"]
WINDOW = tuple(dt.datetime.fromisoformat(VIEW["params"][key]) for key in ("startDateTime", "endDateTime"))

ROW_MAILBOX = "synthetic-lessons-row@example.org"
"""The address of a synthetic ``calendar.mailbox`` row - never ``GRAPH__MAILBOX``."""
DEFAULT_CALENDAR_PATH = f"/v1.0/users/{ROW_MAILBOX}/calendar"
EVENTS_PATH = f"/v1.0/users/{ROW_MAILBOX}/events"
EVENT_ID = "AAMkSyntheticEventId7f3a=="
SUBJECT = "Physik mit Synthia Probefall"
LOCATION = "Synthetic Room 4711"


def default_calendar(owner: object = ROW_MAILBOX) -> httpx.Response:
    """The row mailbox's default calendar; ``owner`` is its address, or a whole ``owner`` value if not a string."""
    owned = {"name": "Synthetic Owner", "address": owner} if isinstance(owner, str) else owner
    body = {"id": "AAMkSyntheticDefaultCalendar==", "name": "Kalender", "owner": owned}
    return httpx.Response(200, json={key: value for key, value in body.items() if value is not ...})


def graph_event(**changes: object) -> dict[str, Any]:
    """A single instance as Graph returns it, with more than the tagging asks for; a change of ``...`` drops a key."""
    event: dict[str, Any] = {
        "@odata.etag": 'W/"SyntheticEtag=="',
        "id": EVENT_ID,
        "type": "singleInstance",
        "subject": SUBJECT,
        "categories": [],
        "isOnlineMeeting": True,
        "onlineMeetingProvider": "teamsForBusiness",
        "location": {"displayName": LOCATION, "locationType": "default"},
        "seriesMasterId": None,
        "bodyPreview": f"Synthetic body of {SUBJECT}",
        "attendees": [{"emailAddress": {"name": "Synthia Probefall", "address": "synthia@example.org"}}],
        "organizer": {"emailAddress": {"name": "Synthetic Owner", "address": ROW_MAILBOX}},
    }
    event.update(changes)
    return {key: value for key, value in event.items() if value is not ...}


SUBSCRIPTIONS_PATH = "/v1.0/subscriptions"
SUBSCRIPTION_ID = "synthetic-subscription-5c1d"
CLIENT_STATE = "SyntheticClientState-0123456789-abcdefghijklmnopqrstuvwxyz-ABCDEFGHIJKLMNOP"
"""A synthetic ``clientState``: 75 characters of the alphabet ``secrets.token_urlsafe`` uses, within Graph's 128."""
NOTIFICATION_BASE_URL = "https://knotum.example.org"
EXPIRES = "2026-12-06T12:00:00.0000000Z"
MASTER_CATEGORIES_PATH = f"/v1.0/users/{ROW_MAILBOX}/outlook/masterCategories"
DELTA_PATH = f"/v1.0/users/{ROW_MAILBOX}/calendarView/delta"
SKIP_TOKEN = "SyntheticSkipTokenQ7"
DELTA_TOKEN = "SyntheticDeltaTokenZ3"
NEXT_LINK = f"https://{GRAPH_HOST}{DELTA_PATH}?$skiptoken={SKIP_TOKEN}"
DELTA_LINK = f"https://{GRAPH_HOST}{DELTA_PATH}?$deltatoken={DELTA_TOKEN}"


def graph_subscription(**changes: object) -> dict[str, Any]:
    """A subscription as Graph answers a create or a renewal - ``clientState`` included, as the documentation's
    example of a create shows it; a change of ``...`` drops a key."""
    subscription: dict[str, Any] = {
        "@odata.context": "https://graph.microsoft.com/v1.0/$metadata#subscriptions/$entity",
        "id": SUBSCRIPTION_ID,
        "resource": f"users/{ROW_MAILBOX}/events",
        "applicationId": "00000000-0000-4000-8000-000000000001",
        "changeType": "created,updated",
        "clientState": CLIENT_STATE,
        "notificationUrl": f"{NOTIFICATION_BASE_URL}/graph/notifications",
        "lifecycleNotificationUrl": f"{NOTIFICATION_BASE_URL}/graph/lifecycle",
        "expirationDateTime": EXPIRES,
        "creatorId": "00000000-0000-4000-8000-000000000002",
        "latestSupportedTlsVersion": "v1_2",
        "notificationContentType": "application/json",
    }
    subscription.update(changes)
    return {key: value for key, value in subscription.items() if value is not ...}


def collection(items: list[Any], *, next_link: str | None = None, delta_link: str | None = None) -> httpx.Response:
    """One page of a Graph collection; a delta page carries one of the two links."""
    body: dict[str, Any] = {"value": items}
    if next_link is not None:
        body["@odata.nextLink"] = next_link
    if delta_link is not None:
        body["@odata.deltaLink"] = delta_link
    return httpx.Response(200, json=body)


def removed(event_id: str = EVENT_ID) -> dict[str, Any]:
    """A delta item for an event that left the window or was deleted: an id and ``@removed``, nothing else."""
    return {"@odata.type": "#microsoft.graph.event", "id": event_id, "@removed": {"reason": "deleted"}}


def calendar_view(request: httpx.Request) -> httpx.Response:
    """G1's two pages: the second is the one ``@odata.nextLink`` of the first names."""
    return answer("g1-calendar-view-page-2" if request.url.params.get("$skip") == "3" else "g1-calendar-view-page-1")


def with_next_link(name: str, next_link: str | None) -> httpx.Response:
    body = {**fixture(name)["response"]["body"], "@odata.nextLink": next_link}
    return httpx.Response(200, json={key: value for key, value in body.items() if value is not None})


class FakeGraph:
    """Answers ``(method, path)`` routes of both hosts; an unknown route is Graph's 404."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.sleeps: list[float] = []
        self.routes: dict[tuple[str, str], list[Answer]] = {}
        self.on("POST", TOKEN_REQUEST["path"], answer("g7-token-response"))
        self.on("GET", CALENDARS["request"]["path"], answer("g1-calendars"))
        self.on("GET", VIEW_PATH, calendar_view)
        self.on("GET", DEFAULT_CALENDAR_PATH, default_calendar())
        self.on("GET", f"{EVENTS_PATH}/{EVENT_ID}", httpx.Response(200, json=graph_event()))

    def on(self, method: str, path: str, *answers: Answer) -> None:
        self.routes[(method, path)] = list(answers)

    def sent(self) -> list[str]:
        return [f"{request.method} {request.url.host}{request.url.path}" for request in self.requests]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        queue = self.routes.get((request.method, request.url.path))
        if not queue:
            return httpx.Response(404, json={"error": {"code": "ErrorItemNotFound", "message": "Not found"}})
        found = queue.pop(0) if len(queue) > 1 else queue[0]
        match found:
            case Exception():
                raise found
            case httpx.Response():
                return found
            case _:
                return found(request)

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)


def exception_texts(error: BaseException) -> list[str]:
    """Everything an exception can show: its formatted traceback and ``str``/``repr`` of every exception chained to
    it - as cause or as context, even a context the traceback suppresses (``from None``)."""
    texts, pending, seen = ["".join(traceback.format_exception(error))], [error], set()
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        texts.extend((str(current), repr(current)))
        pending.extend(link for link in (current.__cause__, current.__context__) if link is not None)
    return texts


def form(request: httpx.Request) -> dict[str, str]:
    return dict(httpx.QueryParams(request.content.decode()))


def host(url: str) -> str | None:
    return urlsplit(url).hostname


@dataclass(frozen=True)
class Credential:
    """A throwaway key and self-signed certificate, made at test time: no key enters the repository."""

    certificate: x509.Certificate
    key: rsa.RSAPrivateKey

    @classmethod
    def generate(cls) -> Credential:
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "knotum-api synthetic test")])
        now = dt.datetime.now(dt.UTC)
        certificate = (
            x509
            .CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(minutes=1))
            .not_valid_after(now + dt.timedelta(days=1))
            .sign(key, hashes.SHA256())
        )
        return cls(certificate, key)

    @property
    def certificate_pem(self) -> str:
        return self.certificate.public_bytes(serialization.Encoding.PEM).decode()

    @property
    def key_pem(self) -> str:
        return self.key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        ).decode()

    @property
    def certificate_setting(self) -> str:
        return base64.b64encode(self.certificate_pem.encode()).decode()

    @property
    def key_setting(self) -> str:
        return base64.b64encode(self.key_pem.encode()).decode()

    @property
    def thumbprint(self) -> str:
        """``x5t#S256``: the SHA-256 of the certificate's DER, base64url without padding."""
        der = self.certificate.public_bytes(serialization.Encoding.DER)
        return base64.urlsafe_b64encode(hashlib.sha256(der).digest()).decode().rstrip("=")
