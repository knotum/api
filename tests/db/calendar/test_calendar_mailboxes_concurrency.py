"""Mailboxes across real transactions: a racing add of the same address answers by a service rule, never as a 500.

These tests commit, so they cannot run on the rolled-back ``session`` fixture; the fixture clears ``calendar.mailbox``
and ``system.job`` before and after, as the job queue's own concurrency tests do.
"""

import asyncio
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import delete, func, select

from app.core.db import Database
from app.core.db.models import Job, JobStatus, Mailbox
from app.services.calendar import jobs, mailboxes
from app.services.calendar.errors import MailboxAlreadyExistsError

pytestmark = pytest.mark.db


@pytest.fixture
async def clean(db: Database) -> AsyncIterator[None]:
    async with db.session() as cleanup:
        await cleanup.execute(delete(Job))
        await cleanup.execute(delete(Mailbox))
    try:
        yield
    finally:
        async with db.session() as cleanup:
            await cleanup.execute(delete(Job))
            await cleanup.execute(delete(Mailbox))


async def test_an_overlapping_add_of_another_spelling_waits_and_then_is_mailbox_already_exists(db: Database, clean):
    first, second = db.session_factory(), db.session_factory()
    try:
        # The first request has stored the mailbox and its job but not committed yet ...
        await mailboxes.create_mailbox(first, address="Race.Lessons@example.org")
        # ... when another spelling of the address arrives: it waits on the unique index.
        pending = asyncio.create_task(mailboxes.create_mailbox(second, address="race.lessons@EXAMPLE.org"))
        await asyncio.sleep(0.5)
        assert not pending.done(), "the second add waits for the first"

        await first.commit()
        with pytest.raises(MailboxAlreadyExistsError) as conflict:
            await asyncio.wait_for(pending, timeout=10)
        assert "race" not in f"{conflict.value} {conflict.value!r}".casefold()
        await second.commit()
    finally:
        await first.close()
        await second.close()

    async with db.session(write=False) as check:
        stored = list(await check.scalars(select(Mailbox)))
        kinds = await check.scalar(select(func.count()).select_from(Job).where(Job.kind == jobs.ENSURE_MAILBOX))
    assert [mailbox.address for mailbox in stored] == ["Race.Lessons@example.org"]
    assert kinds == 1


async def test_an_overlapping_change_waits_for_the_row_lock_and_compares_with_what_the_first_wrote(db: Database, clean):
    """Without the lock the second change would compare with the stale `active: true`, see nothing to change and
    leave the mailbox switched off."""
    async with db.session() as setup:
        mailbox_id = (await mailboxes.create_mailbox(setup, address="race.change@example.org")).id

    first, second = db.session_factory(), db.session_factory()
    try:
        # The first request has switched the mailbox off but not committed yet ...
        await mailboxes.update_mailbox(first, mailbox_id, active=False)
        # ... when a request to switch it on arrives: it waits on the row lock.
        pending = asyncio.create_task(mailboxes.update_mailbox(second, mailbox_id, active=True))
        await asyncio.sleep(0.5)
        assert not pending.done(), "the second change waits for the first"

        await first.commit()
        answered = await asyncio.wait_for(pending, timeout=10)
        assert answered.active is True
        await second.commit()
    finally:
        await first.close()
        await second.close()

    async with db.session(write=False) as check:
        stored = await check.scalar(select(Mailbox.active).where(Mailbox.id == mailbox_id))
        pending_jobs = await check.scalar(
            select(func.count())
            .select_from(Job)
            .where(Job.kind == jobs.ENSURE_MAILBOX, Job.dedupe_key == str(mailbox_id), Job.status == JobStatus.PENDING)
        )
    assert stored is True
    assert pending_jobs == 1
