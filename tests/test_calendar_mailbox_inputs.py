"""The calendar arc's pure vocabulary (calendar-categories spec, P0-5): the job keys and the address shape."""

import uuid

import pytest

from app.integrations.graph.config import MAILBOX_ADDRESS
from app.services.calendar import jobs
from app.services.calendar.mailboxes import MAX_ADDRESS_LENGTH, require_mailbox_address

MAILBOX_ID = uuid.UUID("6f1d3b5a-7c9e-4a2b-8d4f-1e3a5c7b9d0f")
EVENT_ID = "AAMkAGI2THVSAAA="


def test_a_mailbox_job_is_keyed_by_the_mailbox_and_holds_its_id_only():
    job = jobs.mailbox_job(MAILBOX_ID)

    assert job.dedupe_key == str(MAILBOX_ID)
    assert job.payload == {"mailbox_id": str(MAILBOX_ID)}


def test_an_event_job_is_keyed_by_mailbox_and_event_and_holds_the_two_ids_only():
    job = jobs.event_job(MAILBOX_ID, EVENT_ID)

    assert job.dedupe_key == f"{MAILBOX_ID}:{EVENT_ID}"
    assert job.payload == {"mailbox_id": str(MAILBOX_ID), "event_id": EVENT_ID}


def test_the_kinds_are_the_arcs_four():
    assert (jobs.TAG_EVENT, jobs.ENSURE_MAILBOX, jobs.RENEW_SUBSCRIPTION, jobs.SYNC) == (
        "calendar.tag_event",
        "calendar.ensure_mailbox",
        "calendar.renew_subscription",
        "calendar.sync",
    )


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
    ],
)
def test_an_address_too_long_with_a_line_break_or_a_fragment_mark_is_refused(address: str):
    with pytest.raises(ValueError, match="^Value must be one e-mail address$"):
        require_mailbox_address(address)
