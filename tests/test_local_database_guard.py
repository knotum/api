"""Where only a local database may be reached, the URL is refused before anything connects: `seed-demo` always
(DP-3), everything that connects in an agent session (DP-10).

Local is `localhost` or a loopback address. Everything else fails closed: any other name - a single-label one too,
which may be a tailnet machine or the production database's service -, an address that is not loopback, no host,
several hosts, a query parameter, a URL that cannot be parsed.
"""

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.cli import seed_demo
from app.core.db import Database
from app.core.db.local_host import HostClass, NotLocalError, local_host_class

PASSWORD = "secret-pw-4711"
REPO = Path(__file__).resolve().parents[1]
JUSTFILE = REPO / "justfile"
# The URL `with-test-db` sets as TEST_DB__URL.
WITH_TEST_DB = "postgresql+asyncpg://postgres@127.0.0.1:55432/test"
NOT_LOCALHOST = "the host is a name other than localhost"
REFUSED_FOR_AGENTS = "refused in an agent session (CLAUDECODE=1): {}; agents reach only a local database"


def _url(host: str) -> str:
    return f"postgresql+asyncpg://demo:{PASSWORD}@{host}/knotum_api"


def test_localhost_is_accepted():
    assert local_host_class(_url("localhost:5432")) is HostClass.LOCALHOST
    assert local_host_class(_url("LocalHost")) is HostClass.LOCALHOST


@pytest.mark.parametrize("host", ["127.0.0.1:5432", "127.0.0.53", "[::1]:5432", "[::1]"])
def test_a_loopback_address_is_accepted(host: str):
    assert local_host_class(_url(host)) is HostClass.LOOPBACK


@pytest.mark.parametrize(
    "host",
    ["db:5432", "skilldb", "db.example.org:5432", "localhost.example.org", "localhost.", "db.local", "2130706433"],
)
def test_a_name_other_than_localhost_is_refused(host: str):
    """A single-label name may be a compose service, a tailnet machine or the production database's service; the C
    resolver reads `2130706433` as 127.0.0.1, an address in disguise."""
    with pytest.raises(NotLocalError, match=f"^{NOT_LOCALHOST}$"):
        local_host_class(_url(host))


@pytest.mark.parametrize(
    "host", ["192.0.2.10", "10.0.0.5:5432", "0.0.0.0", "[2001:db8::1]:5432", "[::]", "[::ffff:192.0.2.10]"]
)
def test_an_address_that_is_not_loopback_is_refused(host: str):
    with pytest.raises(NotLocalError, match="^the host is an address that is not loopback$"):
        local_host_class(_url(host))


@pytest.mark.parametrize("url", ["postgresql+asyncpg://demo@/knotum_api", "postgresql+asyncpg://demo@:5432/knotum_api"])
def test_a_url_without_a_host_is_refused(url: str):
    """Without a host the driver falls back to its environment (`PGHOST`), which the check cannot see."""
    with pytest.raises(NotLocalError, match="^the database URL names no host$"):
        local_host_class(url)


@pytest.mark.parametrize("url", ["", "not a url", _url("db:5432,db.example.org:5432"), _url("db:port")])
def test_a_url_that_cannot_be_parsed_is_refused(url: str):
    with pytest.raises(NotLocalError, match="^the database URL cannot be parsed$"):
        local_host_class(url)


@pytest.mark.parametrize(
    "scheme",
    ["postgresql", "postgres", "postgresql+psycopg", "postgresql+psycopg2", "mysql+aiomysql", "sqlite+aiosqlite"],
)
def test_another_driver_than_the_apps_is_refused(scheme: str):
    """A libpq driver reads `PGHOSTADDR` and `PGSERVICE` from the environment, past a `localhost` in the URL."""
    with pytest.raises(NotLocalError, match=r"^the database URL does not use the driver postgresql\+asyncpg$"):
        local_host_class(f"{scheme}://demo:{PASSWORD}@localhost:5432/knotum_api")


@pytest.mark.parametrize("query", ["?host=db.example.org", "?ssl=disable"])
def test_a_url_with_query_parameters_is_refused(query: str):
    """The driver takes `host` from the query over the one before the path."""
    with pytest.raises(NotLocalError, match="^the database URL carries query parameters$"):
        local_host_class(_url("localhost") + query)


@pytest.mark.parametrize(
    ("agent", "url", "refusal"),
    [
        pytest.param(True, _url("localhost:5432"), None, id="local"),
        pytest.param(True, WITH_TEST_DB, None, id="with-test-db"),
        pytest.param(True, _url("db.example.org:5432"), NOT_LOCALHOST, id="remote"),
        pytest.param(True, _url("skilldb:5432"), NOT_LOCALHOST, id="tailnet-name"),
        pytest.param(True, "postgresql+asyncpg://demo@/knotum_api", "the database URL names no host", id="no-host"),
        pytest.param(False, _url("db.example.org:5432"), None, id="not-an-agent"),
    ],
)
def test_an_agent_session_gets_an_engine_only_for_a_local_database(monkeypatch, agent, url, refusal):
    """`Database.from_url` is where the app, the workers and the commands build their engine."""
    _agent_session(monkeypatch, agent)
    opened = _record_engines(monkeypatch)

    if refusal is None:
        with pytest.raises(_Connected):
            Database.from_url(url)
        assert len(opened) == 1
    else:
        with pytest.raises(SystemExit) as refused:
            Database.from_url(url)
        assert str(refused.value.code) == REFUSED_FOR_AGENTS.format(refusal)
        assert opened == []


def test_the_online_migrations_refuse_a_remote_database_in_an_agent_session():
    """Alembic builds its own engine. `.invalid` resolves nowhere, so without the check the run fails on the lookup."""
    url = _url("db.invalid:5432")
    env = {**os.environ, "CLAUDECODE": "1", "DB__URL": url, "DB__MIGRATION_URL": url}

    result = subprocess.run(
        [sys.executable, "-m", "alembic", "current"], cwd=REPO, env=env, capture_output=True, text=True
    )

    assert result.returncode == 1
    assert result.stderr.strip().endswith(REFUSED_FOR_AGENTS.format(NOT_LOCALHOST))
    assert PASSWORD not in result.stdout + result.stderr


def test_the_db_tests_stop_before_a_test_database_that_is_not_local():
    """The `db` fixture drops and recreates the tables of `TEST_DB__URL`; the suite removes the agent marker, so this
    check holds for whoever runs it. `.invalid` resolves nowhere, so without the check the run fails on the lookup."""
    env = {**os.environ, "TEST_DB__URL": _url("db.invalid:5432")}
    command = [
        sys.executable,
        "-m",
        "pytest",
        "tests/db/test_database_session.py",
        "-m",
        "db",
        "-x",
        "-p",
        "no:cacheprovider",
    ]

    result = subprocess.run(command, cwd=REPO, env=env, capture_output=True, text=True)

    output = result.stdout + result.stderr
    assert result.returncode == pytest.ExitCode.USAGE_ERROR
    assert f"TEST_DB__URL is refused: {NOT_LOCALHOST}; the DB tests drop its tables" in output
    assert PASSWORD not in output


async def test_a_refused_host_opens_no_connection(monkeypatch, capsys):
    opened = _record_connections(monkeypatch, _url("db.example.org:5432"))

    with pytest.raises(SystemExit) as refusal:
        await seed_demo.seed_demo()

    assert opened == []
    assert str(refusal.value.code) == f"seed-demo refused: {NOT_LOCALHOST}; it writes only to a local database"
    assert capsys.readouterr().out == ""


async def test_the_command_checks_the_url_it_connects_with_and_prints_no_part_of_it(monkeypatch, capsys):
    url = _url("localhost:5432")
    opened = _record_connections(monkeypatch, url)

    with pytest.raises(_Connected):
        await seed_demo.seed_demo()

    assert opened == [url]
    output = capsys.readouterr().out
    assert output == "database host: localhost\n"
    assert PASSWORD not in output


class _Connected(Exception):
    """Raised where the command would open its engine."""


def _agent_session(monkeypatch, agent: bool) -> None:
    if agent:
        monkeypatch.setenv("CLAUDECODE", "1")
    else:
        monkeypatch.delenv("CLAUDECODE", raising=False)


def _record_engines(monkeypatch) -> list[str]:
    """Record every engine ``Database`` creates, instead of creating it."""
    opened: list[str] = []

    def create_async_engine(given, *args, **kwargs):
        opened.append(str(given))
        raise _Connected

    monkeypatch.setattr("app.core.db.database.create_async_engine", create_async_engine)
    return opened


def _record_connections(monkeypatch, url: str) -> list[str]:
    """Configure ``url`` and record every engine the command opens - through ``Database`` or around it."""
    opened = _record_engines(monkeypatch)

    def from_url(cls, given: str, **kwargs):
        opened.append(given)
        raise _Connected

    monkeypatch.setattr(seed_demo, "get_settings", lambda: SimpleNamespace(db=SimpleNamespace(url=url)))
    monkeypatch.setattr(seed_demo.Database, "from_url", classmethod(from_url))
    return opened


def test_the_recipe_runs_the_command_and_nothing_else():
    assert "\nseed-demo:\n    uv run python -m app.cli.seed_demo\n" in JUSTFILE.read_text()
