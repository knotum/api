"""Shared pieces of the ``calendar.tag_event`` tests: a lesson mailbox row committed for the handler's own session,
the job's context with Graph in ``live`` on ``FakeGraph``'s ``httpx.MockTransport`` (ADR 0011, point 8), the answers
of a single instance and a series master, and the requests the fake saw, by name. Every value is synthetic.
"""

import json
import uuid
from collections.abc import Mapping, Sequence
from datetime import datetime
from functools import partial
from typing import Any

import httpx
from pydantic import SecretStr
from sqlalchemy import delete, func, select, update

from app.core.config import Settings
from app.core.db import Database
from app.core.db.models import Job, JobStatus, Mailbox
from app.integrations.alerts.config import AlertSettings
from app.integrations.config import IntegrationMode
from app.integrations.graph.config import GraphSettings
from app.integrations.graph.credential import TokenCache
from app.services.calendar import jobs
from app.services.calendar.tagging import tag_event
from app.services.jobs.handler import Handler, JobContext
from tests.integrations.graph.fake_graph import (
    CLIENT_ID,
    DEFAULT_CALENDAR_PATH,
    EVENT_ID,
    EVENTS_PATH,
    LOCATION,
    LOGIN_HOST,
    ROW_MAILBOX,
    SUBJECT,
    TENANT_ID,
    Credential,
    FakeGraph,
    graph_event,
)

EVENT_PATH = f"{EVENTS_PATH}/{EVENT_ID}"
PRIVATE = (EVENT_ID, ROW_MAILBOX, SUBJECT, LOCATION)
"""What no log line, ``last_error`` or alert may hold."""
ALERT_URL = "https://discord.com/api/webhooks/424242424242424242/SyntheticTaggingAlertToken"

# The requests of a job, by name (`calls`).
TOKEN, IDENTITY, READ, EXPANDED, WRITE = "token", "identity", "read", "expanded read", "write"
CONNECT = [TOKEN, IDENTITY]


def graph_settings(credential: Credential, mode: IntegrationMode = IntegrationMode.LIVE) -> GraphSettings:
    return GraphSettings(
        _env_file=None,
        mode=mode,
        tenant_id=TENANT_ID,
        client_id=CLIENT_ID,
        certificate_pem=SecretStr(credential.certificate_setting),
        private_key_pem=SecretStr(credential.key_setting),
    )


def job_context(
    db: Database,
    credential: Credential,
    *,
    mode: IntegrationMode = IntegrationMode.LIVE,
    alert_url: str | None = None,
    **changes: Any,
) -> JobContext:
    """The worker's context: the app's settings with Graph on the synthetic tenant and the alert URL ``alert_url``."""
    alerts = AlertSettings(_env_file=None, discord_webhook_url=None if alert_url is None else SecretStr(alert_url))
    settings = Settings(_env_file=None).model_copy(
        update={"graph": graph_settings(credential, mode), "alerts": alerts, **changes}
    )
    return JobContext(database=db, settings=settings)


def handler(fake: FakeGraph, tokens: TokenCache | None = None) -> Handler:
    """``tag_event`` on the fake's transport - what ``HANDLERS`` holds, with the tests' seams bound."""
    return partial(tag_event, transport=fake.transport, tokens=tokens or TokenCache(), sleep=fake.sleep)


async def clear(db: Database) -> None:
    """The handler reads committed rows: the tests commit, and clear the jobs and the mailboxes before and after."""
    async with db.session() as session:
        await session.execute(delete(Job))
        await session.execute(delete(Mailbox))


async def add_mailbox(
    db: Database, *, active: bool = True, rules: list[dict[str, Any]] | None = None, address: str = ROW_MAILBOX
) -> uuid.UUID:
    async with db.session() as session:
        mailbox = Mailbox(address=address, active=active, rules=rules, subscription_id=f"subscription-{uuid.uuid4()}")
        session.add(mailbox)
        await session.flush()
        return mailbox.id


async def all_jobs(db: Database) -> list[Job]:
    """Every job, in the order it was stored."""
    async with db.session(write=False) as session:
        return list(await session.scalars(select(Job).order_by(Job.created_at)))


async def make_due(db: Database) -> None:
    """Make every pending job due now, as its delay or backoff would later."""
    async with db.session() as session:
        await session.execute(update(Job).where(Job.status == JobStatus.PENDING).values(available_at=func.now()))


async def db_now(db: Database) -> datetime:
    async with db.session(write=False) as session:
        return (await session.execute(select(func.now()))).scalar_one()


def payload(mailbox_id: uuid.UUID, event_id: str = EVENT_ID) -> dict[str, Any]:
    return jobs.event_job(mailbox_id, event_id).payload


def single(**changes: object) -> httpx.Response:
    """A single instance: by default an untagged Teams lesson."""
    return httpx.Response(200, json=graph_event(**changes))


def master(
    categories: Sequence[str] = (), exceptions: Mapping[str, Sequence[str]] | None = None, **changes: object
) -> httpx.Response:
    """A series master; with ``exceptions`` (id -> categories) as the read with ``$expand`` answers it."""
    event = graph_event(type="seriesMaster", categories=list(categories), **changes)
    if exceptions is not None:
        event["exceptionOccurrences"] = [{"id": id_, "categories": list(found)} for id_, found in exceptions.items()]
    return httpx.Response(200, json=event)


GONE = httpx.Response(404, json={"error": {"code": "ErrorItemNotFound", "message": "Not found"}})
WRITTEN = httpx.Response(200, json=graph_event(categories=["Teams"]))


def calls(fake: FakeGraph, path: str = EVENT_PATH) -> list[str]:
    """The requests the fake saw, by name; a request for another event or route by its method and path."""
    named = []
    for request in fake.requests:
        if request.url.host == LOGIN_HOST:
            named.append(TOKEN)
        elif request.url.path == DEFAULT_CALENDAR_PATH:
            named.append(IDENTITY)
        elif request.url.path == path and request.method == "GET":
            named.append(EXPANDED if "$expand" in request.url.params else READ)
        elif request.url.path == path and request.method == "PATCH":
            named.append(WRITE)
        else:
            named.append(f"{request.method} {request.url.path}")
    return named


def written(fake: FakeGraph) -> list[Any]:
    """The bodies of every PATCH the fake saw."""
    return [json.loads(request.content) for request in fake.requests if request.method == "PATCH"]
