"""The Graph client: a lesson calendar, read through ``calendarView`` and given ``Abgesagt`` on an event, and a lesson
mailbox - its events, read one by one and given categories, its category list, its change-notification subscription and
its ``calendarView/delta`` - nothing else of Microsoft 365.

A client comes from ``GraphClient.connect``: it takes the app's token (``credential.py``) and confirms its calendar
(``identity.py``); until then it reads no calendar. Without ``mailbox`` it is billing's client: the calendar named
``GRAPH__CALENDAR_NAME`` in ``GRAPH__MAILBOX``. It reads ``calendarView`` and - only on the calendar-scoped path
``CALENDAR_EVENT_TEMPLATE``, which names the confirmed calendar; its ids come from that calendar's ``calendarView`` - an
event's categories (``lesson_event_categories``) and replaces them (``set_lesson_event_categories``); nothing else
(``_require_lesson_calendar``). With ``mailbox`` - the address of a ``calendar.mailbox`` row - it confirms that
mailbox's default calendar and reads no ``GRAPH__MAILBOX``; only such a client reads an event on the mailbox-wide path
(``get_event``), sets its categories (``set_categories``), reads or extends the category list (``master_categories``,
``create_category``), lists, creates, renews or deletes a subscription, or reads the delta (``calendar_delta``). Graph
pages with an absolute ``@odata.nextLink``, which is followed through the same guarded transport and so must stay on the
Graph host; a delta link - followed, returned or stored - must also name this mailbox's ``calendarView/delta``. Times
are asked for in UTC, and only the fields a caller uses (``EVENT_FIELDS``, ``LESSON_EVENT_FIELDS``, ``TAGGING_FIELDS``)
- never a body, attendees or an organizer. The delta cannot select (decision R): its items keep the fields of
``DeltaEvent`` and drop the rest in memory. An object id - an event's, a subscription's - is hostile input: only an id
in ``GRAPH_ID``'s alphabet goes into a path, as exactly one percent-encoded segment (``id_segment``); any other is
refused before anything is sent. A log line and an error name a path by its template (``CALENDAR_VIEW_TEMPLATE``,
``EVENT_TEMPLATE``, ``CALENDAR_EVENT_TEMPLATE``, ``SUBSCRIPTION_TEMPLATE``, ``CALENDAR_DELTA_TEMPLATE``), never the
mailbox, a calendar, event or subscription id, a ``clientState`` or a delta link. A ``410`` or ``syncStateNotFound`` of
a round continued from a stored delta link is ``DeltaExpiredError``: start a new round.

A ``429`` is repeated as its ``Retry-After`` says - by this client, for reads only, at most ``MAX_ATTEMPTS`` times and
never after a wait above ``MAX_RETRY_AFTER_SECONDS``; a ``Retry-After`` that is missing, no whole number of seconds or
above the cap ends the read as ``IntegrationUnavailableError``. Any other error, a ``403`` among them, is never
repeated. One ``connect`` block - the token request, the identity check, and its reads and its writes - ends within
``READ_DEADLINE_SECONDS``: no send starts and no wait is taken without time left, a read still running at the deadline
is cut and ends as ``IntegrationUnavailableError``. A listing longer than ``MAX_PAGES`` is refused, never cut short, and
so is a master's answer that pages its exceptions.

The writes - ``set_categories``, ``set_lesson_event_categories``, ``create_category``, ``create_subscription``,
``renew_subscription`` and ``delete_subscription`` - are sent in ``live`` only; in ``dry_run`` each returns the
``PlannedRequest`` (``GRAPH__MODE``), a subscription's ``clientState`` redacted. A write is never repeated: a ``429``
reaches the caller as ``IntegrationRejectedError`` with its ``retry_after``, and a write that may have arrived - a
transport failure, a ``5xx``, a send cut at the deadline, an answer that cannot be read - is an ``OutcomeUnknownError``.
A write starts only with time left on the block's deadline; without, it is not sent and ends as
``IntegrationUnavailableError``. A subscription's ``clientState`` (decision L) is taken as a ``SecretStr`` and never
returned.
"""

import asyncio
import re
import time
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Self
from urllib.parse import quote, unquote, urlsplit

from knotum_core.logging.redaction import REDACTED
from pydantic import Field, SecretStr, TypeAdapter, ValidationError

from app.core.config import CategoryColor
from app.integrations.config import IntegrationAccount
from app.integrations.errors import (
    IdentityCheckError,
    IntegrationError,
    IntegrationRefusedError,
    IntegrationRejectedError,
    IntegrationUnavailableError,
    OutcomeUnknownError,
    UnexpectedResponseError,
)
from app.integrations.transport import InnerTransport, IntegrationHttp, Params, PlannedRequest, Reply, WriteMethod

from .config import MAILBOX_ADDRESS, GraphSettings, notification_urls
from .credential import TOKEN_PATH_TEMPLATE, TOKENS, AppCredential, TokenCache, app_token, load_credential
from .identity import verify_calendar, verify_default_calendar
from .models import (
    Calendar,
    CalendarEvent,
    DefaultCalendar,
    DeltaEvent,
    DeltaRound,
    GraphModel,
    LessonEventCategories,
    MasterCategory,
    Subscription,
    TaggingEvent,
)

GRAPH_HOST = "graph.microsoft.com"
BASE_URL = f"https://{GRAPH_HOST}/v1.0"
USER_AGENT = "knotum-api"
EVENT_FIELDS = (
    "id",
    "iCalUId",
    "seriesMasterId",
    "type",
    "subject",
    "start",
    "end",
    "originalStart",
    "isAllDay",
    "isCancelled",
    "isOnlineMeeting",
    "onlineMeetingProvider",
    "location",
    "categories",
    "showAs",
    "lastModifiedDateTime",
)
"""The fields of fixture G1, in its order: what the import needs of an event, nothing more."""
CALENDAR_FIELDS = ("id", "name", "owner")
DEFAULT_CALENDAR_FIELDS = ("id", "owner")
TAGGING_FIELDS = (
    "id",
    "type",
    "subject",
    "categories",
    "isOnlineMeeting",
    "onlineMeetingProvider",
    "location",
    "seriesMasterId",
)
"""What the tagging reads of an event (``TaggingEvent``): the rules' inputs and the series master's id."""
LESSON_EVENT_FIELDS = ("categories",)
"""What billing's ``Abgesagt`` job reads of a lesson-calendar event (``LessonEventCategories``): its categories; Graph
adds the ``@odata.etag`` itself."""
EXCEPTION_OCCURRENCES = "exceptionOccurrences"
EXCEPTION_FIELDS = ("id", "categories")
"""What a series master's read asks of each of its exceptions (decision P): nothing else."""
PAGE_SIZE = 100
MAX_PAGES = 100
"""A listing longer than this many pages is refused rather than read without end."""
MAX_ATTEMPTS = 3
"""A throttled read is sent at most this often."""
MAX_RETRY_AFTER_SECONDS = 30
READ_DEADLINE_SECONDS = 120
"""One read - token, identity check and every page - ends within this many seconds, throttling waits included."""
CALENDARS_TEMPLATE = "/users/{mailbox}/calendars"
CALENDAR_VIEW_TEMPLATE = "/users/{mailbox}/calendars/{calendar_id}/calendarView"
DEFAULT_CALENDAR_TEMPLATE = "/users/{mailbox}/calendar"
EVENT_TEMPLATE = "/users/{mailbox}/events/{event_id}"
CALENDAR_EVENT_TEMPLATE = "/users/{mailbox}/calendars/{calendar_id}/events/{event_id}"
SUBSCRIPTIONS_TEMPLATE = "/subscriptions"
SUBSCRIPTION_TEMPLATE = "/subscriptions/{subscription_id}"
MASTER_CATEGORIES_TEMPLATE = "/users/{mailbox}/outlook/masterCategories"
CALENDAR_DELTA_TEMPLATE = "/users/{mailbox}/calendarView/delta"
GRAPH_ID = re.compile(r"[A-Za-z0-9+/=_-]{1,512}", re.ASCII)
"""The alphabet of a Graph object id this client sends: base64 with ``-`` and ``_``, at most 512 characters. An
assumption about Graph's ids that the maintainer's probe confirms; outside it, no dot, percent sign or control
character - nothing httpx or Graph could read as another path - reaches a request."""
_DOT_SEGMENTS = frozenset({".", ".."})
SUBSCRIPTION_CHANGES = "created,updated"
"""The changes a subscription asks for (decision A); a deletion needs no category."""
MAX_CLIENT_STATE_LENGTH = 128
"""Graph's limit for a subscription's ``clientState``."""
DELTA_HEADERS = {"Prefer": f"odata.maxpagesize={PAGE_SIZE}"}
"""Sent with every request of a delta round, as the documentation repeats it. It replaces the client's
``outlook.timezone`` preference for these reads only: the delta answers in UTC without it, and the sync reads no
time."""
SYNC_STATE_NOT_FOUND = "syncStateNotFound"
"""Graph's error code for a delta token it no longer knows, compared casefolded."""
MAX_DELTA_LINK_LENGTH = 8192
"""A delta link longer than this is refused before it is parsed."""
_LINK_CHARACTERS = re.compile(r"[!-~]+")
"""What a delta link may hold: printable ASCII without a space - what httpx sends as it is."""
_DELTA_PATH = re.compile(
    r"/v1\.0/(?i:users(?:/(?P<segment>[^/]+)|\((?P<key>[^/]*)\))/calendarView/(?:microsoft\.graph\.)?delta(?:\(\))?)"
)
"""The raw path of a delta link: after the exact ``/v1.0/``, a user's ``calendarView/delta``, in any letter case, the
user spelled as a path segment or as a key (``users('...')``), the function name with or without its namespace and
``()``."""
_ENCODED_SEPARATORS = ("%2f", "%5c", "%25")
"""A ``/`` or ``\\`` percent-encoded in the user part, or an encoded ``%`` that could hide one: Graph could read it as
another path."""
_LINK_REFUSED = f"graph GET {CALENDAR_DELTA_TEMPLATE}: a delta link must name this mailbox's calendarView/delta"

_SECONDS = re.compile(r"[0-9]+")
"""``Retry-After`` as delta-seconds; Graph sends no HTTP date, and one is not honoured."""

type Sleep = Callable[[float], Awaitable[None]]
type Clock = Callable[[], float]


class DeltaExpiredError(IntegrationError):
    """Graph no longer knows the round a delta link continues - a ``410`` or ``syncStateNotFound``: start a new
    round (decision Q). The only error of this package that is not one of ``app/integrations/errors.py``."""


@dataclass(frozen=True, slots=True)
class _Deadline:
    """The end of one ``connect`` block - its reads and its writes - on a monotonic clock."""

    at: float
    clock: Clock

    @classmethod
    def start(cls, clock: Clock) -> _Deadline:
        return cls(clock() + READ_DEADLINE_SECONDS, clock)

    def left(self) -> float:
        return self.at - self.clock()

    def passed(self, where: str) -> IntegrationUnavailableError:
        return IntegrationUnavailableError(f"graph {where}: the read passed its deadline of {READ_DEADLINE_SECONDS} s")

    def unsent(self, where: str) -> IntegrationUnavailableError:
        return IntegrationUnavailableError(
            f"graph {where} was not sent: the block passed its deadline of {READ_DEADLINE_SECONDS} s"
        )

    async def run[T](self, send: Callable[[], Awaitable[T]], where: str) -> T:
        """Start ``send`` only with time left, and cut it at the deadline."""
        if (left := self.left()) > 0:
            try:
                async with asyncio.timeout(left) as scope:
                    return await send()
            except TimeoutError:
                if not scope.expired():
                    raise
        raise self.passed(where) from None

    async def run_write[T](self, send: Callable[[], Awaitable[T]], where: str) -> T:
        """As ``run``, but a write without time left is not sent, and one cut at the deadline may have arrived: its
        outcome is unknown."""
        if (left := self.left()) <= 0:
            raise self.unsent(where)
        try:
            async with asyncio.timeout(left) as scope:
                return await send()
        except TimeoutError:
            if not scope.expired():
                raise
        raise OutcomeUnknownError(f"graph {where} was cut at the deadline; its outcome is unknown") from None


class GraphClient:
    """Billing's lesson calendar, or a lesson mailbox row - its events, category list, subscription and delta. Built by
    ``connect``: a client whose calendar is not confirmed reads none (``IdentityCheckError``). Billing's client reaches
    ``calendar_view`` and, on its calendar's own event path, an event's categories (``_require_lesson_calendar``); only
    a client for a mailbox row reaches the rest (``_require_mailbox_row``)."""

    def __init__(
        self,
        http: IntegrationHttp,
        *,
        mailbox: str,
        sleep: Sleep = asyncio.sleep,
        deadline: _Deadline | None = None,
        notification_base_url: str | None = None,
    ) -> None:
        self._http = http
        self._mailbox = mailbox
        self._notification_base_url = notification_base_url
        self._user_path = f"/users/{quote(mailbox, safe='@')}"
        self._sleep = sleep
        self._deadline = deadline or _Deadline.start(time.monotonic)
        self._calendar_id: str | None = None
        self._default_confirmed = False

    def __repr__(self) -> str:
        return f"GraphClient(confirmed={self._calendar_id is not None})"

    @classmethod
    @asynccontextmanager
    async def connect(
        cls,
        settings: GraphSettings,
        *,
        mailbox: str | None = None,
        transport: InnerTransport | None = None,
        tokens: TokenCache = TOKENS,
        sleep: Sleep = asyncio.sleep,
        clock: Clock = time.monotonic,
    ) -> AsyncGenerator[Self]:
        """A client whose calendar passed the identity check (fail closed: ``IdentityCheckError``), for one block:
        its deadline starts here. Without ``mailbox``, the calendar named ``GRAPH__CALENDAR_NAME`` in
        ``GRAPH__MAILBOX``; with it, that mailbox's default calendar (decision T)."""
        deadline = _Deadline.start(clock)
        credential = _credential(settings)
        address, calendar_name = _target(settings, mailbox)
        token = await deadline.run(
            lambda: app_token(credential, mode=settings.mode, tokens=tokens, transport=transport),
            f"POST {TOKEN_PATH_TEMPLATE}",
        )
        http = IntegrationHttp(
            name="graph",
            base_url=BASE_URL,
            allowed_hosts=frozenset({GRAPH_HOST}),
            headers={"Accept": "application/json", "User-Agent": USER_AGENT, "Prefer": 'outlook.timezone="UTC"'},
            credentials={"Authorization": f"Bearer {token.get_secret_value()}"},
            mode=settings.mode,
            account=IntegrationAccount.LIVE,
            error_message=graph_error,
            transport=transport,
        )
        async with http:
            client = cls(
                http,
                mailbox=address,
                sleep=sleep,
                deadline=deadline,
                notification_base_url=settings.notification_base_url,
            )
            if calendar_name is None:
                client._calendar_id = await verify_default_calendar(client._default_calendar, mailbox=address)
                client._default_confirmed = True
            else:
                client._calendar_id = await verify_calendar(client._calendars, mailbox=address, name=calendar_name)
            yield client

    async def calendar_view(self, start: datetime, end: datetime) -> list[CalendarEvent]:
        """Every occurrence in the lesson calendar from ``start`` to ``end``, series expanded, read to the last page."""
        if self._calendar_id is None:
            raise IdentityCheckError("the lesson calendar is not confirmed: a client comes from GraphClient.connect")
        if start.tzinfo is None or end.tzinfo is None or start >= end:
            raise ValueError("calendar_view takes an aware start before an aware end")
        params = {
            "startDateTime": _instant(start),
            "endDateTime": _instant(end),
            "$select": ",".join(EVENT_FIELDS),
            "$top": PAGE_SIZE,
        }
        path = f"{self._user_path}/calendars/{quote(self._calendar_id, safe='')}/calendarView"
        items = await self._read_all(path, params, CALENDAR_VIEW_TEMPLATE)
        return [_validated(CalendarEvent, item, CALENDAR_VIEW_TEMPLATE) for item in items]

    async def get_event(self, event_id: str, *, with_exceptions: bool = False) -> TaggingEvent | None:
        """The event with only ``TAGGING_FIELDS``, or ``None`` if Graph answers ``404`` (it is gone). With
        ``with_exceptions`` - for a series master - its exceptions too, each with ``EXCEPTION_FIELDS`` only; an
        answer that pages them is refused, never cut short."""
        path = f"{self._user_path}/events/{self._event_segment(event_id)}"
        params = {"$select": ",".join(TAGGING_FIELDS)}
        if with_exceptions:
            params["$expand"] = f"{EXCEPTION_OCCURRENCES}($select={','.join(EXCEPTION_FIELDS)})"
        try:
            reply = await self._read(path, params, EVENT_TEMPLATE)
        except IntegrationRejectedError as exc:
            if exc.status == 404:
                return None
            raise
        data = _json(reply, EVENT_TEMPLATE)
        if isinstance(data, dict) and f"{EXCEPTION_OCCURRENCES}@odata.nextLink" in data:
            raise UnexpectedResponseError(f"graph GET {EVENT_TEMPLATE}: the {EXCEPTION_OCCURRENCES} are paged")
        event = _validated(TaggingEvent, data, EVENT_TEMPLATE)
        if with_exceptions and event.exception_occurrences is None:
            raise UnexpectedResponseError(
                f"graph GET {EVENT_TEMPLATE}: unexpected response at ['{EXCEPTION_OCCURRENCES}']"
            )
        return event

    async def set_categories(self, event_id: str, categories: Sequence[str]) -> PlannedRequest | None:
        """Replace the event's category list with ``categories``, sending nothing else: the ``PATCH`` replaces the
        whole list, so the caller passes the whole list. In ``dry_run`` return the planned request instead. Sent
        once: never repeated by this client, whatever the answer."""
        if isinstance(categories, str) or not categories:
            raise ValueError(
                "set_categories takes a sequence of at least one category: it never clears the list; "
                "the caller passes the whole list"
            )
        path = f"{self._user_path}/events/{self._event_segment(event_id)}"
        body = {"categories": list(categories)}
        sent = await self._deadline.run_write(
            lambda: self._http.write("PATCH", path, json=body, template=EVENT_TEMPLATE), f"PATCH {EVENT_TEMPLATE}"
        )
        return sent if isinstance(sent, PlannedRequest) else None

    async def lesson_event_categories(self, event_id: str) -> LessonEventCategories | None:
        """The categories and ``@odata.etag`` of an event of billing's lesson calendar - asked for with
        ``LESSON_EVENT_FIELDS`` only, on the confirmed calendar's own path - or ``None`` if Graph answers ``404`` (it is
        gone). An answer without ``categories`` is refused, never read as none."""
        path = self._lesson_event_path(event_id)
        try:
            reply = await self._read(path, {"$select": ",".join(LESSON_EVENT_FIELDS)}, CALENDAR_EVENT_TEMPLATE)
        except IntegrationRejectedError as exc:
            if exc.status == 404:
                return None
            raise
        return _validated(LessonEventCategories, _json(reply, CALENDAR_EVENT_TEMPLATE), CALENDAR_EVENT_TEMPLATE)

    async def set_lesson_event_categories(
        self, event_id: str, categories: Sequence[str], *, etag: str | None = None
    ) -> PlannedRequest | None:
        """Replace the category list of an event of billing's lesson calendar with ``categories``, sending nothing
        else, on the confirmed calendar's own path: the ``PATCH`` replaces the whole list, so the caller passes the
        whole list it read. In ``dry_run`` return the planned request instead. Sent once, as ``set_categories``.

        ``etag`` is the read's ``@odata.etag``, for an ``If-Match`` once calendar-categories' SP-2 showed that Graph
        honours it; until then none is sent, and one passed is refused before anything is sent."""
        if isinstance(categories, str) or not categories:
            raise ValueError(
                "set_lesson_event_categories takes a sequence of at least one category: it never clears the list"
            )
        if etag is not None:
            raise ValueError("If-Match is not sent until calendar-categories' SP-2 showed that Graph honours it")
        path = self._lesson_event_path(event_id)
        sent = await self._write("PATCH", path, CALENDAR_EVENT_TEMPLATE, {"categories": list(categories)})
        return sent if isinstance(sent, PlannedRequest) else None

    async def list_subscriptions(self) -> list[Subscription]:
        """Every subscription of this app, read to the last page - of every mailbox, not only this client's: Graph
        lists them by app. Each keeps its id, resource, ``notificationUrl`` and expiry, nothing else."""
        self._require_mailbox_row()
        items = await self._read_all("/subscriptions", {}, SUBSCRIPTIONS_TEMPLATE)
        return [_validated(Subscription, item, SUBSCRIPTIONS_TEMPLATE) for item in items]

    async def create_subscription(self, client_state: SecretStr, expires_at: datetime) -> Subscription | PlannedRequest:
        """Subscribe to the creation and change of this mailbox's events until ``expires_at``, with both notification
        URLs of ``GRAPH__NOTIFICATION_BASE_URL``; return the subscription Graph created - or, in ``dry_run``, the
        planned request with its ``clientState`` redacted. Refused before anything is sent without the setting.
        Sent once: a ``429`` is raised with its ``Retry-After``, a write that may have arrived is an
        ``OutcomeUnknownError`` - look for it with ``list_subscriptions``."""
        self._require_mailbox_row()
        if self._notification_base_url is None:
            raise IntegrationRefusedError("GRAPH__NOTIFICATION_BASE_URL is not set: no subscription is created")
        secret = client_state.get_secret_value()
        if not 0 < len(secret) <= MAX_CLIENT_STATE_LENGTH:
            raise ValueError(f"a clientState holds 1 to {MAX_CLIENT_STATE_LENGTH} characters")
        notification_url, lifecycle_url = notification_urls(self._notification_base_url)
        body = {
            "changeType": SUBSCRIPTION_CHANGES,
            "notificationUrl": notification_url,
            "lifecycleNotificationUrl": lifecycle_url,
            "resource": f"users/{self._mailbox}/events",
            "expirationDateTime": _instant(_aware(expires_at, "create_subscription")),
            "clientState": secret,
        }
        sent = await self._write("POST", "/subscriptions", SUBSCRIPTIONS_TEMPLATE, body)
        if isinstance(sent, PlannedRequest):
            return replace(sent, body={**body, "clientState": REDACTED})
        return _written(Subscription, sent, f"POST {SUBSCRIPTIONS_TEMPLATE}")

    async def renew_subscription(
        self, subscription_id: str, expires_at: datetime
    ) -> Subscription | PlannedRequest | None:
        """Move the subscription's expiry to ``expires_at``, sending nothing else; return the subscription as Graph
        answered it, the planned request in ``dry_run`` - or ``None`` if Graph answers ``404``: the subscription is
        gone, and only a new one helps. Sent once, as ``create_subscription``."""
        path = self._subscription_path(subscription_id)
        body = {"expirationDateTime": _instant(_aware(expires_at, "renew_subscription"))}
        try:
            sent = await self._write("PATCH", path, SUBSCRIPTION_TEMPLATE, body)
        except IntegrationRejectedError as exc:
            if exc.status == 404:
                return None
            raise
        if isinstance(sent, PlannedRequest):
            return sent
        return _written(Subscription, sent, f"PATCH {SUBSCRIPTION_TEMPLATE}")

    async def delete_subscription(self, subscription_id: str) -> PlannedRequest | None:
        """Delete the subscription; ``None`` once it is gone - deleted now, or already (``404``) - or the planned
        request in ``dry_run``. Sent once, as ``create_subscription``."""
        path = self._subscription_path(subscription_id)
        try:
            sent = await self._write("DELETE", path, SUBSCRIPTION_TEMPLATE)
        except IntegrationRejectedError as exc:
            if exc.status == 404:
                return None
            raise
        return sent if isinstance(sent, PlannedRequest) else None

    async def master_categories(self) -> list[MasterCategory]:
        """The mailbox's category list, each entry's name and colour."""
        self._require_mailbox_row()
        path = f"{self._user_path}/outlook/masterCategories"
        items = await self._read_all(path, {}, MASTER_CATEGORIES_TEMPLATE)
        return [_validated(MasterCategory, item, MASTER_CATEGORIES_TEMPLATE) for item in items]

    async def create_category(self, name: str, color: str) -> PlannedRequest | None:
        """Add a category with ``color`` (``none`` or ``preset0`` to ``preset24``) to the mailbox's list, sending only
        its name and colour; in ``dry_run`` return the planned request instead. Sent once, as ``set_categories``."""
        self._require_mailbox_row()
        if not name.strip():
            raise ValueError("a category has a name")
        try:
            color = _CATEGORY_COLOR.validate_python(color)
        except ValidationError:
            raise ValueError("a category's colour is none or preset0 to preset24") from None
        path = f"{self._user_path}/outlook/masterCategories"
        sent = await self._write("POST", path, MASTER_CATEGORIES_TEMPLATE, {"displayName": name, "color": color})
        return sent if isinstance(sent, PlannedRequest) else None

    async def calendar_delta(
        self, *, start: datetime | None = None, end: datetime | None = None, delta_link: str | None = None
    ) -> DeltaRound:
        """Read a round of the default calendar's ``calendarView/delta`` to its end (decisions Q and R): a new round
        from ``start`` to ``end``, or the next round from a stored ``delta_link`` - one or the other.

        Every ``@odata.nextLink`` is followed, at most ``MAX_PAGES`` pages; an item marked ``@removed`` is skipped,
        and every other one keeps only the fields of ``DeltaEvent``. A round that ends without an
        ``@odata.deltaLink`` is an ``UnexpectedResponseError``. A round continued from ``delta_link`` that Graph no
        longer knows - a ``410`` or ``syncStateNotFound`` - is a ``DeltaExpiredError``; a new round lets the error
        through as it is. A link is read only as a ``calendarView/delta`` of this mailbox on the Graph host
        (``_delta_link``): a stored one that is not is refused (``IntegrationRefusedError``), one Graph names is an
        ``UnexpectedResponseError``.
        """
        self._require_mailbox_row()
        url: str
        params: Params | None
        if delta_link is not None:
            if start is not None or end is not None:
                raise ValueError("calendar_delta takes a window or a delta link, not both")
            url, params = _delta_link(delta_link, mailbox=self._mailbox, refused=IntegrationRefusedError), None
        else:
            if start is None or end is None or start.tzinfo is None or end.tzinfo is None or start >= end:
                raise ValueError("calendar_delta takes an aware start before an aware end, or a delta link")
            url = f"{self._user_path}/calendarView/delta"
            params = {"startDateTime": _instant(start), "endDateTime": _instant(end)}
        events: list[DeltaEvent] = []
        try:
            for _ in range(MAX_PAGES):
                reply = await self._read(url, params, CALENDAR_DELTA_TEMPLATE, headers=DELTA_HEADERS)
                page = _validated(_DeltaPage, _json(reply, CALENDAR_DELTA_TEMPLATE), CALENDAR_DELTA_TEMPLATE)
                events.extend(
                    _validated(DeltaEvent, item, CALENDAR_DELTA_TEMPLATE) for item in page.value if not _removed(item)
                )
                if page.next_link is not None:
                    url, params = self._graph_link(page.next_link), None
                    continue
                if page.delta_link is None:
                    raise UnexpectedResponseError(
                        f"graph GET {CALENDAR_DELTA_TEMPLATE}: the round ended without an @odata.deltaLink"
                    )
                return DeltaRound(tuple(events), self._graph_link(page.delta_link))
        except IntegrationError as exc:
            if delta_link is not None and _round_gone(exc):
                raise DeltaExpiredError(
                    f"graph GET {CALENDAR_DELTA_TEMPLATE}: the delta round is gone; start a new one", status=exc.status
                ) from None
            raise
        raise UnexpectedResponseError(f"graph GET {CALENDAR_DELTA_TEMPLATE}: more than {MAX_PAGES} pages")

    def _graph_link(self, link: str) -> str:
        """A link Graph named - ``@odata.nextLink`` or ``@odata.deltaLink`` - checked as a stored one is."""
        return _delta_link(link, mailbox=self._mailbox, refused=UnexpectedResponseError)

    def _require_mailbox_row(self) -> None:
        """Refuse a client not confirmed by decision T: only a client for a mailbox row reaches an event, a
        subscription, the category list or the delta."""
        if not self._default_confirmed:
            raise IdentityCheckError(
                "the mailbox's default calendar is not confirmed: an event, a subscription, the category list and the "
                "delta are reached only through GraphClient.connect with a mailbox"
            )

    def _require_lesson_calendar(self) -> str:
        """Refuse any client but billing's, confirmed for ``GRAPH__MAILBOX`` and ``GRAPH__CALENDAR_NAME``; return its
        calendar's id. A mailbox row's client keeps its own methods and ``_require_mailbox_row``."""
        if self._calendar_id is None or self._default_confirmed:
            raise IdentityCheckError(
                "billing's lesson calendar is not confirmed: its events are reached only through GraphClient.connect "
                "without a mailbox"
            )
        return self._calendar_id

    def _lesson_event_path(self, event_id: str) -> str:
        """The event's path in billing's confirmed lesson calendar (``CALENDAR_EVENT_TEMPLATE``), its id one path
        segment; refused for any other client and for an id outside ``GRAPH_ID``."""
        calendar_id = self._require_lesson_calendar()
        segment = id_segment(event_id, CALENDAR_EVENT_TEMPLATE)
        return f"{self._user_path}/calendars/{quote(calendar_id, safe='')}/events/{segment}"

    def _event_segment(self, event_id: str) -> str:
        """The event id as one path segment; refused for a client not confirmed by decision T and for an id outside
        ``GRAPH_ID``."""
        self._require_mailbox_row()
        return id_segment(event_id, EVENT_TEMPLATE)

    def _subscription_path(self, subscription_id: str) -> str:
        """The subscription's path, its id one path segment; refused for a client not confirmed by decision T and
        for an id outside ``GRAPH_ID``."""
        self._require_mailbox_row()
        return f"/subscriptions/{id_segment(subscription_id, SUBSCRIPTION_TEMPLATE)}"

    async def _write(
        self, method: WriteMethod, path: str, template: str, body: object = None
    ) -> Reply | PlannedRequest:
        """One write within the block's deadline, never repeated; in ``dry_run`` the planned request."""
        return await self._deadline.run_write(
            lambda: self._http.write(method, path, json=body, template=template), f"{method} {template}"
        )

    async def _default_calendar(self) -> DefaultCalendar:
        """The mailbox's default calendar with its owner: the identity read of a client for a mailbox row."""
        params = {"$select": ",".join(DEFAULT_CALENDAR_FIELDS)}
        reply = await self._read(f"{self._user_path}/calendar", params, DEFAULT_CALENDAR_TEMPLATE)
        return _validated(DefaultCalendar, _json(reply, DEFAULT_CALENDAR_TEMPLATE), DEFAULT_CALENDAR_TEMPLATE)

    async def _calendars(self) -> list[Calendar]:
        """The mailbox's calendars with their owners: the identity read."""
        params = {"$select": ",".join(CALENDAR_FIELDS)}
        items = await self._read_all(f"{self._user_path}/calendars", params, CALENDARS_TEMPLATE)
        return [_validated(Calendar, item, CALENDARS_TEMPLATE) for item in items]

    async def _read_all(self, path: str, params: Params, template: str) -> list[object]:
        """Every page of a listing, by ``@odata.nextLink``, which carries the parameters of every later page."""
        items: list[object] = []
        url, page_params = path, params
        for _ in range(MAX_PAGES):
            page = _validated(_Page, _json(await self._read(url, page_params, template), template), template)
            items.extend(page.value)
            if page.next_link is None:
                return items
            url, page_params = page.next_link, None
        raise UnexpectedResponseError(f"graph GET {template}: more than {MAX_PAGES} pages")

    async def _read(
        self, url: str, params: Params | None, template: str, *, headers: Mapping[str, str] | None = None
    ) -> Reply:
        """One read; a ``429`` is repeated as its ``Retry-After`` says, within ``MAX_ATTEMPTS``, the cap and the
        read's deadline."""
        where = f"GET {template}"
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                return await self._deadline.run(
                    lambda: self._http.read(url, params=params, template=template, headers=headers), where
                )
            except IntegrationRejectedError as exc:
                if exc.status != 429:
                    raise
                delay = _retry_after(exc.retry_after)
                if delay is None or attempt == MAX_ATTEMPTS:
                    raise IntegrationUnavailableError(
                        f"graph GET {template} was throttled ({attempt} of {MAX_ATTEMPTS} attempts)", status=429
                    ) from None
                if delay >= self._deadline.left():
                    raise self._deadline.passed(where) from None
                await self._sleep(delay)
        raise AssertionError("unreachable")


class _Page(GraphModel):
    value: list[object]
    next_link: str | None = Field(default=None, alias="@odata.nextLink")


class _DeltaPage(_Page):
    delta_link: str | None = Field(default=None, alias="@odata.deltaLink", repr=False)


_CATEGORY_COLOR: TypeAdapter[str] = TypeAdapter(CategoryColor)


def _removed(item: object) -> bool:
    """Whether a delta item is a removal: it carries only an id, and nothing is left to tag."""
    return isinstance(item, dict) and "@removed" in item


def _round_gone(error: IntegrationError) -> bool:
    """Whether Graph no longer knows the round: a ``410``, or ``syncStateNotFound`` with any status."""
    return error.status == 410 or (error.remote_message or "").casefold() == SYNC_STATE_NOT_FOUND.casefold()


def _delta_link(link: str, *, mailbox: str, refused: type[IntegrationError]) -> str:
    """A delta link - stored by a caller or named by Graph - as it may be read: printable ASCII as httpx sends it,
    https on the Graph host, its path a user's ``calendarView/delta`` - and, where the user part names an address,
    ``mailbox``'s. Hostile until checked: a link that is not is ``refused``, and the refusal repeats nothing of it, as
    it holds a state token and the mailbox. The transport's guard checks the host again when the link is sent."""
    if len(link) <= MAX_DELTA_LINK_LENGTH and _LINK_CHARACTERS.fullmatch(link) and "\\" not in link:
        try:
            parts = urlsplit(link)
        except ValueError:  # a bracket that opens no IPv6 literal
            raise refused(_LINK_REFUSED) from None
        path = _DELTA_PATH.fullmatch(parts.path)
        if (
            path is not None
            and parts.scheme == "https"
            and parts.netloc == GRAPH_HOST
            and not parts.fragment
            and not any(unquote(segment) in _DOT_SEGMENTS for segment in parts.path.split("/")[1:])
            and _names_mailbox(path["segment"] or path["key"] or "", mailbox)
        ):
            return link
    raise refused(_LINK_REFUSED)


def _names_mailbox(user: str, mailbox: str) -> bool:
    """Whether a link's user part may stand for ``mailbox``: without an encoded separator (``_ENCODED_SEPARATORS``),
    and - if it holds an address, percent-decoded and unquoted - that address, casefolded. A user part without ``@``
    (an object id) is Graph's spelling and passes."""
    if any(separator in user.casefold() for separator in _ENCODED_SEPARATORS):
        return False
    decoded = unquote(user)
    if decoded.startswith("'") and decoded.endswith("'") and len(decoded) >= 2:
        decoded = decoded[1:-1]
    return "@" not in decoded or decoded.casefold() == mailbox.casefold()


def _aware(moment: datetime, where: str) -> datetime:
    if moment.tzinfo is None:
        raise ValueError(f"{where} takes an aware time")
    return moment


def _target(settings: GraphSettings, mailbox: str | None) -> tuple[str, str | None]:
    """The mailbox to confirm, and the name of the calendar to confirm in it - ``None`` for a mailbox row, whose
    default calendar is confirmed; refused before anything is sent if neither can be."""
    if mailbox is not None:
        if not MAILBOX_ADDRESS.fullmatch(mailbox):
            raise IdentityCheckError("the mailbox is not one e-mail address: it cannot be confirmed")
        return mailbox, None
    if settings.mailbox is None or settings.calendar_name is None:
        raise IdentityCheckError("GRAPH__MAILBOX or GRAPH__CALENDAR_NAME is not set: no calendar can be confirmed")
    return settings.mailbox, settings.calendar_name


def _credential(settings: GraphSettings) -> AppCredential:
    """The app's credential from the settings; refused before anything is sent if a part is not set."""
    tenant, client, certificate, key = (
        settings.tenant_id,
        settings.client_id,
        settings.certificate_pem,
        settings.private_key_pem,
    )
    if tenant is None or client is None or certificate is None or key is None:
        parts = {"TENANT_ID": tenant, "CLIENT_ID": client, "CERTIFICATE_PEM": certificate, "PRIVATE_KEY_PEM": key}
        missing = ", ".join(f"GRAPH__{name}" for name, value in parts.items() if value is None)
        raise IntegrationRefusedError(f"not set: {missing}")
    return load_credential(
        tenant_id=str(tenant), client_id=str(client), certificate_pem=certificate, private_key_pem=key
    )


def id_segment(value: str, template: str) -> str:
    """A Graph object id as exactly one percent-encoded path segment. An id outside ``GRAPH_ID`` is refused before
    anything is sent (``IntegrationRefusedError``), and the refusal names ``template``, never a part of the id."""
    if not GRAPH_ID.fullmatch(value):
        raise IntegrationRefusedError(f"graph {template}: the id is not a Graph id; nothing was sent")
    return quote(value, safe="")


def _instant(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _retry_after(value: str | None) -> int | None:
    """The wait a ``429`` asks for, in whole seconds - ``None`` if it gives none this client honours."""
    if value is None or not _SECONDS.fullmatch(value.strip()):
        return None
    seconds = int(value)
    return seconds if seconds <= MAX_RETRY_AFTER_SECONDS else None


def graph_error(reply: Reply) -> str | None:
    """Graph's error code - never its message, which may name a mailbox."""
    try:
        body = reply.json()
    except ValueError:
        return None
    match body:
        case {"error": {"code": str(code)}}:
            return code
    return None


def _json(reply: Reply, template: str) -> object:
    try:
        return reply.json()
    except ValueError, RecursionError:  # a body nested too deep for the parser
        raise UnexpectedResponseError(f"graph GET {template}: the response is not JSON") from None


def _written[M: GraphModel](model: type[M], reply: Reply, where: str) -> M:
    """A write's answer; a write that went through but whose answer cannot be read has an unknown outcome."""
    try:
        return _validated(model, _json(reply, where), where)
    except UnexpectedResponseError:
        raise OutcomeUnknownError(
            f"graph {where}: the write went through, but its answer cannot be read; its outcome is unknown",
            status=reply.status,
        ) from None


def _validated[M: GraphModel](model: type[M], data: object, template: str) -> M:
    """Validate a response; the error names the fields, never their values, which may be a name or a title."""
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        fields = sorted({".".join(map(str, error["loc"])) for error in exc.errors()})
        raise UnexpectedResponseError(f"graph GET {template}: unexpected response at {fields}") from None
