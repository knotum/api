"""The job kinds of the calendar arc and how each kind's ``dedupe_key`` is built (calendar-categories spec, "Design").

A kind and a key determine the payload (``NewJob`` in ``app/services/jobs/queue.py``): the key holds the mailbox id
and, for ``TAG_EVENT``, Graph's event id, and the payload holds the same ids. A key is never logged.
"""

import uuid
from datetime import timedelta

from app.services.jobs.queue import NewJob

TAG_EVENT = "calendar.tag_event"
ENSURE_MAILBOX = "calendar.ensure_mailbox"
RENEW_SUBSCRIPTION = "calendar.renew_subscription"
SYNC = "calendar.sync"

# Decision D: a `TAG_EVENT` job is due `TAG_DELAY` after the last notification for its event, at most
# `TAG_MAX_DELAY` after the first - the `delay` and `max_delay` of `enqueue_many`.
TAG_DELAY = timedelta(seconds=10)
TAG_MAX_DELAY = timedelta(seconds=60)

# Decision Q: a new `SYNC` round asks for the window from `SYNC_WINDOW_BEFORE` back to `SYNC_WINDOW_AFTER` ahead;
# a stored round that began more than `SYNC_WINDOW_MAX_AGE` ago - its window start lies more than `SYNC_WINDOW_MAX_AGE`
# plus `SYNC_WINDOW_BEFORE` back - is not continued: a new round begins.
SYNC_WINDOW_BEFORE = timedelta(days=7)
SYNC_WINDOW_AFTER = timedelta(days=365)
SYNC_WINDOW_MAX_AGE = timedelta(days=30)

# Decision S: a subscription is created or renewed to end `SUBSCRIPTION_LIFETIME` from then - below Graph's maximum
# of 10,080 minutes - and its `RENEW_SUBSCRIPTION` job is due `RENEW_AHEAD` before it ends.
SUBSCRIPTION_LIFETIME = timedelta(days=6)
RENEW_AHEAD = timedelta(days=3)


def mailbox_job(mailbox_id: uuid.UUID) -> NewJob:
    """A job of ``ENSURE_MAILBOX``, ``RENEW_SUBSCRIPTION`` or ``SYNC``: one pending job per kind and mailbox."""
    return NewJob({"mailbox_id": str(mailbox_id)}, dedupe_key=str(mailbox_id))


def event_job(mailbox_id: uuid.UUID, event_id: str) -> NewJob:
    """A job of ``TAG_EVENT``: one pending job per mailbox and event. The mailbox id has a fixed length, so the key
    cannot be read two ways."""
    return NewJob({"mailbox_id": str(mailbox_id), "event_id": event_id}, dedupe_key=f"{mailbox_id}:{event_id}")
