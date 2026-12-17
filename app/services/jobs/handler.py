"""What a job's handler is (calendar-categories spec, "Layers"): the worker in ``app/workers/jobs.py`` maps a kind to
one, and a domain that brings a kind brings its handler."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Protocol

from app.core.config import Settings
from app.core.db import Database

from .queue import JOB_LEASE

HANDLER_TIMEOUT = JOB_LEASE - timedelta(minutes=2)
"""How long the worker lets a handler run (``app/workers/jobs.py``): below the lease, with room for recording the
outcome, so a handler never outlives its claim. Here, so a handler that must stop in time can count on it."""


@dataclass(frozen=True, slots=True)
class JobContext:
    """What a handler works with. Its writes are its own: it opens its own sessions on ``database``, apart from the
    queue's - the worker records the job's outcome in a transaction of its own afterwards."""

    database: Database
    settings: Settings


class Handler(Protocol):
    """Works one job of its kind. Returning succeeds the job; raising is a failed attempt (decision E), labelled by
    the exception's class and an integer ``status`` it carries, delayed by a ``retry_after`` in whole seconds - never
    by its message. A handler that succeeds with a finding returns its label - a fixed word such as
    ``ExceptionCategoryChanged``, never data (``REPORT_LABEL`` in ``app/workers/jobs.py``) - and the worker reports it
    after recording the success, at most once: a stop, a crash, a ``HandlerTimeout`` or a ``succeed`` that fails before
    the report leaves it unreported, and the job's next run must not count on finding it again.

    A handler never blocks the event loop: sync or CPU-bound work goes to ``asyncio.to_thread``. A blocked loop starves
    the worker's beat, and a stale beat takes the API container down with ``/health``. It lets ``CancelledError``
    propagate - the worker cancels it at its timeout and at a stop - and it is safe to repeat: a stop, a lease that
    passed and a retry all run it again."""

    async def __call__(self, context: JobContext, payload: Mapping[str, Any]) -> str | None: ...
