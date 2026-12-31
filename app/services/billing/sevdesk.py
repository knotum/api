"""sevDesk for the billing services: the one place a client is chosen, and the one translation of its errors (billing
spec, "sevDesk in ``dry_run`` and without a token", "Errors from an integration").

``sevdesk_connect`` picks the client from the settings: the fake in ``SEVDESK__MODE=fake``, the real one otherwise.
The real one refuses without a token, so a missing token selects nothing - every call is ``sevdesk_refused``.
``sevdesk_account_id`` names the account whose subject links count, from the same settings.
``translated`` turns an integration error into the catalog's ``UpstreamError``: a refusal - mode, allowlist, token or
identity said no, nothing was sent - is ``SevdeskRefusedError``, every other failure of a read
``SevdeskUnavailableError``. The create's ``saveInvoice`` is never translated: its outcome is stored on the invoice
(``invoice_create.py``). No message, log line or chained cause carries the remote system's text, an id or a name.
"""

from collections.abc import AsyncGenerator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Protocol

from app.core.logging import get_logger
from app.integrations.config import IntegrationMode
from app.integrations.errors import IntegrationError, IntegrationRefusedError
from app.integrations.sevdesk.client import SevdeskClient
from app.integrations.sevdesk.config import SevdeskSettings
from app.integrations.sevdesk.fake import FAKE_ACCOUNT_ID, FakeSevdeskClient
from app.integrations.sevdesk.invoices import InvoiceDraft
from app.integrations.sevdesk.models import Contact, Invoice, InvoicePosition, Part, SavedInvoice
from app.integrations.transport import InnerTransport, PlannedRequest

from .errors import SevdeskRefusedError, SevdeskUnavailableError

logger = get_logger(__name__)


class SevdeskApi(Protocol):
    """The calls of sevDesk the billing services make: ``SevdeskClient``'s, and the fake's - reads, and the one write,
    ``saveInvoice``, which creates a draft."""

    @property
    def plans_writes(self) -> bool:
        """Whether a write returns its planned request instead of leaving (``dry_run``)."""
        ...

    @property
    def account_id(self) -> int:
        """The confirmed account's id."""
        ...

    @property
    def hour_unit_id(self) -> int | None: ...

    @property
    def contact_person_id(self) -> int | None: ...

    @property
    def writes_in_process(self) -> bool:
        """Whether a saved draft exists only in this process (the fake of ``SEVDESK__MODE=fake``)."""
        ...

    async def parts(self) -> list[Part]: ...

    async def get_contact(self, contact_id: int) -> Contact | None: ...

    async def invoices_by_number(self, invoice_number: str) -> list[Invoice]: ...

    async def contact_invoices(self, contact_id: int) -> list[Invoice]: ...

    async def get_invoice(self, invoice_id: int) -> Invoice | None: ...

    async def invoice_positions(self, invoice_id: int) -> list[InvoicePosition]: ...

    async def save_invoice(self, draft: InvoiceDraft) -> SavedInvoice | PlannedRequest: ...


type SevdeskConnect = Callable[[], AbstractAsyncContextManager[SevdeskApi]]
"""A sevDesk client for one block - the real one after its identity check, or the fake; raises an
``IntegrationError``."""


def sevdesk_connect(settings: SevdeskSettings, *, transport: InnerTransport | None = None) -> SevdeskConnect:
    """sevDesk from the settings: the fake client exactly in the mode ``fake``, else the real one, which confirms the
    account on every connect. Building it reads nothing."""
    if settings.mode is IntegrationMode.FAKE:
        return lambda: FakeSevdeskClient.connect(settings)
    return lambda: SevdeskClient.connect(settings, transport=transport)


def sevdesk_account_id(settings: SevdeskSettings) -> int | None:
    """The account whose subject links a read takes (``linked_parts``): the expected one, which every connect
    confirms; the fake's own in the mode ``fake``; ``None`` while none is configured."""
    return FAKE_ACCOUNT_ID if settings.mode is IntegrationMode.FAKE else settings.expected_account_id


@asynccontextmanager
async def translated(event: str) -> AsyncGenerator[None]:
    """Translate an integration error raised in the block ("Errors from an integration"); ``event`` names the log
    line (``<event>_refused``, ``<event>_unavailable``), which holds the error's class and status only."""
    try:
        yield
    except IntegrationRefusedError as exc:  # the identity check's IdentityCheckError included
        # No chaining and no text of the cause: it may carry account ids or the remote system's message.
        logger.warning(f"{event}_refused", error=type(exc).__name__, status=exc.status)
        raise SevdeskRefusedError(f"The sevDesk call was refused ({type(exc).__name__})") from None
    except IntegrationError as exc:
        logger.warning(f"{event}_unavailable", error=type(exc).__name__, status=exc.status)
        raise SevdeskUnavailableError(f"The sevDesk read failed ({type(exc).__name__})") from None
