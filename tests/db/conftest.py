import asyncio
import os
from collections.abc import AsyncGenerator, Iterator

import asyncpg
import pytest
from docker.errors import DockerException
from sqlalchemy import event, make_url, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession
from testcontainers.community.postgres import PostgresContainer

import app.core.db.models  # noqa
from app.core.db import Database
from app.core.db.local_host import NotLocalError, local_host_class
from app.core.db.models.base import Base
from app.core.db.models.schemata import get_schemata

_PREPARED_DB_URLS: set[str] = set()


@pytest.fixture(scope="session")
def test_db_url() -> Iterator[str | None]:
    url = os.getenv("TEST_DB__URL")
    if url:
        _ensure_local(url)
    if url and os.getenv("MUTANT_UNDER_TEST"):
        yield from _database_of_this_process(url)
    else:
        yield url


def _ensure_local(url: str) -> None:
    """Stop the run unless ``TEST_DB__URL`` names a local host: the ``db`` fixture drops and recreates its tables.

    Unlike ``Database.from_url`` this holds for whoever runs the suite, since ``tests/conftest.py`` removes the agent
    marker. The message names the kind of host, never the URL.
    """
    try:
        local_host_class(url)
    except NotLocalError as exc:
        pytest.exit(
            f"TEST_DB__URL is refused: {exc}; the DB tests drop its tables", returncode=pytest.ExitCode.USAGE_ERROR
        )


def _database_of_this_process(url: str) -> Iterator[str]:
    """Under ``just mutate`` mutants run in parallel processes, and each gets a database of its own.

    The DB tests recreate the tables once per process and commit in their concurrency cases, so a shared database
    would make a mutant's result depend on what runs beside it (``docs/specs/test-budget.md``, decision C).
    """
    server = make_url(url)
    own = server.set(database=f"mutant_{os.getpid()}")
    admin = server.set(drivername="postgresql").render_as_string(hide_password=False)

    async def execute(statement: str) -> None:
        connection = await asyncpg.connect(admin)
        try:
            await connection.execute(statement)
        finally:
            await connection.close()

    asyncio.run(execute(f'CREATE DATABASE "{own.database}"'))
    try:
        yield own.render_as_string(hide_password=False)
    finally:
        asyncio.run(execute(f'DROP DATABASE "{own.database}" WITH (FORCE)'))
        # mutmut runs pytest more than once in one process: the next run's database starts empty again.
        _PREPARED_DB_URLS.discard(own.render_as_string(hide_password=False))


@pytest.fixture(scope="session")
def postgres(test_db_url):
    if test_db_url:
        yield None
        return

    try:
        with PostgresContainer("postgres:17") as pg:
            yield pg
    except DockerException as exc:
        pytest.skip(f"Docker is not available for DB tests: {exc}")


@pytest.fixture(scope="session")
def db_url(test_db_url, postgres) -> str:
    if test_db_url:
        return test_db_url
    return postgres.get_connection_url().replace("psycopg2", "asyncpg")


@pytest.fixture
async def db(db_url) -> AsyncGenerator[Database]:
    db = Database.from_url(db_url)

    if db_url not in _PREPARED_DB_URLS:
        async with db.engine.begin() as conn:
            for schema in get_schemata():
                await conn.execute(text(f"CREATE SCHEMA IF NOT EXISTS {schema}"))

            await conn.run_sync(Base.metadata.drop_all)
            await conn.run_sync(Base.metadata.create_all)

        _PREPARED_DB_URLS.add(db_url)

    yield db

    await db.dispose()


@pytest.fixture
async def session(db: Database) -> AsyncGenerator[AsyncSession]:
    async with db.engine.connect() as conn:
        trans = await conn.begin()
        session = db.session_factory(bind=conn)

        try:
            yield session
        finally:
            await session.close()
            await trans.rollback()


@pytest.fixture
def statements(session: AsyncSession) -> Iterator[list[str]]:
    """Every SQL statement the test's connection executes, in order; ``clear()`` it before measuring."""
    connection = session.bind
    assert isinstance(connection, AsyncConnection)
    recorded: list[str] = []

    def record(conn, cursor, statement, parameters, context, executemany) -> None:
        recorded.append(" ".join(statement.split()))

    event.listen(connection.sync_connection, "before_cursor_execute", record)
    try:
        yield recorded
    finally:
        event.remove(connection.sync_connection, "before_cursor_execute", record)
