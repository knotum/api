"""Shared pieces of the ``calendar.ensure_mailbox`` and ``calendar.renew_subscription`` tests: Graph's subscriptions
of the app as ``FakeGraph`` keeps them (``Subscriptions``), a mailbox row in any state committed for the handlers' own
sessions, the jobs' context with ``GRAPH__NOTIFICATION_BASE_URL`` set, and the requests the fake saw, by name. Every
value is synthetic and easy to find in a log line or an error.
"""

import dataclasses
import hashlib
import json
import uuid
from datetime import datetime
from functools import partial
from typing import Any

import httpx
from sqlalchemy import func, select

from app.core.db import Database
from app.core.db.models import Job, JobStatus, Mailbox
from app.integrations.graph.credential import TokenCache
from app.services.calendar import jobs
from app.services.calendar.subscriptions import ensure_mailbox, renew_subscription
from app.services.jobs.handler import Handler, JobContext
from tests.integrations.graph.fake_graph import (
    DEFAULT_CALENDAR_PATH,
    LOGIN_HOST,
    MASTER_CATEGORIES_PATH,
    NOTIFICATION_BASE_URL,
    ROW_MAILBOX,
    SUBSCRIPTIONS_PATH,
    FakeGraph,
    collection,
    graph_subscription,
)

NOTIFICATION_URL = f"{NOTIFICATION_BASE_URL}/graph/notifications"
LIFECYCLE_URL = f"{NOTIFICATION_BASE_URL}/graph/lifecycle"
RESOURCE = f"users/{ROW_MAILBOX}/events"
OTHER_MAILBOX = "synthetic-other-row@example.org"
OTHER_RESOURCE = f"users/{OTHER_MAILBOX}/events"
OWN_ID = "synthetic-own-subscription-0a1"
ORPHAN_ID = "synthetic-orphan-subscription-0b2"
FOREIGN_URLS = {
    "another-host": "https://elsewhere.example.org/graph/notifications",
    "look-alike-host": "https://knotum.example.org.example.org/graph/notifications",
    "another-path": f"{NOTIFICATION_BASE_URL}/graph/lifecycle",
    "longer-path": f"{NOTIFICATION_URL}/synthetic",
}
"""Subscriptions on the mailbox's resource that are not this deployment's: each starts like it, or nearly."""
CATEGORIES = [
    {"displayName": "Discord", "color": "preset4"},
    {"displayName": "Teams", "color": "preset8"},
    {"displayName": "Telefon", "color": "preset7"},
    {"displayName": "Abgesagt", "color": "preset12"},
]
"""The mailbox's category list holding every configured category."""

# The requests of a job, by name (`requests`).
TOKEN, IDENTITY, CATEGORY_LIST, LIST, CREATE = "token", "identity", "categories", "list", "create"
CONNECT = [TOKEN, IDENTITY]


def digest(client_state: str) -> bytes:
    return hashlib.sha256(client_state.encode()).digest()


class Subscriptions:
    """The app's subscriptions as Graph keeps them, behind ``FakeGraph``'s routes: the listing shows them all, a create
    adds one (``synthetic-created-<n>``) and remembers its ``clientState``, a renewal moves the expiry to the one
    asked for, a delete removes one; a renewal or a delete of an unknown id is Graph's ``404``."""

    def __init__(self, fake: FakeGraph) -> None:
        self.fake = fake
        self.items: dict[str, dict[str, Any]] = {}
        self.client_states: list[str] = []
        fake.on("GET", SUBSCRIPTIONS_PATH, self.list)
        fake.on("POST", SUBSCRIPTIONS_PATH, self.create)

    def add(
        self,
        subscription_id: str,
        *,
        resource: str = RESOURCE,
        notification_url: str = NOTIFICATION_URL,
        expires: str = "2026-12-01T12:00:00Z",
    ) -> None:
        self.items[subscription_id] = {
            "id": subscription_id,
            "resource": resource,
            "notificationUrl": notification_url,
            "expirationDateTime": expires,
            "changeType": "created,updated",
        }
        self._route(subscription_id)

    def _route(self, subscription_id: str) -> None:
        path = f"{SUBSCRIPTIONS_PATH}/{subscription_id}"
        self.fake.on("PATCH", path, self.renew)
        self.fake.on("DELETE", path, self.delete)

    def list(self, request: httpx.Request) -> httpx.Response:
        return collection(list(self.items.values()))

    def create(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.client_states.append(body["clientState"])
        subscription_id = f"synthetic-created-{len(self.client_states)}"
        self.add(
            subscription_id,
            resource=body["resource"],
            notification_url=body["notificationUrl"],
            expires=body["expirationDateTime"],
        )
        answer = graph_subscription(
            id=subscription_id,
            resource=body["resource"],
            notificationUrl=body["notificationUrl"],
            lifecycleNotificationUrl=body["lifecycleNotificationUrl"],
            expirationDateTime=body["expirationDateTime"],
            clientState=body["clientState"],
        )
        return httpx.Response(201, json=answer)

    def renew(self, request: httpx.Request) -> httpx.Response:
        subscription_id = request.url.path.rsplit("/", 1)[1]
        if subscription_id not in self.items:
            return httpx.Response(404, json={"error": {"code": "ResourceNotFound", "message": subscription_id}})
        self.items[subscription_id]["expirationDateTime"] = json.loads(request.content)["expirationDateTime"]
        return httpx.Response(200, json=graph_subscription(**self.items[subscription_id]))

    def delete(self, request: httpx.Request) -> httpx.Response:
        subscription_id = request.url.path.rsplit("/", 1)[1]
        if self.items.pop(subscription_id, None) is None:
            return httpx.Response(404, json={"error": {"code": "ResourceNotFound", "message": subscription_id}})
        return httpx.Response(204)


def with_base(context: JobContext, base: str | None = NOTIFICATION_BASE_URL) -> JobContext:
    """The context with ``GRAPH__NOTIFICATION_BASE_URL`` set to ``base`` (canonical, as the setting stores it)."""
    graph = context.settings.graph.model_copy(update={"notification_base_url": base})
    return dataclasses.replace(context, settings=context.settings.model_copy(update={"graph": graph}))


def seams(fake: FakeGraph, tokens: TokenCache | None = None, **more: Any) -> dict[str, Any]:
    return {"transport": fake.transport, "tokens": tokens or TokenCache(), "sleep": fake.sleep, **more}


def ensure(fake: FakeGraph, tokens: TokenCache | None = None, **more: Any) -> Handler:
    """``ensure_mailbox`` on the fake's transport - what ``HANDLERS`` holds, with the tests' seams bound."""
    return partial(ensure_mailbox, **seams(fake, tokens, **more))


def renew(fake: FakeGraph, tokens: TokenCache | None = None, **more: Any) -> Handler:
    """``renew_subscription`` on the fake's transport, as ``ensure``."""
    return partial(renew_subscription, **seams(fake, tokens, **more))


def payload(mailbox_id: uuid.UUID) -> dict[str, Any]:
    return jobs.mailbox_job(mailbox_id).payload


async def add_row(
    db: Database,
    *,
    active: bool = True,
    address: str = ROW_MAILBOX,
    subscription_id: str | None = None,
    expires_at: datetime | None = None,
    client_state: str | None = None,
    delta_link: str | None = None,
    window_start: datetime | None = None,
    synced_at: datetime | None = None,
) -> uuid.UUID:
    """A mailbox row in the given state, committed; ``client_state`` is stored as its digest."""
    async with db.session() as session:
        mailbox = Mailbox(
            address=address,
            active=active,
            subscription_id=subscription_id,
            subscription_expires_at=expires_at,
            client_state_digest=None if client_state is None else digest(client_state),
            delta_link=delta_link,
            delta_window_start=window_start,
            synced_at=synced_at,
        )
        session.add(mailbox)
        await session.flush()
        return mailbox.id


async def row(db: Database, mailbox_id: uuid.UUID) -> Mailbox:
    async with db.session(write=False) as session:
        mailbox = await session.get(Mailbox, mailbox_id)
        assert mailbox is not None
        return mailbox


async def pending(db: Database) -> dict[str, Job]:
    """The pending jobs by kind - at most one per kind, all for one mailbox in these tests."""
    async with db.session(write=False) as session:
        found = list(await session.scalars(select(Job).where(Job.status == JobStatus.PENDING)))
    by_kind = {job.kind: job for job in found}
    assert len(by_kind) == len(found)
    return by_kind


async def db_now(db: Database) -> datetime:
    async with db.session(write=False) as session:
        return (await session.execute(select(func.now()))).scalar_one()


def requests(fake: FakeGraph) -> list[str]:
    """The requests the fake saw, by name; a subscription's renewal and delete by the id, a category's create by its
    name and colour."""
    named = []
    for request in fake.requests:
        path, method = request.url.path, request.method
        if request.url.host == LOGIN_HOST:
            named.append(TOKEN)
        elif path == DEFAULT_CALENDAR_PATH:
            named.append(IDENTITY)
        elif path == MASTER_CATEGORIES_PATH and method == "GET":
            named.append(CATEGORY_LIST)
        elif path == MASTER_CATEGORIES_PATH and method == "POST":
            body = json.loads(request.content)
            named.append(f"create category {body['displayName']} {body['color']}")
        elif path == SUBSCRIPTIONS_PATH:
            named.append(LIST if method == "GET" else CREATE)
        elif path.startswith(f"{SUBSCRIPTIONS_PATH}/"):
            named.append(f"{'renew' if method == 'PATCH' else method.lower()} {path.rsplit('/', 1)[1]}")
        else:
            named.append(f"{method} {path}")
    return named
