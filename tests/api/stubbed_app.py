"""The app with its database and its session stubbed out, and the tokens the API tests send to it."""

from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID, uuid4

from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from app.core.auth import AuthSettings, Login, PasswordLogin, UserPrincipal, create_access_token
from app.core.auth import create_application_access_token as _application_token
from app.core.auth.dependencies import get_auth_settings
from app.core.db.dependencies import get_database, get_db_session
from app.main import app

SETTINGS = AuthSettings(secret_key=SecretStr("test-signing-secret-with-at-least-32-bytes"))
PARTY_ID = UUID("00000000-0000-0000-0000-0000000000b2")


class _UnusableSession:
    """Any use answers ``418``: a request that reaches the database ends without a traceback to render."""

    def __getattr__(self, name: str) -> Any:
        raise HTTPException(status_code=418, detail=f"the database was used ({name})")


async def _no_db_session() -> AsyncIterator[object]:
    yield _UnusableSession()


def _no_database() -> object:
    """The database of a route whose service opens its own sessions: any use answers ``418`` as well."""
    return _UnusableSession()


@asynccontextmanager
async def stubbed_client(*, raise_app_exceptions: bool = True) -> AsyncGenerator[AsyncClient]:
    """A client of the app without a database: a route that reaches its session answers ``418``."""
    app.dependency_overrides[get_db_session] = _no_db_session
    app.dependency_overrides[get_database] = _no_database
    app.dependency_overrides[get_auth_settings] = lambda: SETTINGS
    transport = ASGITransport(app=app, raise_app_exceptions=raise_app_exceptions)
    try:
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield client
    finally:
        app.dependency_overrides.clear()


def application_headers(*scopes: str, client_id: str = "operator") -> dict[str, str]:
    token = _application_token(
        SETTINGS, principal_id=UUID("00000000-0000-0000-0000-000000000001"), client_id=client_id, scopes=scopes
    )
    return {"Authorization": f"Bearer {token.access_token}"}


def person_headers(*scopes: str, login: Login | None = None, client_id: str = "portal") -> dict[str, str]:
    person = UserPrincipal(
        principal_id=uuid4(),
        client_id=client_id,
        scopes=frozenset(scopes),
        party_id=PARTY_ID,
        roles=frozenset(),
        login=login or PasswordLogin(session_id=uuid4()),
    )
    return {"Authorization": f"Bearer {create_access_token(SETTINGS, person).access_token}"}
