"""Domain errors of the calendar services: the closed catalog of the calendar-categories spec ("Design").

Each class derives from a category of the taxonomy in ``app/core/errors.py``, which decides its HTTP status, and gets
its ``code`` from the class name. No message repeats an address: an error names a mailbox by its id.
"""

from app.core.errors import ConflictError, NotFoundError


class MailboxNotFoundError(NotFoundError):
    """No mailbox exists for the requested mailbox_id."""

    message = "Mailbox not found"


class MailboxAlreadyExistsError(ConflictError):
    """A mailbox with the same address exists, compared case-insensitively (``uq_mailbox_address_lower``)."""

    message = "A mailbox with this address already exists"
