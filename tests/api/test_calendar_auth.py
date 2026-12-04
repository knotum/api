"""Scope guards of the calendar routes: every one needs `calendar:manage`, reads too (calendar-categories spec,
decision K).

The cases run over every calendar operation of the OpenAPI document, so a route added by a later slice is covered
without touching this file.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from app.api.v1.common import ErrorResponse
from app.core.auth import AuthSettings, Scope, create_application_access_token
from app.core.auth.dependencies import get_auth_settings
from app.core.db.dependencies import get_db_session
from app.main import app

HTTP_METHODS = {"get", "put", "post", "delete", "patch"}
MAILBOXES = "/api/v1/calendar/mailboxes"
MAILBOX_ID = "00000000-0000-0000-0000-0000000000aa"


def _calendar_operations() -> list[tuple[str, str]]:
    return [
        (method.upper(), path.format(mailbox_id=MAILBOX_ID))
        for path, item in app.openapi()["paths"].items()
        if path.startswith("/api/v1/calendar/")
        for method in item
        if method in HTTP_METHODS
    ]


def test_the_operation_table_holds_the_mailbox_routes_and_no_delete():
    assert set(_calendar_operations()) == {
        ("GET", MAILBOXES),
        ("POST", MAILBOXES),
        ("PATCH", f"{MAILBOXES}/{MAILBOX_ID}"),
        ("POST", f"{MAILBOXES}/{MAILBOX_ID}/sync"),
    }


@pytest.mark.parametrize(("method", "path"), _calendar_operations())
async def test_calendar_route_answers_401_without_a_token(method: str, path: str):
    async with _client() as client:
        response = await client.request(method, path)

    assert response.status_code == 401
    assert ErrorResponse.model_validate(response.json()).code == "unauthorized"
    assert response.headers["www-authenticate"] == 'Bearer scope="calendar:manage"'


@pytest.mark.parametrize(("method", "path"), _calendar_operations())
async def test_calendar_route_answers_403_with_every_other_scope(method: str, path: str):
    async with _client() as client:
        response = await client.request(
            method, path, headers=_auth_headers(*(scope for scope in Scope if scope is not Scope.CALENDAR_MANAGE))
        )

    assert response.status_code == 403
    assert response.json() == {"detail": "Not enough permissions", "code": "forbidden"}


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


def _auth_headers(*scopes: Scope) -> dict[str, str]:
    token = create_application_access_token(
        _auth_settings(),
        principal_id=UUID("00000000-0000-0000-0000-000000000001"),
        client_id="operator",
        scopes=[str(scope) for scope in scopes],
    )
    return {"Authorization": f"Bearer {token.access_token}"}


def _auth_settings() -> AuthSettings:
    return AuthSettings(secret_key=SecretStr("test-signing-secret-with-at-least-32-bytes"))
