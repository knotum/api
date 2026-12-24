"""How current billing's copies are (billing spec, "Sync status", decision AJ).

``record_sync`` is the one writer of ``billing.sync_state``: the import job records every run - a failure in a
session of its own, after the import's transaction rolled back - and ``POST /calendar/import`` a success, in the
request's transaction; the refresh job (``refresh_invoices_job`` in ``jobs.py``) records every run for
``invoice_refresh`` in its last transaction. ``POST /invoices/{invoice_id}/refresh`` reads one invoice and records no
run. ``sync_status`` answers every source, one that never ran with ``None`` times. A row holds
counts and a failure's code only: never a message, an id or a name.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db.models import SyncFailure, SyncSource, SyncState


@dataclass(frozen=True)
class SyncStatus:
    """One source's state as ``GET /sync-status`` answers it."""

    source: SyncSource
    succeeded_at: datetime | None
    attempted_at: datetime | None
    failure: SyncFailure | None
    counts: Mapping[str, int] | None


async def record_sync(
    session: AsyncSession,
    source: SyncSource,
    *,
    now: datetime,
    counts: Mapping[str, int] | None = None,
    failure: SyncFailure | None = None,
) -> bool:
    """Record a run of ``source`` that started at ``now``: a success with its ``counts``, or - with ``failure`` - a
    failing run by its code, which keeps the last success and its counts. Returns whether the run starts an outage:
    it failed, and the run before it did not - or there was none, so a source that fails from its first run on is
    reported too. The next success ends the outage.

    The row is locked first, so two runs record one after the other and each sees the other's outcome. A run that
    started before the recorded success - a job's read that overlapped a route's import - changes nothing: the newer
    success says more."""
    await session.execute(
        insert(SyncState).values(source=source, attempted_at=now).on_conflict_do_nothing(index_elements=["source"])
    )
    state = (
        await session.scalars(
            select(SyncState)
            .where(SyncState.source == source)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).one()
    failing_before = state.failure is not None
    if state.succeeded_at is not None and now < state.succeeded_at:
        return False
    state.attempted_at = now
    if failure is None:
        state.succeeded_at, state.failure, state.counts = now, None, dict(counts or {})
    else:
        state.failure = failure
    await session.flush()
    return failure is not None and not failing_before


async def sync_status(session: AsyncSession) -> list[SyncStatus]:
    """Every source, in the order of ``SyncSource``; one without a row answers ``None`` times, failure and counts."""
    rows = {row.source: row for row in await session.scalars(select(SyncState))}
    return [
        SyncStatus(source, None, None, None, None)
        if (row := rows.get(source)) is None
        else SyncStatus(
            source,
            row.succeeded_at,
            row.attempted_at,
            None if row.failure is None else SyncFailure(row.failure),
            row.counts,
        )
        for source in SyncSource
    ]
