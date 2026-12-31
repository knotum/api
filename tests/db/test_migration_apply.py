"""Run the real Alembic migrations against throwaway databases (``docs/testing.md``, rows MIG-1 to MIG-6).

The other DB tests build their schema from the models via ``Base.metadata.create_all`` and therefore never exercise
the migrations. These tests close that gap: the chain applies to an empty database and goes back to base, the schema
at head equals the models', the database refuses what the domain forbids, every downgrade restores the schema and
data before it, and a failing upgrade changes nothing.

Alembic runs in a subprocess on purpose: in-process it would run ``logging.fileConfig`` (disabling the app loggers
other tests assert on) and resolve ``Base.metadata`` from this process (where a model a test defines would leak
in). A subprocess keeps that global state isolated and matches how the migrate
service runs.
"""

import asyncio
import os
import subprocess
import sys
import uuid
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse, urlunparse

import asyncpg
import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

import app.core.db.models  # noqa: F401  -- imported for its side effect of populating Base.metadata
from app.core.db.models.base import Base

_REPO_ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.db

# The schemas of today's models. `bot` and `geo` are history: 0001_baseline creates both, 0013_retire_bot drops
# `bot` and 0019_retire_geo drops `geo`.
_APPLICATION_SCHEMAS = {"auth", "billing", "calendar", "core", "ext", "system"}
_RETIRED_SCHEMAS = {"bot", "geo"}
_ALL_SCHEMAS = sorted(_APPLICATION_SCHEMAS | _RETIRED_SCHEMAS | {"public"})


def _dsn(url: str) -> str:
    # SQLAlchemy URL (postgresql+asyncpg://...) -> plain libpq DSN for asyncpg.
    return url.replace("+asyncpg", "")


def _with_database(url: str, database: str) -> str:
    return urlunparse(urlparse(url)._replace(path=f"/{database}"))


async def _execute_async(url: str, statement: str) -> None:
    conn = await asyncpg.connect(_dsn(url))
    try:
        await conn.execute(statement)
    finally:
        await conn.close()


async def _fetch(url: str, query: str, *args: object) -> list[tuple[object, ...]]:
    conn = await asyncpg.connect(_dsn(url))
    try:
        return [tuple(row) for row in await conn.fetch(query, *args)]
    finally:
        await conn.close()


async def _execute_rolled_back(url: str, statement: str) -> None:
    """Run `statement` in a transaction that is always rolled back: an accepted row cannot reach the next case."""
    conn = await asyncpg.connect(_dsn(url))
    try:
        transaction = conn.transaction()
        await transaction.start()
        try:
            await conn.execute(statement)
        finally:
            await transaction.rollback()
    finally:
        await conn.close()


def _execute(url: str, statement: str) -> None:
    asyncio.run(_execute_async(url, statement))


def _rows(url: str, query: str, *args: object) -> list[tuple[object, ...]]:
    return asyncio.run(_fetch(url, query, *args))


def _schemas(url: str) -> set[str]:
    """Every schema but Postgres' own and `public`."""
    query = """
    SELECT nspname FROM pg_namespace WHERE nspname !~ '^pg_' AND nspname NOT IN ('information_schema', 'public')
    """
    return {str(name) for (name,) in _rows(url, query)}


def _leftovers(url: str) -> list[str]:
    """Every relation in an application or retired schema and every enum type, `public` included.

    The schemas come from `_APPLICATION_SCHEMAS`, which the upgrade test checks against the database: a new model
    package cannot be missed here.
    """
    schemas = sorted(_APPLICATION_SCHEMAS | _RETIRED_SCHEMAS)
    query = """
    SELECT n.nspname || '.' || c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = ANY($1::text[])
    UNION ALL
    SELECT n.nspname || '.' || t.typname FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace
    WHERE t.typtype = 'e' AND n.nspname = ANY($2::text[])
    """
    return sorted(str(name) for (name,) in _rows(url, query, schemas, [*schemas, "public"]))


# What `alembic check` cannot see: every column with its type, nullability and default, every constraint and index by
# name and definition, and every enum type with its labels in order. Column order is no contract: a revision appends
# what a model declares in between. Alembic's own version table is left out.
_CATALOG = """
SELECT 'column', n.nspname || '.' || c.relname, a.attname,
       format_type(a.atttypid, a.atttypmod) || CASE WHEN a.attnotnull THEN ' NOT NULL' ELSE '' END
       || coalesce(' DEFAULT ' || pg_get_expr(d.adbin, d.adrelid), '')
FROM pg_attribute a
JOIN pg_class c ON c.oid = a.attrelid
JOIN pg_namespace n ON n.oid = c.relnamespace
LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
WHERE n.nspname = ANY($1::text[]) AND c.relkind = 'r' AND c.relname <> 'alembic_version'
  AND a.attnum > 0 AND NOT a.attisdropped
UNION ALL
SELECT 'constraint', n.nspname || '.' || c.relname, k.conname, pg_get_constraintdef(k.oid)
FROM pg_constraint k JOIN pg_class c ON c.oid = k.conrelid JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = ANY($1::text[]) AND c.relname <> 'alembic_version'
UNION ALL
SELECT 'index', n.nspname || '.' || c.relname, i.relname, pg_get_indexdef(i.oid)
FROM pg_index x JOIN pg_class i ON i.oid = x.indexrelid JOIN pg_class c ON c.oid = x.indrelid
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = ANY($1::text[]) AND c.relname <> 'alembic_version'
UNION ALL
SELECT 'enum', n.nspname || '.' || t.typname, '', string_agg(e.enumlabel, ', ' ORDER BY e.enumsortorder)
FROM pg_type t JOIN pg_enum e ON e.enumtypid = t.oid JOIN pg_namespace n ON n.oid = t.typnamespace
WHERE n.nspname = ANY($1::text[])
GROUP BY n.nspname, t.typname
"""
_TABLES = """
SELECT n.nspname || '.' || c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind = 'r' AND n.nspname = ANY($1::text[])
"""


def _catalog(url: str) -> list[tuple[object, ...]]:
    return sorted(_rows(url, _CATALOG, _ALL_SCHEMAS))


def _data(url: str, *, without: frozenset[str] = frozenset()) -> dict[str, list[str]]:
    """Every row of every table, Alembic's version included, but those of the tables named in `without`."""
    tables = sorted(str(name) for (name,) in _rows(url, _TABLES, _ALL_SCHEMAS))
    return {
        table: sorted(str(row) for (row,) in _rows(url, f"SELECT row_to_json(t)::text FROM {table} t"))
        for table in tables
        if table not in without
    }


@contextmanager
def _empty_database(server_url: str) -> Generator[str]:
    name = f"migtest_{uuid.uuid4().hex[:12]}"
    _execute(server_url, f'CREATE DATABASE "{name}"')
    try:
        yield _with_database(server_url, name)
    finally:
        _execute(server_url, f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture
def migration_db_url(db_url: str) -> Iterator[str]:
    """A freshly created, empty database so migrations run from a clean slate."""
    with _empty_database(db_url) as url:
        yield url


def _alembic_result(db_url: str, *args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "DB__URL": db_url, "DB__MIGRATION_URL": db_url}
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=_REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
    )


def _alembic(db_url: str, *args: str) -> None:
    result = _alembic_result(db_url, *args)
    assert result.returncode == 0, f"`alembic {' '.join(args)}` failed:\n{result.stdout}\n{result.stderr}"


def _previous(revision: str) -> str:
    config = Config(str(_REPO_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(_REPO_ROOT / "migrations"))
    previous = ScriptDirectory.from_config(config).get_revision(revision).down_revision
    assert isinstance(previous, str), f"{revision} has no single previous revision"
    return previous


# --- MIG-1, MIG-4, MIG-6: the whole chain ---


def test_the_chain_applies_from_empty_to_head_and_downgrades_to_base_leaving_nothing(migration_db_url: str) -> None:
    # Every revision applies from an empty database - without the bot and geo models: 0001_baseline creates the `bot`
    # and `geo` schemas itself, 0013_retire_bot drops `bot` (bot-decoupling spec, decision L) and 0019_retire_geo
    # drops `geo`.
    _alembic(migration_db_url, "upgrade", "head")
    assert _schemas(migration_db_url) == _APPLICATION_SCHEMAS
    # env.py creates the schemas of today's models on every run, so they stay behind, empty; `bot` and `geo` go with
    # 0001's downgrade.
    _alembic(migration_db_url, "downgrade", "base")
    assert _schemas(migration_db_url) == _APPLICATION_SCHEMAS
    assert _leftovers(migration_db_url) == []
    _alembic(migration_db_url, "upgrade", "head")


# --- MIG-2, MIG-3: the schema at head ---

_PARTY_ID = "11111111-1111-1111-1111-111111111111"
_CLIENT_ID = "22222222-2222-2222-2222-222222222222"
_ACCOUNT_ID = "33333333-3333-3333-3333-333333333333"
_EVENT_ID = "44444444-4444-4444-4444-444444444444"
_BOT_ID = "55555555-5555-5555-5555-555555555555"
_OPERATOR_ID = "66666666-6666-6666-6666-666666666666"
_RATE_PARTY_ID = "77777777-7777-7777-7777-777777777777"
_PAYER_ID = "88888888-8888-8888-8888-888888888888"
_MANUAL_PAYER_ID = "99999999-9999-9999-9999-999999999999"
_ALIAS_STUDENT_ID = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
_ACCOUNT_PARTY_ID = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
_INVOICE_PAYER_ID = "12121212-1212-1212-1212-121212121212"
_CHARGE_STUDENT_ID = "13131313-1313-1313-1313-131313131313"
_INVOICE_ID = "14141414-1414-1414-1414-141414141414"
_CHARGED_LESSON_ID = "15151515-1515-1515-1515-151515151515"
_VOIDED_LESSON_ID = "16161616-1616-1616-1616-161616161616"
_DEFERRED_PAYER_ID = "17171717-1717-1717-1717-171717171717"
_PREPAID_PAYER_ID = "18181818-1818-1818-1818-181818181818"
_PREPAID_ACCOUNT_ID = "19191919-1919-1919-1919-191919191919"
_TOPUP_ID = "20202020-2020-2020-2020-202020202020"
_TOPUP_STUDENT_ID = "21212121-2121-2121-2121-212121212121"

# What the domain accepts at its edges: rule G's 15-minute lesson (SP-CAL recorded them), an own rate of 0 (PD3), no
# own rate, rates of 0 and 4; a billable lesson whose payer is a company (decision I); an occurrence with its lesson,
# one waiting with its name; a lesson charged again after its charge was voided, one whose only charge is voided; a
# running job and keyless jobs next to a pending one; an open credit account with a top-up's credit and a negative
# adjustment; a top-up of the account with a remainder's quarter hour. Each party has one role, so each foreign key
# refuses on its own: the charges and the top-up's position name a student of their own, and the top-up names the
# invoice payer, which the database does not tie to the account's.
_HEAD_SEED = f"""
INSERT INTO core.party (id, type) VALUES
    ('{_PARTY_ID}', 'PERSON'), ('{_RATE_PARTY_ID}', 'PERSON'), ('{_PAYER_ID}', 'COMPANY'),
    ('{_MANUAL_PAYER_ID}', 'COMPANY'), ('{_ALIAS_STUDENT_ID}', 'PERSON'), ('{_ACCOUNT_PARTY_ID}', 'PERSON'),
    ('{_INVOICE_PAYER_ID}', 'PERSON'), ('{_CHARGE_STUDENT_ID}', 'PERSON'), ('{_DEFERRED_PAYER_ID}', 'PERSON'),
    ('{_PREPAID_PAYER_ID}', 'COMPANY'), ('{_TOPUP_STUDENT_ID}', 'PERSON');
INSERT INTO billing.calendar_event (id, external_id, starts_at, ends_at, title_subject, title_name, cancelled, reason,
                                    dismissed, changed, last_seen_at) VALUES
    ('{_EVENT_ID}', 'event-a', '2026-11-04 15:00+00', '2026-11-04 17:00+00', 'Mathe', NULL, false, NULL,
     false, false, now()),
    (gen_random_uuid(), 'event-b', '2026-11-05 15:00+00', '2026-11-05 15:50+00', 'Mathe', 'Student B', false,
     'duration', false, false, now());
INSERT INTO billing.lesson (id, student_party_id, subject, starts_at, minutes, rate_cents_per_hour, status, billable,
                            payer_party_id, calendar_event_id) VALUES
    (gen_random_uuid(), '{_PARTY_ID}', 'Mathe', '2026-11-02 15:00+00', 15, 0, 'planned', false, NULL, NULL),
    (gen_random_uuid(), '{_PARTY_ID}', 'Mathe', '2026-11-03 15:00+00', 45, NULL, 'planned', false, NULL, NULL),
    (gen_random_uuid(), '{_PARTY_ID}', 'Mathe', '2026-11-04 15:00+00', 120, 3204, 'held', true, '{_PAYER_ID}',
     '{_EVENT_ID}'),
    ('{_CHARGED_LESSON_ID}', '{_PARTY_ID}', 'Mathe', '2026-11-09 15:00+00', 60, NULL, 'held', true, NULL, NULL),
    ('{_VOIDED_LESSON_ID}', '{_PARTY_ID}', 'Mathe', '2026-11-10 15:00+00', 60, NULL, 'held', true, NULL, NULL);
INSERT INTO billing.invoice (id, payer_party_id, state, sevdesk_contact_id, invoice_date, delivery_from, head_text,
                             foot_text, total_cents, principal_type, principal_id) VALUES
    ('{_INVOICE_ID}', '{_INVOICE_PAYER_ID}', 'created', '1', '2026-11-11', '2026-11-09', 'Head', 'Foot', 0,
     'application', 'operator');
INSERT INTO billing.lesson_charge (id, lesson_id, invoice_id, student_party_id, minutes, rate_cents_per_hour,
                                   rate_source, amount_cents, description, part_name, principal_type, principal_id,
                                   voided_at) VALUES
    (gen_random_uuid(), '{_CHARGED_LESSON_ID}', '{_INVOICE_ID}', '{_CHARGE_STUDENT_ID}', 60, 0, 'lesson', 0, '', '',
     'application', 'operator', now()),
    (gen_random_uuid(), '{_CHARGED_LESSON_ID}', '{_INVOICE_ID}', '{_CHARGE_STUDENT_ID}', 60, 0, 'lesson', 0, '', '',
     'application', 'operator', NULL),
    (gen_random_uuid(), '{_VOIDED_LESSON_ID}', '{_INVOICE_ID}', '{_CHARGE_STUDENT_ID}', 60, 3000, 'default', 3000,
     'Position', 'Mathe-Online', 'application', 'operator', now());
INSERT INTO billing.rate (id, student_party_id, cents_per_hour, valid_from) VALUES
    (gen_random_uuid(), '{_RATE_PARTY_ID}', 0, '2026-11-01'), (gen_random_uuid(), '{_RATE_PARTY_ID}', 4, '2026-12-01');
INSERT INTO billing.manual_payer (party_id) VALUES ('{_MANUAL_PAYER_ID}');
INSERT INTO billing.payer_deferral (payer_party_id, until, principal_type, principal_id)
    VALUES ('{_DEFERRED_PAYER_ID}', '2026-12-24', 'application', 'operator');
INSERT INTO billing.calendar_alias (id, name_normalized, student_party_id) VALUES
    (gen_random_uuid(), 'student b', '{_ALIAS_STUDENT_ID}');
INSERT INTO billing.prepaid_account (id, payer_party_id, opened_on) VALUES
    ('{_PREPAID_ACCOUNT_ID}', '{_PREPAID_PAYER_ID}', '2026-11-01');
INSERT INTO billing.prepaid_entry (id, prepaid_account_id, kind, amount_cents, effective_on, invoice_id, note,
                                   principal_type, principal_id) VALUES
    (gen_random_uuid(), '{_PREPAID_ACCOUNT_ID}', 'topup', 10000, '2026-11-11', '{_INVOICE_ID}', NULL,
     'application', 'operator'),
    (gen_random_uuid(), '{_PREPAID_ACCOUNT_ID}', 'adjustment', -500, '2026-11-12', NULL, 'Synthetic correction',
     'application', 'operator');
INSERT INTO billing.invoice (id, payer_party_id, kind, prepaid_account_id, state, sevdesk_contact_id, invoice_date,
                             delivery_from, head_text, foot_text, total_cents, principal_type, principal_id) VALUES
    ('{_TOPUP_ID}', '{_INVOICE_PAYER_ID}', 'topup', '{_PREPAID_ACCOUNT_ID}', 'created', '1', '2026-11-13',
     '2026-11-13', 'Head', 'Foot', 4000, 'application', 'operator');
INSERT INTO billing.topup_position (id, invoice_id, student_party_id, subject, part_name, minutes,
                                    rate_cents_per_hour, amount_cents, description) VALUES
    (gen_random_uuid(), '{_TOPUP_ID}', '{_TOPUP_STUDENT_ID}', 'Mathe', 'Mathe-Online', 75, 3200, 4000, 'Synthetic');
"""
_JOB_SEED = """
INSERT INTO system.job (id, kind, max_attempts, dedupe_key, status, locked_until) VALUES
    (gen_random_uuid(), 'test.kind', 8, 'k', 'pending', NULL),
    (gen_random_uuid(), 'test.kind', 8, 'k', 'running', now()),
    (gen_random_uuid(), 'test.kind', 8, NULL, 'pending', NULL),
    (gen_random_uuid(), 'test.kind', 8, NULL, 'pending', NULL);
"""
_MAILBOX_SEED = """
INSERT INTO calendar.mailbox (id, address, subscription_id)
    VALUES (gen_random_uuid(), 'Lessons.A@example.org', 'sub-1');
"""


@pytest.fixture(scope="module")
def head_db_url(db_url: str) -> Iterator[str]:
    """A database migrated to head that holds `_HEAD_SEED`, `_JOB_SEED` and `_MAILBOX_SEED`; refusals roll back."""
    with _empty_database(db_url) as url:
        _alembic(url, "upgrade", "head")
        _execute(url, _HEAD_SEED + _JOB_SEED + _MAILBOX_SEED)
        yield url


async def _create_models(url: str) -> None:
    # The tables of today's schemas and of `public`, as `alembic check` with `include_schemas=True` saw them: a
    # test-only model of another schema stays out.
    tables = [
        table for table in Base.metadata.sorted_tables if table.schema is None or table.schema in _APPLICATION_SCHEMAS
    ]
    engine = create_async_engine(url)
    try:
        async with engine.begin() as conn:
            for schema in sorted(_APPLICATION_SCHEMAS):
                await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
            await conn.run_sync(lambda sync_conn: Base.metadata.create_all(sync_conn, tables=tables))
    finally:
        await engine.dispose()


# Known drift: a column whose migrations and model disagree, mapped to its definition at head and in the models, so
# type and nullability stay compared. Empty while the two agree; an entry leaves with the fix that ends its drift.
_KNOWN_DRIFT: dict[tuple[object, ...], tuple[str, str]] = {}


def _without_drift(catalog: list[tuple[object, ...]]) -> tuple[list[tuple[object, ...]], dict[tuple, object]]:
    """The catalog without the known drift, and the drifting rows' definitions."""
    drift = {row[:3]: row[3] for row in catalog if row[:3] in _KNOWN_DRIFT}
    return [row for row in catalog if row[:3] not in _KNOWN_DRIFT], drift


def test_the_schema_at_head_equals_the_models(db_url: str, head_db_url: str) -> None:
    # Fails on a missing or incomplete revision (drift), which the create_all-based tests cannot detect, including
    # check expressions, server defaults, `ON DELETE`, expression indexes and enum labels.
    with _empty_database(db_url) as models_url:
        asyncio.run(_create_models(models_url))
        head, head_drift = _without_drift(_catalog(head_db_url))
        models, models_drift = _without_drift(_catalog(models_url))
    assert head == models
    assert head_drift == {key: at_head for key, (at_head, _) in _KNOWN_DRIFT.items()}
    assert models_drift == {key: in_models for key, (_, in_models) in _KNOWN_DRIFT.items()}


def _lesson(starts_at: str, columns: str, values: str) -> str:
    return (
        f"INSERT INTO billing.lesson (id, student_party_id, subject, starts_at, minutes, {columns}) "
        f"VALUES (gen_random_uuid(), '{_PARTY_ID}', 'Mathe', '{starts_at}', {values})"
    )


_EVENT_INSERT = (
    "INSERT INTO billing.calendar_event (id, external_id, starts_at, ends_at, title_name, cancelled, reason, "
    "dismissed, last_seen_at) VALUES (gen_random_uuid(), '{external_id}', now(), now(), {title_name}, false, {reason}, "
    "{dismissed}, now())"
)
_JOB_INSERT = (
    "INSERT INTO system.job (id, kind, dedupe_key, status, attempts, max_attempts, locked_until, finished_at) "
    "VALUES (gen_random_uuid(), 'test.kind', {})"
)
_CHARGE_INSERT = (
    "INSERT INTO billing.lesson_charge (id, lesson_id, invoice_id, student_party_id, minutes, rate_cents_per_hour, "
    "rate_source, amount_cents, description, part_name, principal_type, principal_id) VALUES (gen_random_uuid(), "
    f"'{{lesson_id}}', '{_INVOICE_ID}', '{_CHARGE_STUDENT_ID}', 60, 0, 'default', {{amount_cents}}, '', '', "
    "'application', 'operator')"
)
_PREPAID_CHARGE_INSERT = (
    "INSERT INTO billing.lesson_charge (id, lesson_id, invoice_id, prepaid_account_id, student_party_id, minutes, "
    "rate_cents_per_hour, rate_source, amount_cents, description, part_name, principal_type, principal_id) VALUES "
    f"(gen_random_uuid(), '{{lesson_id}}', {{invoice_id}}, {{account_id}}, '{_CHARGE_STUDENT_ID}', 60, 0, 'default', "
    "0, '', '', 'application', 'operator')"
)
_MAILBOX_INSERT = "INSERT INTO calendar.mailbox (id, address, subscription_id) VALUES (gen_random_uuid(), {})"
_ENTRY_INSERT = (
    "INSERT INTO billing.prepaid_entry (id, prepaid_account_id, kind, amount_cents, effective_on, invoice_id, note, "
    f"principal_type, principal_id) VALUES (gen_random_uuid(), '{_PREPAID_ACCOUNT_ID}', {{}}, 'application', 'x')"
)


def _title_name_refused(index: int, reason: str, dismissed: str) -> object:
    statement = _EVENT_INSERT.format(
        external_id=f"event-{index}", title_name="'Student B'", reason=reason, dismissed=dismissed
    )
    return pytest.param(statement, "ck_calendar_event_title_name", id=f"title name with reason {reason} {dismissed}")


@pytest.mark.parametrize(
    ("statement", "constraint"),
    [
        # Rule G: quarter hours, rates divisible by four.
        pytest.param(
            f"INSERT INTO billing.rate (id, student_party_id, cents_per_hour, valid_from) "
            f"VALUES (gen_random_uuid(), '{_RATE_PARTY_ID}', 3001, '2027-01-01')",
            "ck_rate_quarter_hour_cents",
            id="rate not divisible by four",
        ),
        pytest.param(
            _lesson("2026-11-06 15:00+00", "rate_cents_per_hour", "50, NULL"),
            "ck_lesson_quarter_hour_minutes",
            id="lesson not a quarter hour",
        ),
        pytest.param(
            _lesson("2026-11-06 15:00+00", "rate_cents_per_hour", "60, 3002"),
            "ck_lesson_quarter_hour_cents",
            id="lesson rate not divisible by four",
        ),
        pytest.param(
            _lesson("2026-11-06 15:00+00", "billable", "60, true"),
            "ck_lesson_billable_status",
            id="billable planned lesson",
        ),
        # The cancellation table (decision AC): one row per way off it.
        *(
            pytest.param(
                _lesson("2026-11-06 15:00+00", f"status, {columns}", f"60, {values}"),
                "ck_lesson_cancellation",
                id=name,
            )
            for name, columns, values in [
                ("family on a held lesson", "cancellation_kind", "'held', 'family'"),
                ("maintainer without a time", "cancellation_kind", "'not_held', 'maintainer'"),
                (
                    "maintainer on a cancelled lesson",
                    "cancellation_kind, cancelled_at",
                    "'cancelled', 'maintainer', now()",
                ),
                ("no-show with a time", "cancellation_kind, cancelled_at", "'cancelled', 'no_show', now()"),
                (
                    "no-show with a channel",
                    "cancellation_kind, cancellation_channel",
                    "'cancelled', 'no_show', 'phone'",
                ),
                ("no-show not held", "cancellation_kind", "'not_held', 'no_show'"),
                ("a time without a kind", "cancelled_at", "'cancelled', now()"),
                ("a channel without a kind", "cancellation_channel", "'cancelled', 'email'"),
            ]
        ),
        # A reason only on a cancelled lesson with a kind (M21); `IN` alone lets a missing kind through.
        *(
            pytest.param(
                _lesson("2026-11-06 15:00+00", f"status, {columns}", f"60, {values}"),
                "ck_lesson_cancellation_reason",
                id=name,
            )
            for name, columns, values in [
                ("a reason without a kind", "cancellation_reason", "'cancelled', 'other'"),
                (
                    "a reason on a lesson not held",
                    "cancellation_kind, cancellation_reason",
                    "'not_held', 'family', 'school'",
                ),
            ]
        ),
        *(
            pytest.param(
                f"INSERT INTO billing.subject_part (sevdesk_account_id, subject_id, part_id) VALUES ({values})",
                constraint,
                id=name,
            )
            for name, values, constraint in [
                ("a link in no account", "-1, 1, 31", "ck_subject_part_account"),
                ("a link to no part", "4711, 1, 0", "ck_subject_part_part"),
            ]
        ),
        # RESTRICT: a party keeps its lessons, rates, paid lessons, mark, aliases, deferral; an occurrence its lesson.
        pytest.param(f"DELETE FROM core.party WHERE id = '{_PARTY_ID}'", "lesson_student_party_id_fkey", id="student"),
        pytest.param(
            f"DELETE FROM core.party WHERE id = '{_RATE_PARTY_ID}'", "rate_student_party_id_fkey", id="rate party"
        ),
        pytest.param(f"DELETE FROM core.party WHERE id = '{_PAYER_ID}'", "lesson_payer_party_id_fkey", id="payer"),
        pytest.param(
            f"DELETE FROM core.party WHERE id = '{_MANUAL_PAYER_ID}'", "manual_payer_party_id_fkey", id="marked payer"
        ),
        pytest.param(
            f"DELETE FROM core.party WHERE id = '{_ALIAS_STUDENT_ID}'",
            "calendar_alias_student_party_id_fkey",
            id="alias student",
        ),
        pytest.param(
            f"DELETE FROM core.party WHERE id = '{_DEFERRED_PAYER_ID}'",
            "payer_deferral_payer_party_id_fkey",
            id="deferred payer",
        ),
        pytest.param(
            f"DELETE FROM billing.calendar_event WHERE id = '{_EVENT_ID}'",
            "lesson_calendar_event_id_fkey",
            id="occurrence with a lesson",
        ),
        # One active charge per lesson (decision O); a charge never loses its lesson - a voided one included (money
        # rule 14) -, its invoice or its student, and an invoice never its payer; no amount below zero.
        pytest.param(
            _CHARGE_INSERT.format(lesson_id=_CHARGED_LESSON_ID, amount_cents=0),
            "uq_lesson_charge_active",
            id="second active charge",
        ),
        pytest.param(
            _PREPAID_CHARGE_INSERT.format(
                lesson_id=_CHARGED_LESSON_ID, invoice_id="NULL", account_id=f"'{_PREPAID_ACCOUNT_ID}'"
            ),
            "uq_lesson_charge_active",
            id="second active charge on the other path",
        ),
        # A charge is on exactly one path: an invoice or a credit account (SFP-1b).
        pytest.param(
            _PREPAID_CHARGE_INSERT.format(
                lesson_id=_VOIDED_LESSON_ID, invoice_id=f"'{_INVOICE_ID}'", account_id=f"'{_PREPAID_ACCOUNT_ID}'"
            ),
            "ck_lesson_charge_target",
            id="charge on both paths",
        ),
        pytest.param(
            _PREPAID_CHARGE_INSERT.format(lesson_id=_VOIDED_LESSON_ID, invoice_id="NULL", account_id="NULL"),
            "ck_lesson_charge_target",
            id="charge on no path",
        ),
        # A refresh stores sevDesk's payment state whole or not at all, and nothing is paid below 0 (SF6-3, PD7).
        *(
            pytest.param(
                f"UPDATE billing.invoice SET {values} WHERE id = '{_INVOICE_ID}'", constraint, id=f"payment: {values}"
            )
            for values, constraint in (
                ("sevdesk_paid_cents = 0", "ck_invoice_payment_read"),
                ("sevdesk_paid_cents = 0, sevdesk_gross_cents = 0", "ck_invoice_payment_read"),
                (
                    "sevdesk_paid_cents = -1, sevdesk_gross_cents = 0, due_on = '2026-11-25'",
                    "ck_invoice_sevdesk_paid_cents",
                ),
            )
        ),
        pytest.param(
            f"DELETE FROM billing.lesson WHERE id = '{_VOIDED_LESSON_ID}'",
            "lesson_charge_lesson_id_fkey",
            id="lesson with a voided charge",
        ),
        pytest.param(
            f"DELETE FROM billing.invoice WHERE id = '{_INVOICE_ID}'",
            "lesson_charge_invoice_id_fkey",
            id="invoice with charges",
        ),
        pytest.param(
            f"DELETE FROM core.party WHERE id = '{_CHARGE_STUDENT_ID}'",
            "lesson_charge_student_party_id_fkey",
            id="charged student",
        ),
        pytest.param(
            f"DELETE FROM core.party WHERE id = '{_INVOICE_PAYER_ID}'",
            "invoice_payer_party_id_fkey",
            id="invoice payer",
        ),
        pytest.param(
            _CHARGE_INSERT.format(lesson_id=_VOIDED_LESSON_ID, amount_cents=-1),
            "ck_lesson_charge_amount_cents",
            id="negative amount",
        ),
        pytest.param(
            _CHARGE_INSERT.format(lesson_id=_VOIDED_LESSON_ID, amount_cents=0).replace("60, 0,", "50, 0,"),
            "ck_lesson_charge_quarter_hour_minutes",
            id="charge not a quarter hour",
        ),
        pytest.param(
            _CHARGE_INSERT.format(lesson_id=_VOIDED_LESSON_ID, amount_cents=0).replace("60, 0,", "60, 3002,"),
            "ck_lesson_charge_quarter_hour_cents",
            id="charge rate not divisible by four",
        ),
        pytest.param(
            "INSERT INTO billing.invoice (id, payer_party_id, state, sevdesk_contact_id, invoice_date, delivery_from, "
            "head_text, foot_text, total_cents, principal_type, principal_id) VALUES (gen_random_uuid(), "
            f"'{_INVOICE_PAYER_ID}', 'pending', '1', '2026-11-11', '2026-11-09', '', '', -1, 'application', 'x')",
            "ck_invoice_total_cents",
            id="negative total",
        ),
        # One open credit account per payer, which keeps its payer; a default top-up of at least a cent (decision T).
        pytest.param(
            f"INSERT INTO billing.prepaid_account (id, payer_party_id, opened_on) "
            f"VALUES (gen_random_uuid(), '{_PREPAID_PAYER_ID}', '2026-12-01')",
            "uq_prepaid_account_payer_open",
            id="second open account",
        ),
        pytest.param(
            f"DELETE FROM core.party WHERE id = '{_PREPAID_PAYER_ID}'",
            "prepaid_account_payer_party_id_fkey",
            id="prepaid payer",
        ),
        pytest.param(
            f"UPDATE billing.prepaid_account SET default_topup_cents = 0 WHERE id = '{_PREPAID_ACCOUNT_ID}'",
            "ck_prepaid_account_default_topup_cents",
            id="no default top-up",
        ),
        pytest.param(
            f"UPDATE billing.prepaid_account SET closed_on = '2026-10-31' WHERE id = '{_PREPAID_ACCOUNT_ID}'",
            "ck_prepaid_account_window",
            id="closed before it opened",
        ),
        # PD12: a top-up's credit names its invoice and is positive; an adjustment has a note - NULL and blank alike.
        pytest.param(
            _ENTRY_INSERT.format("'topup', 3000, '2026-11-11', NULL, NULL"),
            "ck_prepaid_entry_source",
            id="top-up without invoice",
        ),
        pytest.param(
            _ENTRY_INSERT.format(f"'topup', 0, '2026-11-11', '{_INVOICE_ID}', NULL"),
            "ck_prepaid_entry_amount",
            id="top-up of nothing",
        ),
        pytest.param(
            _ENTRY_INSERT.format("'adjustment', 500, '2026-11-11', NULL, NULL"),
            "ck_prepaid_entry_note",
            id="adjustment without note",
        ),
        pytest.param(
            _ENTRY_INSERT.format("'adjustment', 500, '2026-11-11', NULL, '  '"),
            "ck_prepaid_entry_note",
            id="adjustment with blank note",
        ),
        pytest.param(
            _ENTRY_INSERT.format("'adjustment', 500, '2026-11-11', NULL, E' \\t'"),
            "ck_prepaid_entry_note",
            id="adjustment with a tab for a note",
        ),
        # A top-up names its credit account and nothing else does; its positions keep rule G and RESTRICT (SFP-2a).
        pytest.param(
            f"UPDATE billing.invoice SET kind = 'topup' WHERE id = '{_INVOICE_ID}'",
            "ck_invoice_topup_account",
            id="top-up without account",
        ),
        pytest.param(
            f"UPDATE billing.invoice SET prepaid_account_id = '{_PREPAID_ACCOUNT_ID}' WHERE id = '{_INVOICE_ID}'",
            "ck_invoice_topup_account",
            id="lessons invoice with account",
        ),
        pytest.param(
            "UPDATE billing.topup_position SET minutes = 70",
            "ck_topup_position_quarter_hour_minutes",
            id="top-up minutes off the quarter hour",
        ),
        pytest.param(
            "UPDATE billing.topup_position SET rate_cents_per_hour = 3202",
            "ck_topup_position_quarter_hour_cents",
            id="top-up rate off the quarter hour",
        ),
        pytest.param(
            f"DELETE FROM core.party WHERE id = '{_TOPUP_STUDENT_ID}'",
            "topup_position_student_party_id_fkey",
            id="top-up child",
        ),
        pytest.param(
            f"DELETE FROM billing.invoice WHERE id = '{_TOPUP_ID}'",
            "topup_position_invoice_id_fkey",
            id="top-up with positions",
        ),
        # One student per alias, one row per occurrence, one lesson per occurrence.
        pytest.param(
            f"INSERT INTO billing.calendar_alias (id, name_normalized, student_party_id) "
            f"VALUES (gen_random_uuid(), 'student b', '{_PARTY_ID}')",
            "calendar_alias_name_normalized_key",
            id="alias name twice",
        ),
        pytest.param(
            _EVENT_INSERT.format(external_id="event-a", title_name="NULL", reason="NULL", dismissed="false"),
            "calendar_event_external_id_key",
            id="occurrence twice",
        ),
        pytest.param(
            _lesson("2026-11-06 15:00+00", "calendar_event_id", f"60, '{_EVENT_ID}'"),
            "lesson_calendar_event_id_key",
            id="second lesson of an occurrence",
        ),
        pytest.param(
            _EVENT_INSERT.format(external_id="event-e", title_name="NULL", reason="'holiday'", dismissed="false"),
            "ck_calendar_event_reason",
            id="unknown reason",
        ),
        # PD13: a name only while the occurrence waits - never for all-day, phone and first-meeting occurrences, never
        # once it has a lesson (no reason) or is dismissed.
        *(
            _title_name_refused(index, reason, dismissed)
            for index, (reason, dismissed) in enumerate((
                ("'all_day'", "false"),
                ("'phone'", "false"),
                ("'first_meeting'", "false"),
                ("'no_title_pattern'", "false"),
                ("NULL", "false"),
                ("'unmatched'", "true"),
            ))
        ),
        # One pending job per kind and key; a finished job carries `finished_at`, a running one a lease, and no job
        # more attempts than it may make, or fewer than none.
        pytest.param(_JOB_INSERT.format("'k', 'pending', 0, 8, NULL, NULL"), "uq_job_pending_dedupe", id="dedupe"),
        pytest.param(_JOB_INSERT.format("NULL, 'failed', 1, 8, NULL, NULL"), "ck_job_finished", id="failed open"),
        pytest.param(_JOB_INSERT.format("NULL, 'pending', 0, 8, NULL, now()"), "ck_job_finished", id="pending done"),
        pytest.param(_JOB_INSERT.format("NULL, 'running', 1, 8, NULL, NULL"), "ck_job_lease", id="running unleased"),
        pytest.param(_JOB_INSERT.format("NULL, 'pending', 0, 8, now(), NULL"), "ck_job_lease", id="pending leased"),
        pytest.param(_JOB_INSERT.format("NULL, 'pending', 9, 8, NULL, NULL"), "ck_job_attempts", id="too many"),
        pytest.param(_JOB_INSERT.format("NULL, 'pending', -1, 8, NULL, NULL"), "ck_job_attempts", id="negative"),
        pytest.param(_JOB_INSERT.format("NULL, 'pending', 0, 0, NULL, NULL"), "ck_job_attempts", id="no attempt"),
        # A sync state names one of billing's two sources, and a failure one of its codes (decision AJ).
        pytest.param(
            "INSERT INTO billing.sync_state (source, attempted_at) VALUES ('payments', now())",
            "ck_sync_state_source",
            id="unknown sync source",
        ),
        pytest.param(
            "INSERT INTO billing.sync_state (source, attempted_at, failure) "
            "VALUES ('invoice_refresh', now(), 'RuntimeError')",
            "ck_sync_state_failure",
            id="unknown sync failure",
        ),
        # One mailbox per address, whatever its case, and per subscription.
        pytest.param(
            _MAILBOX_INSERT.format("'LESSONS.A@example.ORG', NULL"), "uq_mailbox_address_lower", id="address case"
        ),
        pytest.param(
            _MAILBOX_INSERT.format("'lessons.b@example.org', 'sub-1'"),
            "mailbox_subscription_id_key",
            id="subscription twice",
        ),
        # Every spelling of a login address is one address.
        pytest.param(
            f"INSERT INTO auth.user_account (id, party_id, email) "
            f"VALUES (gen_random_uuid(), '{_ACCOUNT_PARTY_ID}', 'Anna@Example.org')",
            "ck_user_account_email_lowercase",
            id="address not lowercase",
        ),
    ],
)
def test_the_database_refuses_what_the_domain_forbids(head_db_url: str, statement: str, constraint: str) -> None:
    with pytest.raises(asyncpg.exceptions.IntegrityConstraintViolationError) as refused:
        asyncio.run(_execute_rolled_back(head_db_url, statement))
    assert getattr(refused.value, "constraint_name", None) == constraint


# --- MIG-4: one revision down and up again ---


@dataclass(frozen=True)
class _RoundTrip:
    revision: str
    # Data the revision meets, written at the previous revision; the downgrade gives it back unchanged.
    before: str = ""
    # Rows in what the revision adds, written at the revision; the downgrade removes them.
    after: str = ""
    # Tables whose rows the upgrade drops by design: the downgrade restores them empty.
    dropped: frozenset[str] = frozenset()


_BASELINE_PARTY_ID = "eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee"
_BASELINE_CLIENT_ID = "ffffffff-ffff-ffff-ffff-ffffffffffff"
# Written before every round trip, so each one keeps data it does not touch.
_BASELINE_SEED = f"""
INSERT INTO core.party (id, type) VALUES ('{_BASELINE_PARTY_ID}', 'PERSON');
INSERT INTO auth.application_client (id, client_id, name) VALUES ('{_BASELINE_CLIENT_ID}', 'baseline-client', 'Base');
"""

_ROUND_TRIPS = [
    # A client holding a grant that has no mode yet; then a row in every new table, the account's status left to its
    # server default, and a `delegated` grant of the scope the client holds as an `application` grant.
    _RoundTrip(
        "0011_grant_mode_user_accounts",
        before=f"""
        INSERT INTO auth.permission_scope (key, description) VALUES ('crm:read', 'Read the CRM');
        INSERT INTO core.party (id, type) VALUES ('{_PARTY_ID}', 'PERSON');
        INSERT INTO auth.application_client (id, client_id, name) VALUES ('{_CLIENT_ID}', 'seed-client', 'Seed');
        INSERT INTO auth.application_client_scope_grant (application_client_id, scope_key)
            VALUES ('{_CLIENT_ID}', 'crm:read');
        """,
        after=f"""
        INSERT INTO auth.user_account (id, party_id, email)
            VALUES ('{_ACCOUNT_ID}', '{_PARTY_ID}', 'admin@example.org');
        INSERT INTO auth.user_account_role (user_account_id, role) VALUES ('{_ACCOUNT_ID}', 'admin');
        INSERT INTO auth.user_session (id, user_account_id, application_client_id, scope, refresh_token_hash,
                                       expires_at)
            VALUES (gen_random_uuid(), '{_ACCOUNT_ID}', '{_CLIENT_ID}', 'account:self', 'refresh-hash',
                    now() + interval '30 days');
        INSERT INTO auth.user_action_token (id, user_account_id, purpose, token_hash, expires_at, issued_by)
            VALUES (gen_random_uuid(), '{_ACCOUNT_ID}', 'invitation', 'action-hash', now() + interval '7 days', 'cli');
        -- The `delegated` twin fits the new key only if the upgrade backfilled the old grant as `application`.
        INSERT INTO auth.application_client_scope_grant (application_client_id, scope_key, mode)
            VALUES ('{_CLIENT_ID}', 'crm:read', 'delegated');
        """,
    ),
    # An account holding a token of every purpose: the downgrade removes the link code and keeps the other two.
    _RoundTrip(
        "0014_link_code_purpose",
        before=f"""
        INSERT INTO core.party (id, type) VALUES ('{_PARTY_ID}', 'PERSON');
        INSERT INTO auth.user_account (id, party_id) VALUES ('{_ACCOUNT_ID}', '{_PARTY_ID}');
        INSERT INTO auth.user_action_token (id, user_account_id, purpose, token_hash, expires_at, issued_by) VALUES
            (gen_random_uuid(), '{_ACCOUNT_ID}', 'invitation', 'invitation-hash', now() + interval '7 days', 'cli'),
            (gen_random_uuid(), '{_ACCOUNT_ID}', 'password_reset', 'reset-hash', now() + interval '1 day', 'cli');
        """,
        after=f"""
        INSERT INTO auth.user_action_token (id, user_account_id, purpose, token_hash, expires_at, issued_by) VALUES
            (gen_random_uuid(), '{_ACCOUNT_ID}', 'discord_link', 'link-code-hash', now() + interval '1 day', 'cli');
        """,
    ),
    _RoundTrip(
        "0015_billing_lesson_rate",
        before=f"INSERT INTO core.party (id, type) VALUES ('{_PARTY_ID}', 'PERSON');",
        after=f"""
        INSERT INTO billing.lesson (id, student_party_id, subject, starts_at, minutes)
            VALUES (gen_random_uuid(), '{_PARTY_ID}', 'Mathe', '2026-11-02 15:00+00', 60);
        INSERT INTO billing.rate (id, student_party_id, cents_per_hour, valid_from)
            VALUES (gen_random_uuid(), '{_PARTY_ID}', 3200, '2026-11-01');
        """,
    ),
    # Lessons before the payer; then a payer on one of them and a payer marked as billed by hand.
    _RoundTrip(
        "0016_billing_payer",
        before=f"""
        INSERT INTO core.party (id, type) VALUES ('{_PARTY_ID}', 'PERSON'), ('{_PAYER_ID}', 'COMPANY');
        INSERT INTO billing.lesson (id, student_party_id, subject, starts_at, minutes) VALUES
            (gen_random_uuid(), '{_PARTY_ID}', 'Mathe', '2026-11-02 15:00+00', 60),
            (gen_random_uuid(), '{_PARTY_ID}', 'Mathe', '2026-11-03 15:00+00', 60);
        """,
        after=f"""
        UPDATE billing.lesson SET payer_party_id = '{_PAYER_ID}' WHERE starts_at = '2026-11-03 15:00+00';
        INSERT INTO billing.manual_payer (party_id) VALUES ('{_PAYER_ID}');
        """,
    ),
    _RoundTrip(
        "0017_billing_calendar_alias",
        before=f"INSERT INTO core.party (id, type) VALUES ('{_PARTY_ID}', 'PERSON');",
        after=f"""
        INSERT INTO billing.calendar_alias (id, name_normalized, student_party_id)
            VALUES (gen_random_uuid(), 'student b', '{_PARTY_ID}');
        """,
    ),
    # Lessons before the occurrences; then an occurrence linked to one of them.
    _RoundTrip(
        "0018_billing_calendar_event",
        before=f"""
        INSERT INTO core.party (id, type) VALUES ('{_PARTY_ID}', 'PERSON');
        INSERT INTO billing.lesson (id, student_party_id, subject, starts_at, minutes) VALUES
            (gen_random_uuid(), '{_PARTY_ID}', 'Mathe', '2026-11-02 15:00+00', 60),
            (gen_random_uuid(), '{_PARTY_ID}', 'Mathe', '2026-11-05 15:00+00', 60);
        """,
        after=f"""
        INSERT INTO billing.calendar_event (id, external_id, starts_at, ends_at, cancelled, last_seen_at)
            VALUES ('{_EVENT_ID}', 'event-a', '2026-11-02 15:00+00', '2026-11-02 16:00+00', false, now());
        UPDATE billing.lesson SET calendar_event_id = '{_EVENT_ID}' WHERE starts_at = '2026-11-02 15:00+00';
        """,
    ),
    # Synthetic reference data: the upgrade drops whatever the table holds, the downgrade brings back the structure.
    _RoundTrip(
        "0019_retire_geo",
        before="INSERT INTO geo.plz_ort (plz, ort, landkreis, bundesland) VALUES ('00000', 'Town', 'County', 'State')",
        dropped=frozenset({"geo.plz_ort"}),
    ),
    # A fresh or development database: no `skillbot` to rename, and its `knotum-bot` is no rename to undo.
    _RoundTrip(
        "0020_rename_bot_client",
        before=f"""
        INSERT INTO auth.application_client (id, client_id, name) VALUES ('{_BOT_ID}', 'knotum-bot', 'knotum-bot');
        """,
    ),
    _RoundTrip("0021_system_job", after=_JOB_SEED),
    _RoundTrip("0022_calendar_mailbox", after=_MAILBOX_SEED),
    _RoundTrip(
        "0023_billing_lesson_confirmed",
        before=f"""
        INSERT INTO core.party (id, type) VALUES ('{_PARTY_ID}', 'PERSON');
        INSERT INTO billing.lesson (id, student_party_id, subject, starts_at, minutes, status, billable)
            VALUES (gen_random_uuid(), '{_PARTY_ID}', 'Mathe', '2026-11-02 15:00+00', 60, 'held', true);
        """,
    ),
    _RoundTrip(
        "0024_billing_lesson_cancellation",
        before=f"""
        INSERT INTO core.party (id, type) VALUES ('{_PARTY_ID}', 'PERSON');
        INSERT INTO billing.lesson (id, student_party_id, subject, starts_at, minutes, status)
            VALUES (gen_random_uuid(), '{_PARTY_ID}', 'Mathe', '2026-11-02 15:00+00', 60, 'not_held');
        """,
        after="""
        UPDATE billing.lesson
            SET cancellation_kind = 'maintainer', cancelled_at = '2026-11-01 17:30+00', cancellation_channel = 'phone';
        """,
    ),
    _RoundTrip(
        "0025_billing_cancellation_reason",
        before=f"""
        INSERT INTO core.party (id, type) VALUES ('{_PARTY_ID}', 'PERSON');
        INSERT INTO billing.lesson (id, student_party_id, subject, starts_at, minutes, status, cancellation_kind)
            VALUES (gen_random_uuid(), '{_PARTY_ID}', 'Mathe', '2026-11-02 15:00+00', 60, 'cancelled', 'no_show');
        """,
        after="UPDATE billing.lesson SET cancellation_reason = 'emergency';",
    ),
    _RoundTrip(
        "0026_billing_sync_state",
        after="""
        INSERT INTO billing.sync_state (source, succeeded_at, attempted_at, failure, counts)
            VALUES ('calendar_import', now(), now(), NULL, '{"occurrences": 3, "lessons_created": 3}');
        """,
    ),
    # An occurrence the rules gave a lesson turns tentative; the downgrade sets only `tentative` back to no reason, so
    # the narrower check fits again and the all-day occurrence keeps its reason.
    _RoundTrip(
        "0027_billing_tentative_reason",
        before="""
        INSERT INTO billing.calendar_event (id, external_id, starts_at, ends_at, cancelled, reason, last_seen_at) VALUES
            (gen_random_uuid(), 'event-a', '2026-11-02 15:00+00', '2026-11-02 16:00+00', false, NULL, now()),
            (gen_random_uuid(), 'event-b', '2026-11-03 00:00+00', '2026-11-04 00:00+00', false, 'all_day', now());
        """,
        after="UPDATE billing.calendar_event SET reason = 'tentative' WHERE external_id = 'event-a';",
    ),
    # A ticked lesson before the charges; then its invoice and a voided and an active charge of it.
    _RoundTrip(
        "0028_billing_invoice_charge",
        before=f"""
        INSERT INTO core.party (id, type) VALUES ('{_PARTY_ID}', 'PERSON');
        INSERT INTO billing.lesson (id, student_party_id, subject, starts_at, minutes, status, billable)
            VALUES ('{_CHARGED_LESSON_ID}', '{_PARTY_ID}', 'Mathe', '2026-11-02 15:00+00', 60, 'held', true);
        """,
        after=f"""
        INSERT INTO billing.invoice (id, payer_party_id, state, sevdesk_contact_id, invoice_date, delivery_from,
                                     head_text, foot_text, total_cents, principal_type, principal_id)
            VALUES ('{_INVOICE_ID}', '{_PARTY_ID}', 'unknown', '1', '2026-11-03', '2026-11-02', 'Head', 'Foot', 3000,
                    'application', 'operator');
        INSERT INTO billing.lesson_charge (id, lesson_id, invoice_id, student_party_id, minutes, rate_cents_per_hour,
                                           rate_source, amount_cents, description, part_name, principal_type,
                                           principal_id, voided_at, void_reason) VALUES
            (gen_random_uuid(), '{_CHARGED_LESSON_ID}', '{_INVOICE_ID}', '{_PARTY_ID}', 60, 3000, 'student', 3000,
             'Position', 'Mathe-Online', 'application', 'operator', now(), 'failed'),
            (gen_random_uuid(), '{_CHARGED_LESSON_ID}', '{_INVOICE_ID}', '{_PARTY_ID}', 60, 3000, 'student', 3000,
             'Position', 'Mathe-Online', 'application', 'operator', NULL, NULL);
        """,
    ),
    # A payer before the deferrals; then its deferral.
    _RoundTrip(
        "0029_billing_payer_deferral",
        before=f"INSERT INTO core.party (id, type) VALUES ('{_PAYER_ID}', 'COMPANY');",
        after=f"""
        INSERT INTO billing.payer_deferral (payer_party_id, until, principal_type, principal_id)
            VALUES ('{_PAYER_ID}', '2026-12-24', 'application', 'operator');
        """,
    ),
    # A payer before the credit accounts; then its account and an adjustment on it.
    _RoundTrip(
        "0030_billing_prepaid",
        before=f"INSERT INTO core.party (id, type) VALUES ('{_PAYER_ID}', 'COMPANY');",
        after=f"""
        INSERT INTO billing.prepaid_account (id, payer_party_id, opened_on)
            VALUES ('{_PREPAID_ACCOUNT_ID}', '{_PAYER_ID}', '2026-11-01');
        INSERT INTO billing.prepaid_entry (id, prepaid_account_id, kind, amount_cents, effective_on, note,
                                           principal_type, principal_id)
            VALUES (gen_random_uuid(), '{_PREPAID_ACCOUNT_ID}', 'adjustment', 500, '2026-11-02', 'Synthetic',
                    'application', 'operator');
        """,
    ),
    # A lesson charged on an invoice and a credit account before the prepaid charge. A charge on the account makes the
    # downgrade refuse (`test_a_failing_migration_changes_nothing`), so none is written here.
    _RoundTrip(
        "0031_billing_prepaid_charge",
        before=f"""
        INSERT INTO core.party (id, type) VALUES ('{_PARTY_ID}', 'PERSON');
        INSERT INTO billing.lesson (id, student_party_id, subject, starts_at, minutes, status, billable) VALUES
            ('{_CHARGED_LESSON_ID}', '{_PARTY_ID}', 'Mathe', '2026-11-02 15:00+00', 60, 'held', true),
            ('{_VOIDED_LESSON_ID}', '{_PARTY_ID}', 'Mathe', '2026-11-03 15:00+00', 60, 'held', true);
        INSERT INTO billing.invoice (id, payer_party_id, state, sevdesk_contact_id, invoice_date, delivery_from,
                                     head_text, foot_text, total_cents, principal_type, principal_id)
            VALUES ('{_INVOICE_ID}', '{_PARTY_ID}', 'created', '1', '2026-11-03', '2026-11-02', 'Head', 'Foot', 3000,
                    'application', 'operator');
        INSERT INTO billing.lesson_charge (id, lesson_id, invoice_id, student_party_id, minutes, rate_cents_per_hour,
                                           rate_source, amount_cents, description, part_name, principal_type,
                                           principal_id)
            VALUES (gen_random_uuid(), '{_CHARGED_LESSON_ID}', '{_INVOICE_ID}', '{_PARTY_ID}', 60, 3000, 'student',
                    3000, 'Position', 'Mathe-Online', 'application', 'operator');
        INSERT INTO billing.prepaid_account (id, payer_party_id, opened_on)
            VALUES ('{_PREPAID_ACCOUNT_ID}', '{_PARTY_ID}', '2026-11-01');
        """,
    ),
    # An invoice refreshed before the payment state; the revision adds none, so the downgrade keeps it.
    _RoundTrip(
        "0032_billing_invoice_payment",
        before=f"""
        INSERT INTO core.party (id, type) VALUES ('{_PARTY_ID}', 'PERSON');
        INSERT INTO billing.invoice (id, payer_party_id, state, sevdesk_contact_id, invoice_date, delivery_from,
                                     head_text, foot_text, total_cents, sevdesk_invoice_id, sevdesk_status,
                                     sevdesk_total_cents, refreshed_at, principal_type, principal_id)
            VALUES ('{_INVOICE_ID}', '{_PARTY_ID}', 'issued', '1', '2026-11-11', '2026-11-02', 'Head', 'Foot', 4500,
                    '139163750', 200, 4500, now(), 'application', 'operator');
        """,
    ),
    # An open account and one closed on the day it opened; the CHECK holds on both and leaves with the downgrade.
    _RoundTrip(
        "0033_billing_prepaid_close",
        before=f"""
        INSERT INTO core.party (id, type) VALUES ('{_PAYER_ID}', 'COMPANY');
        INSERT INTO billing.prepaid_account (id, payer_party_id, opened_on, closed_on) VALUES
            ('{_PREPAID_ACCOUNT_ID}', '{_PAYER_ID}', '2026-11-01', '2026-11-01'),
            (gen_random_uuid(), '{_PAYER_ID}', '2026-11-01', NULL);
        """,
    ),
    # An invoice before the refresh's columns; then flagged and attempted. Neither is money: the downgrade drops both.
    _RoundTrip(
        "0034_billing_invoice_refresh",
        before=f"""
        INSERT INTO core.party (id, type) VALUES ('{_PARTY_ID}', 'PERSON');
        INSERT INTO billing.invoice (id, payer_party_id, state, sevdesk_contact_id, invoice_date, delivery_from,
                                     head_text, foot_text, total_cents, sevdesk_invoice_id, principal_type,
                                     principal_id)
            VALUES ('{_INVOICE_ID}', '{_PARTY_ID}', 'created', '1', '2026-11-11', '2026-11-02', 'Head', 'Foot', 4500,
                    '139163750', 'application', 'operator');
        """,
        after="UPDATE billing.invoice SET sevdesk_missing = true, refresh_attempted_at = now();",
    ),
    # A lessons invoice before the kind; it takes the default `lessons`, which the downgrade drops with the column.
    _RoundTrip(
        "0035_billing_topup",
        before=f"""
        INSERT INTO core.party (id, type) VALUES ('{_PARTY_ID}', 'PERSON');
        INSERT INTO billing.invoice (id, payer_party_id, state, sevdesk_contact_id, invoice_date, delivery_from,
                                     head_text, foot_text, total_cents, principal_type, principal_id)
            VALUES ('{_INVOICE_ID}', '{_PARTY_ID}', 'created', '1', '2026-11-11', '2026-11-02', 'Head', 'Foot', 4500,
                    'application', 'operator');
        """,
    ),
    # A subject before the links to sevDesk parts; then its link.
    _RoundTrip(
        "0036_billing_subject_part",
        before="INSERT INTO core.subject (title) VALUES ('Mathe');",
        after="""
        INSERT INTO billing.subject_part (sevdesk_account_id, subject_id, part_id)
            SELECT 4711, id, 31 FROM core.subject;
        """,
    ),
]


@pytest.mark.parametrize("trip", _ROUND_TRIPS, ids=lambda trip: trip.revision)
def test_a_downgrade_restores_the_previous_schema_and_keeps_its_data(migration_db_url: str, trip: _RoundTrip) -> None:
    previous = _previous(trip.revision)
    _alembic(migration_db_url, "upgrade", previous)
    _execute(migration_db_url, _BASELINE_SEED + trip.before)
    schema_before = _catalog(migration_db_url)
    data_before = _data(migration_db_url, without=trip.dropped)

    _alembic(migration_db_url, "upgrade", trip.revision)
    schema_at_revision = _catalog(migration_db_url)
    if trip.after:
        _execute(migration_db_url, trip.after)

    _alembic(migration_db_url, "downgrade", previous)
    assert _catalog(migration_db_url) == schema_before
    assert _data(migration_db_url, without=trip.dropped) == data_before

    _alembic(migration_db_url, "upgrade", trip.revision)
    assert _catalog(migration_db_url) == schema_at_revision


# --- MIG-5: data-carrying revisions ---

_REVISION_0011 = "0011_grant_mode_user_accounts"
_REVISION_0019 = "0019_retire_geo"
_REVISION_0020 = "0020_rename_bot_client"

# What 0013_retire_bot meets in production: the bot scopes granted in both modes, a grant of another scope, and a row
# in a bot table.
_SEED_BOT_STATE = f"""
INSERT INTO auth.permission_scope (key, description) VALUES
    ('bot:read', 'Read bot API surface.'), ('bot:write', 'Write bot API surface.'), ('crm:read', 'Read the CRM');
INSERT INTO auth.application_client (id, client_id, name) VALUES
    ('{_BOT_ID}', 'skillbot', 'SkillBot'), ('{_OPERATOR_ID}', 'operator', 'Operator');
INSERT INTO auth.application_client_scope_grant (application_client_id, scope_key, mode) VALUES
    ('{_BOT_ID}', 'bot:read', 'application'),
    ('{_BOT_ID}', 'bot:write', 'application'),
    ('{_OPERATOR_ID}', 'bot:read', 'delegated'),
    ('{_OPERATOR_ID}', 'crm:read', 'delegated');
INSERT INTO bot.job (job_id, kind) VALUES (gen_random_uuid(), 'sync_roles');
"""
_GRANTS = """
SELECT c.client_id, g.scope_key, g.mode::text
FROM auth.application_client_scope_grant g JOIN auth.application_client c ON c.id = g.application_client_id
ORDER BY 1, 2, 3
"""
_SCOPES = "SELECT key, description, active FROM auth.permission_scope ORDER BY key"
# The removals only: 0020_rename_bot_client renames the seeded `skillbot` on the way to head and audits that too.
_REMOVAL_AUDIT = """
SELECT principal_type, principal_id, success, detail FROM auth.auth_audit_log
WHERE event_type = 'scope_grant.removed' ORDER BY detail
"""


def test_retiring_the_bot_schema_removes_its_grants_with_an_audit_row_each(migration_db_url: str) -> None:
    _alembic(migration_db_url, "upgrade", _REVISION_0011)
    schema_at_0011 = _catalog(migration_db_url)
    _execute(migration_db_url, _SEED_BOT_STATE)

    _alembic(migration_db_url, "upgrade", "head")

    assert "bot" not in _schemas(migration_db_url)
    assert _rows(migration_db_url, _GRANTS) == [("operator", "crm:read", "delegated")]
    assert _rows(migration_db_url, _SCOPES) == [("crm:read", "Read the CRM", True)]
    # One entry per deleted grant, worded as revoke_application_client_scope words a removal.
    assert _rows(migration_db_url, _REMOVAL_AUDIT) == [
        ("application", _BOT_ID, True, "Removed scope bot:read in application mode from application client skillbot."),
        (
            "application",
            _OPERATOR_ID,
            True,
            "Removed scope bot:read in delegated mode from application client operator.",
        ),
        ("application", _BOT_ID, True, "Removed scope bot:write in application mode from application client skillbot."),
    ]

    _alembic(migration_db_url, "downgrade", _REVISION_0011)

    # The structure of 0011 and the two scope rows come back - no data, no grant.
    assert _catalog(migration_db_url) == schema_at_0011
    assert _rows(migration_db_url, _SCOPES) == [
        ("bot:read", "Read bot API surface.", True),
        ("bot:write", "Write bot API surface.", True),
        ("crm:read", "Read the CRM", True),
    ]
    assert _rows(migration_db_url, _GRANTS) == [("operator", "crm:read", "delegated")]
    assert _rows(migration_db_url, "SELECT count(*) FROM bot.job") == [(0,)]

    # Upgraded again, there is nothing left to revoke.
    _alembic(migration_db_url, "upgrade", "head")
    assert "bot" not in _schemas(migration_db_url)
    assert len(_rows(migration_db_url, _REMOVAL_AUDIT)) == 3


_BOT_SECRET_ID = "cccccccc-cccc-cccc-cccc-cccccccccccc"
_BOT_SESSION_ID = "dddddddd-dddd-dddd-dddd-dddddddddddd"
_ISSUED_TOKEN_AUDIT = "Issued client credentials token for skillbot."

# What 0020_rename_bot_client meets in production: the bot's client under its old id and name, with grants in both
# modes, a secret, a session, an action token it issued, a Discord link and an audit row - and another client next
# to it.
_SEED_OLD_BOT_CLIENT = f"""
INSERT INTO auth.permission_scope (key, description) VALUES
    ('crm:read', 'Read the CRM'), ('auth:discord-links:read', 'Read Discord links');
INSERT INTO core.party (id, type) VALUES ('{_PARTY_ID}', 'PERSON');
INSERT INTO auth.user_account (id, party_id) VALUES ('{_ACCOUNT_ID}', '{_PARTY_ID}');
INSERT INTO ext.discord_account (discord_id, party_id, is_primary, active) VALUES (123456789012345678, '{_PARTY_ID}',
    true, true);
INSERT INTO auth.application_client (id, client_id, name, description) VALUES
    ('{_BOT_ID}', 'skillbot', 'SkillBot', 'The Discord bot'), ('{_OPERATOR_ID}', 'operator', 'Operator', NULL);
INSERT INTO auth.application_client_scope_grant (application_client_id, scope_key, mode) VALUES
    ('{_BOT_ID}', 'crm:read', 'application'),
    ('{_BOT_ID}', 'auth:discord-links:read', 'application'),
    ('{_BOT_ID}', 'crm:read', 'delegated'),
    ('{_OPERATOR_ID}', 'crm:read', 'delegated');
INSERT INTO auth.application_client_secret (id, application_client_id, secret_hash, label) VALUES
    ('{_BOT_SECRET_ID}', '{_BOT_ID}', 'secret-hash', 'prod');
INSERT INTO auth.user_session (id, user_account_id, application_client_id, scope, refresh_token_hash, expires_at)
    VALUES ('{_BOT_SESSION_ID}', '{_ACCOUNT_ID}', '{_BOT_ID}', 'crm:read', 'refresh-hash', now() + interval '30 days');
INSERT INTO auth.user_action_token (id, user_account_id, purpose, token_hash, expires_at, issued_by)
    VALUES (gen_random_uuid(), '{_ACCOUNT_ID}', 'discord_link', 'link-code-hash', now() + interval '1 day',
            'application:{_BOT_ID}');
INSERT INTO auth.auth_audit_log (id, principal_type, principal_id, event_type, success, detail) VALUES
    (gen_random_uuid(), 'application', '{_BOT_ID}', 'token.issued', true, '{_ISSUED_TOKEN_AUDIT}');
"""
_CLIENTS = "SELECT id::text, client_id, name, description FROM auth.application_client ORDER BY client_id"
# Every child of a client, named by the client's current `client_id`.
_CLIENT_CHILDREN = """
SELECT 'grant', c.client_id, g.scope_key || ' ' || g.mode::text
FROM auth.application_client_scope_grant g JOIN auth.application_client c ON c.id = g.application_client_id
UNION ALL
SELECT 'secret', c.client_id, s.id::text
FROM auth.application_client_secret s JOIN auth.application_client c ON c.id = s.application_client_id
UNION ALL
SELECT 'session', c.client_id, s.id::text
FROM auth.user_session s JOIN auth.application_client c ON c.id = s.application_client_id
UNION ALL
SELECT 'action token', c.client_id, t.purpose::text
FROM auth.user_action_token t JOIN auth.application_client c ON 'application:' || c.id::text = t.issued_by
ORDER BY 1, 2, 3
"""
_AUDIT = "SELECT principal_type, principal_id, event_type, success, detail FROM auth.auth_audit_log ORDER BY created_at"
_DISCORD_LINKS = "SELECT discord_id, party_id::text, active FROM ext.discord_account"


def _bot_children(client_id: str) -> list[tuple[object, ...]]:
    return sorted([
        ("action token", client_id, "discord_link"),
        ("grant", client_id, "auth:discord-links:read application"),
        ("grant", client_id, "crm:read application"),
        ("grant", client_id, "crm:read delegated"),
        ("grant", "operator", "crm:read delegated"),
        ("secret", client_id, _BOT_SECRET_ID),
        ("session", client_id, _BOT_SESSION_ID),
    ])


def _audit_row(detail: str, event_type: str = "application_client.updated") -> tuple[object, ...]:
    return ("application", _BOT_ID, event_type, True, detail)


def test_renaming_the_bot_client_carries_every_child_and_audits_both_ways(migration_db_url: str) -> None:
    _alembic(migration_db_url, "upgrade", _REVISION_0019)
    _execute(migration_db_url, _SEED_OLD_BOT_CLIENT)
    seeded_links = _rows(migration_db_url, _DISCORD_LINKS)

    _alembic(migration_db_url, "upgrade", _REVISION_0020)

    assert _rows(migration_db_url, _CLIENTS) == [
        (_BOT_ID, "knotum-bot", "knotum Bot", "The Discord bot"),
        (_OPERATOR_ID, "operator", "Operator", None),
    ]
    assert _rows(migration_db_url, _CLIENT_CHILDREN) == _bot_children("knotum-bot")
    assert _rows(migration_db_url, _DISCORD_LINKS) == seeded_links
    # History keeps the old name; the rename adds one entry.
    assert _rows(migration_db_url, _AUDIT) == [
        _audit_row(_ISSUED_TOKEN_AUDIT, "token.issued"),
        _audit_row("Renamed application client skillbot to knotum-bot."),
    ]

    _alembic(migration_db_url, "downgrade", _REVISION_0019)

    assert _rows(migration_db_url, _CLIENTS) == [
        (_OPERATOR_ID, "operator", "Operator", None),
        (_BOT_ID, "skillbot", "SkillBot", "The Discord bot"),
    ]
    assert _rows(migration_db_url, _CLIENT_CHILDREN) == _bot_children("skillbot")
    assert _rows(migration_db_url, _DISCORD_LINKS) == seeded_links
    assert _rows(migration_db_url, _AUDIT)[2:] == [_audit_row("Renamed application client knotum-bot to skillbot.")]


# One lesson of every kind 0023 meets, each changed at its own time.
_LESSON_KINDS = f"""
INSERT INTO core.party (id, type) VALUES ('{_PARTY_ID}', 'PERSON');
INSERT INTO billing.lesson (id, student_party_id, subject, starts_at, minutes, status, billable, updated_at) VALUES
    (gen_random_uuid(), '{_PARTY_ID}', 'Mathe', '2026-11-02 15:00+00', 60, 'planned', false, '2026-11-02 09:00+00'),
    (gen_random_uuid(), '{_PARTY_ID}', 'Mathe', '2026-11-03 15:00+00', 60, 'held', true, '2026-11-03 18:00+00'),
    (gen_random_uuid(), '{_PARTY_ID}', 'Mathe', '2026-11-04 15:00+00', 60, 'held', false, '2026-11-04 18:00+00'),
    (gen_random_uuid(), '{_PARTY_ID}', 'Mathe', '2026-11-05 15:00+00', 60, 'cancelled', true, '2026-11-05 18:00+00'),
    (gen_random_uuid(), '{_PARTY_ID}', 'Mathe', '2026-11-06 15:00+00', 60, 'cancelled', false, '2026-11-06 18:00+00'),
    (gen_random_uuid(), '{_PARTY_ID}', 'Mathe', '2026-11-07 15:00+00', 60, 'not_held', false, '2026-11-07 18:00+00');
"""


def test_the_confirmation_backfill_stamps_what_a_person_decided_and_leaves_an_imported_cancellation(
    migration_db_url: str,
) -> None:
    _alembic(migration_db_url, "upgrade", _previous("0023_billing_lesson_confirmed"))
    _execute(migration_db_url, _LESSON_KINDS)

    _alembic(migration_db_url, "upgrade", "0023_billing_lesson_confirmed")

    stamps = "SELECT status::text, billable, confirmed_at = updated_at FROM billing.lesson ORDER BY starts_at"
    assert _rows(migration_db_url, stamps) == [
        ("planned", False, None),
        ("held", True, True),
        ("held", False, True),
        ("cancelled", True, True),
        ("cancelled", False, None),
        ("not_held", False, True),
    ]


_STRAY_TABLE = "CREATE TABLE {}.stray (id integer PRIMARY KEY)"


@pytest.mark.parametrize(
    ("start", "seed", "target", "error"),
    [
        # One transaction: neither 0012 nor 0013 happens, and every grant, scope, row and table stays.
        pytest.param(
            _REVISION_0011,
            f"{_SEED_BOT_STATE}; {_STRAY_TABLE.format('bot')}",
            "head",
            "cannot drop schema bot because other objects depend on it",
            id="unknown table in the bot schema",
        ),
        pytest.param(
            "0018_billing_calendar_event",
            "INSERT INTO geo.plz_ort (plz, ort, landkreis, bundesland) VALUES ('00000', 'Town', 'County', 'State'); "
            f"{_STRAY_TABLE.format('geo')}",
            _REVISION_0019,
            "cannot drop schema geo because other objects depend on it",
            id="unknown table in the geo schema",
        ),
        pytest.param(
            _REVISION_0019,
            f"{_SEED_OLD_BOT_CLIENT}; INSERT INTO auth.application_client (id, client_id, name) "
            "VALUES (gen_random_uuid(), 'knotum-bot', 'x')",
            _REVISION_0020,
            "application_client_client_id_key",
            id="knotum-bot next to skillbot",
        ),
        # A charge on a credit account, voided or not, is never deleted (money rule 5): the downgrade refuses.
        pytest.param(
            "0031_billing_prepaid_charge",
            f"""
            INSERT INTO core.party (id, type) VALUES ('{_PARTY_ID}', 'PERSON');
            INSERT INTO billing.lesson (id, student_party_id, subject, starts_at, minutes, status, billable)
                VALUES ('{_CHARGED_LESSON_ID}', '{_PARTY_ID}', 'Mathe', '2026-11-02 15:00+00', 60, 'held', true);
            INSERT INTO billing.prepaid_account (id, payer_party_id, opened_on)
                VALUES ('{_PREPAID_ACCOUNT_ID}', '{_PARTY_ID}', '2026-11-01');
            INSERT INTO billing.lesson_charge (id, lesson_id, prepaid_account_id, student_party_id, minutes,
                                               rate_cents_per_hour, rate_source, amount_cents, description, part_name,
                                               principal_type, principal_id, voided_at, void_reason)
                VALUES (gen_random_uuid(), '{_CHARGED_LESSON_ID}', '{_PREPAID_ACCOUNT_ID}', '{_PARTY_ID}', 60, 3000,
                        'default', 3000, '', '', 'application', 'operator', now(), 'removed');
            """,
            "0030_billing_prepaid",
            "Downgrade refused: 1 lesson charges on credit accounts",
            id="downgrade past a charge on a credit account",
        ),
        # The payment state read from sevDesk is never dropped silently: the downgrade refuses.
        pytest.param(
            "0032_billing_invoice_payment",
            f"""
            INSERT INTO core.party (id, type) VALUES ('{_PARTY_ID}', 'PERSON');
            INSERT INTO billing.invoice (id, payer_party_id, state, sevdesk_contact_id, invoice_date, delivery_from,
                                         head_text, foot_text, total_cents, sevdesk_status, sevdesk_paid_cents,
                                         sevdesk_gross_cents, due_on, principal_type, principal_id)
                VALUES ('{_INVOICE_ID}', '{_PARTY_ID}', 'issued', '1', '2026-11-11', '2026-11-02', 'Head', 'Foot',
                        4500, 750, 2000, 4500, '2026-11-25', 'application', 'operator');
            """,
            "0031_billing_prepaid_charge",
            "Downgrade refused: 1 invoices hold a payment state read from sevDesk",
            id="downgrade past a stored payment state",
        ),
        # A top-up and its positions are never deleted (money rule 14's spirit, PD9): the downgrade refuses.
        pytest.param(
            "0035_billing_topup",
            f"""
            INSERT INTO core.party (id, type) VALUES ('{_PARTY_ID}', 'PERSON'), ('{_PAYER_ID}', 'COMPANY');
            INSERT INTO billing.prepaid_account (id, payer_party_id, opened_on)
                VALUES ('{_PREPAID_ACCOUNT_ID}', '{_PAYER_ID}', '2026-11-01');
            INSERT INTO billing.invoice (id, payer_party_id, kind, prepaid_account_id, state, sevdesk_contact_id,
                                         invoice_date, delivery_from, head_text, foot_text, total_cents,
                                         principal_type, principal_id)
                VALUES ('{_TOPUP_ID}', '{_PAYER_ID}', 'topup', '{_PREPAID_ACCOUNT_ID}', 'pending', '1',
                        '2026-11-13', '2026-11-13', 'Head', 'Foot', 6000, 'application', 'operator');
            INSERT INTO billing.topup_position (id, invoice_id, student_party_id, subject, part_name, minutes,
                                                rate_cents_per_hour, amount_cents, description)
                VALUES (gen_random_uuid(), '{_TOPUP_ID}', '{_PARTY_ID}', 'Mathe', 'Mathe-Online', 120, 3000, 6000,
                        'Synthetic');
            """,
            "0034_billing_invoice_refresh",
            "Downgrade refused: 1 top-up invoices and 1 top-up positions",
            id="downgrade past a top-up",
        ),
    ],
)
def test_a_failing_migration_changes_nothing(
    migration_db_url: str, start: str, seed: str, target: str, error: str
) -> None:
    """A target right before ``start`` is a downgrade, any other an upgrade."""
    _alembic(migration_db_url, "upgrade", start)
    _execute(migration_db_url, seed)
    schema_before = _catalog(migration_db_url)
    data_before = _data(migration_db_url)

    command = "downgrade" if target == _previous(start) else "upgrade"
    refused = _alembic_result(migration_db_url, command, target)

    assert refused.returncode != 0
    assert error in refused.stderr
    assert _catalog(migration_db_url) == schema_before
    assert _data(migration_db_url) == data_before
