"""Pins status, ``code`` and ``detail`` of every calendar error, per route (calendar-categories spec, "Design").

Each case stubs the service function an endpoint calls, makes it raise the domain error with an *internal* instance
message, and asserts what a client sees. The catalog of the arc is closed at two classes.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from app.api.v1.common import status_for
from app.core.auth import AuthSettings, Scope, create_application_access_token
from app.core.auth.dependencies import get_auth_settings
from app.core.db.dependencies import get_db_session
from app.core.errors import DomainError
from app.main import app
from app.services.calendar.errors import MailboxAlreadyExistsError, MailboxNotFoundError

ID = "00000000-0000-0000-0000-0000000000aa"
INTERNAL = "internal: lessons.quokka@example.org"
MAILBOXES = "/api/v1/calendar/mailboxes"
ALREADY_EXISTS = "A mailbox with this address already exists"


@dataclass(frozen=True)
class Endpoint:
    method: str
    path: str
    template: str
    stub: str
    """The service function the endpoint calls, in ``app.services.calendar.mailboxes``."""
    json: dict[str, Any] | None = None


ENDPOINTS = {
    "list_mailboxes": Endpoint("GET", MAILBOXES, MAILBOXES, "list_mailboxes"),
    "create_mailbox": Endpoint(
        "POST", MAILBOXES, MAILBOXES, "create_mailbox", json={"address": "lessons.b@example.org"}
    ),
    "update_mailbox": Endpoint(
        "PATCH", f"{MAILBOXES}/{ID}", f"{MAILBOXES}/{{mailbox_id}}", "update_mailbox", json={"active": False}
    ),
    "sync_mailbox": Endpoint("POST", f"{MAILBOXES}/{ID}/sync", f"{MAILBOXES}/{{mailbox_id}}/sync", "request_sync"),
}

# (endpoint, raised error, status, detail) - one row per error a route documents.
type Expectation = tuple[str, DomainError, int, str]

EXPECTATIONS: list[Expectation] = [
    ("create_mailbox", MailboxAlreadyExistsError(INTERNAL), 409, ALREADY_EXISTS),
    ("update_mailbox", MailboxNotFoundError(INTERNAL), 404, "Mailbox not found"),
    ("sync_mailbox", MailboxNotFoundError(INTERNAL), 404, "Mailbox not found"),
]

# class -> (code, status, public message, expose_message): the closed catalog of the arc.
CATALOG: dict[type[DomainError], tuple[str, int, str, bool]] = {
    MailboxNotFoundError: ("mailbox_not_found", 404, "Mailbox not found", False),
    MailboxAlreadyExistsError: ("mailbox_already_exists", 409, ALREADY_EXISTS, False),
}
CALENDAR_PACKAGES = ("app.services.calendar", "app.api.v1.calendar")
DERIVED_CODES = {"validation_error", "missing_token", "invalid_token", "forbidden"}


def _expectation_id(expectation: Expectation) -> str:
    name, error, _, _ = expectation
    return f"{name}-{type(error).__name__}"


@pytest.mark.parametrize("expectation", EXPECTATIONS, ids=_expectation_id)
async def test_calendar_domain_error_status_code_and_detail(expectation: Expectation, monkeypatch):
    name, error, status, detail = expectation
    endpoint = ENDPOINTS[name]
    monkeypatch.setattr(f"app.services.calendar.mailboxes.{endpoint.stub}", _raises(error))

    async with _client() as client:
        response = await client.request(endpoint.method, endpoint.path, json=endpoint.json, headers=_auth_headers())

    assert response.status_code == status
    assert response.json() == {"detail": detail, "code": CATALOG[type(error)][0]}
    assert "quokka" not in response.text


@pytest.mark.parametrize("error_type", CATALOG, ids=lambda error_type: error_type.__name__)
def test_catalog_class_carries_its_code_message_and_exposure(error_type: type[DomainError]):
    code, status, message, expose_message = CATALOG[error_type]

    assert (error_type.code, status_for(error_type), error_type.message, error_type.expose_message) == (
        code,
        status,
        message,
        expose_message,
    )


def _subclasses(error_type: type[DomainError]) -> set[type[DomainError]]:
    found = set(error_type.__subclasses__())
    return found.union(*(_subclasses(subclass) for subclass in found))


def test_every_calendar_error_is_pinned_and_in_the_closed_catalog():
    from app.services.calendar import errors

    # Importing the app has imported every calendar module, so a class defined outside errors.py shows up.
    defined = {error for error in _subclasses(DomainError) if error.__module__.startswith(CALENDAR_PACKAGES)}

    assert defined == set(CATALOG)
    assert {error.__module__ for error in defined} == {errors.__name__}
    assert {type(error) for _, error, _, _ in EXPECTATIONS} == set(CATALOG)


def _documented_codes(operation: dict[str, Any]) -> set[str]:
    """Every error example of an operation, minus the derived ones."""
    return {
        code
        for response in operation["responses"].values()
        for code in response.get("content", {}).get("application/json", {}).get("examples", {})
    } - DERIVED_CODES


def test_every_route_documents_exactly_its_pinned_errors():
    for name, endpoint in ENDPOINTS.items():
        pinned = {type(error).code for pinned_name, error, _, _ in EXPECTATIONS if pinned_name == name}
        assert _documented_codes(_operation(endpoint)) == pinned, name


def test_every_calendar_operation_is_in_the_table():
    operations = {
        (method.upper(), path)
        for path, item in app.openapi()["paths"].items()
        if path.startswith("/api/v1/calendar/")
        for method in item
    }

    assert operations == {(endpoint.method, endpoint.template) for endpoint in ENDPOINTS.values()}


def _operation(endpoint: Endpoint) -> dict[str, Any]:
    return app.openapi()["paths"][endpoint.template][endpoint.method.lower()]


def _raises(error: Exception):
    async def _inner(*args, **kwargs):
        raise error

    return _inner


async def _override_db_session() -> AsyncIterator[object]:
    yield object()


@asynccontextmanager
async def _client() -> AsyncGenerator[AsyncClient]:
    app.dependency_overrides[get_db_session] = _override_db_session
    app.dependency_overrides[get_auth_settings] = lambda: _auth_settings()
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
            yield client
    finally:
        app.dependency_overrides.clear()


def _auth_headers() -> dict[str, str]:
    token = create_application_access_token(
        _auth_settings(),
        principal_id=UUID("00000000-0000-0000-0000-000000000001"),
        client_id="operator",
        scopes=[str(Scope.CALENDAR_MANAGE)],
    )
    return {"Authorization": f"Bearer {token.access_token}"}


def _auth_settings() -> AuthSettings:
    return AuthSettings(secret_key=SecretStr("test-signing-secret-with-at-least-32-bytes"))
