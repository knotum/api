"""The calendar arc's pure vocabulary (calendar-categories spec, P0-5): the job keys and the address shape."""

import uuid

import pytest
from pydantic import ValidationError

from app.api.v1.calendar.schemas import MailboxUpdateRequest
from app.integrations.graph.config import MAILBOX_ADDRESS
from app.services.calendar import jobs
from app.services.calendar.mailboxes import MAX_ADDRESS_LENGTH, require_mailbox_address
from app.services.jobs.queue import NewJob

MAILBOX_ID = uuid.UUID("6f1d3b5a-7c9e-4a2b-8d4f-1e3a5c7b9d0f")
EVENT_ID = "AAMkAGI2THVSAAA="


@pytest.mark.parametrize(
    ("job", "key", "payload"),
    [
        (jobs.mailbox_job(MAILBOX_ID), str(MAILBOX_ID), {"mailbox_id": str(MAILBOX_ID)}),
        (
            jobs.event_job(MAILBOX_ID, EVENT_ID),
            f"{MAILBOX_ID}:{EVENT_ID}",
            {"mailbox_id": str(MAILBOX_ID), "event_id": EVENT_ID},
        ),
    ],
    ids=["mailbox", "event"],
)
def test_a_calendar_job_is_keyed_by_its_ids_and_holds_them_only(job: NewJob, key: str, payload: dict[str, str]):
    assert (job.dedupe_key, job.payload) == (key, payload)


@pytest.mark.parametrize(
    "address",
    [
        "lessons@example.org",
        "Lessons.A@Example.ORG",
        "first.last+tag@mail.example-school.de",
        "a!$&'*+=^_`{|}~-z@x1.io",
        f"{'a' * (MAX_ADDRESS_LENGTH - len('@example.org'))}@example.org",
    ],
)
def test_an_ascii_dot_atom_address_passes_and_fits_the_graph_settings(address: str):
    """What a mailbox accepts, ``GRAPH__MAILBOX`` would accept too: the Graph client takes either."""
    assert require_mailbox_address(address) == address
    assert MAILBOX_ADDRESS.fullmatch(address)


@pytest.mark.parametrize(
    "address",
    [
        f"{'a' * (MAX_ADDRESS_LENGTH - len('@example.org') + 1)}@example.org",
        "lessons@example.org\n",
        "lessons#a@example.org",
        "lessons",
        "lessons@",
        "@lessons.example.org",
        "lessons@a@example.org",
        "lessons zoo@example.org",
        "lessons/zoo@example.org",
        "lessons@example.org?zoo",
        "lessons%40@example.org",
        "lessons\x01@example.org",
        # ASCII only: each of these is another spelling of an ASCII address, or none Postgres' `lower()` compares
        # reliably.
        "lessons@straße.example.org",
        "ｌessons@example.org",
        "lessons@İstanbul.example.org",
        # The dot-atom shape.
        "lessons@example.org.",
        'les"sons@example.org',
        "lessons..zoo@example.org",
        ".lessons@example.org",
        "lessons@-example.org",
        "lessons@example",
    ],
)
def test_an_address_that_is_no_ascii_dot_atom_address_is_refused_without_repeating_it(address: str):
    with pytest.raises(ValueError, match="^Value must be one e-mail address$"):
        require_mailbox_address(address)


def test_active_is_a_strict_boolean():
    """A string is no boolean: lax validation would read ``"false"`` as one; the route answers 422 (CAL-11)."""
    with pytest.raises(ValidationError):
        MailboxUpdateRequest.model_validate({"active": "false"})
