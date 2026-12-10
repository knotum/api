"""Fixtures for calendar tests that run the real app against the test database."""

from collections.abc import AsyncIterator, Iterator
from uuid import UUID

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import AuthSettings, Scope, create_application_access_token
from app.core.auth.dependencies import get_auth_settings
from app.core.db import Database
from app.core.db.dependencies import get_db_session
from app.core.logging import LoggingSettings, configure_logging
from app.main import app
from app.services.jobs.handler import JobContext
from tests.db.calendar.tagging_support import clear, job_context
from tests.integrations.graph.fake_graph import Credential, FakeGraph

_AUTH_SETTINGS = AuthSettings(secret_key=SecretStr("test-signing-secret-with-at-least-32-bytes"))


@pytest.fixture
async def client(session: AsyncSession) -> AsyncIterator[AsyncClient]:
    """An API client holding `calendar:manage` whose requests run on the test's ``session``.

    Every request is wrapped in a SAVEPOINT that is rolled back when the request fails, which mirrors the
    request-scoped transaction of ``get_db_session``: a failed request writes nothing, no job included.
    """

    async def request_session() -> AsyncIterator[AsyncSession]:
        async with session.begin_nested():
            yield session

    app.dependency_overrides[get_db_session] = request_session
    app.dependency_overrides[get_auth_settings] = lambda: _AUTH_SETTINGS
    token = create_application_access_token(
        _AUTH_SETTINGS,
        principal_id=UUID("00000000-0000-0000-0000-000000000001"),
        client_id="operator",
        scopes=[str(Scope.CALENDAR_MANAGE)],
    )
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://testserver/api/v1/calendar",
            headers={"Authorization": f"Bearer {token.access_token}"},
        ) as api_client:
            yield api_client
    finally:
        app.dependency_overrides.clear()


@pytest.fixture
async def graph(session: AsyncSession) -> AsyncIterator[AsyncClient]:
    """A client of the routes Graph calls - without a token - whose requests run on the test's ``session`` in a
    SAVEPOINT, as ``client``'s do. An unexpected error is answered as the app answers it, not raised."""

    async def request_session() -> AsyncIterator[AsyncSession]:
        async with session.begin_nested():
            yield session

    app.dependency_overrides[get_db_session] = request_session
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://testserver/graph"
        ) as graph_client:
            yield graph_client
    finally:
        app.dependency_overrides.clear()


@pytest.fixture(scope="session")
def graph_credential() -> Credential:
    """A throwaway certificate and key for the synthetic tenant, made once per run."""
    return Credential.generate()


@pytest.fixture
def fake() -> FakeGraph:
    return FakeGraph()


@pytest.fixture
async def tagging(db: Database, graph_credential: Credential) -> AsyncIterator[JobContext]:
    """The jobs worker's context with Graph ``live`` on the synthetic tenant. The handler reads committed rows, so the
    test commits and the fixture clears the jobs and the mailboxes before and after."""
    await clear(db)
    try:
        yield job_context(db, graph_credential)
    finally:
        await clear(db)


@pytest.fixture
def restore_logging() -> Iterator[None]:
    yield
    configure_logging(LoggingSettings())
