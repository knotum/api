"""sevDesk for the billing services: the one place a client is chosen, and the one translation of its errors (billing
spec, "sevDesk in ``dry_run`` and without a token", "Errors from an integration").

``sevdesk_connect`` picks the client from the settings: the fake in ``SEVDESK__MODE=fake``, the real one otherwise.
The real one refuses without a token, so a missing token selects nothing - every call is ``sevdesk_refused``.
``part_ids`` reads the parts' configuration the same way.
``translated`` turns an integration error into the catalog's ``UpstreamError``: a refusal - mode, allowlist, token or
identity said no, nothing was sent - is ``SevdeskRefusedError``, every other failure of a read
``SevdeskUnavailableError``. No message, log line or chained cause carries the remote system's text, an id or a name.
"""

from collections.abc import AsyncGenerator, Callable, Mapping
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Protocol

from app.core.logging import get_logger
from app.integrations.config import IntegrationMode
from app.integrations.errors import IntegrationError, IntegrationRefusedError
from app.integrations.sevdesk.client import SevdeskClient
from app.integrations.sevdesk.config import SevdeskSettings
from app.integrations.sevdesk.fake import FAKE_PART_IDS, FakeSevdeskClient
from app.integrations.sevdesk.models import Contact, Invoice, Part
from app.integrations.transport import InnerTransport

from .errors import SevdeskRefusedError, SevdeskUnavailableError

logger = get_logger(__name__)


class SevdeskReads(Protocol):
    """The reads of sevDesk the billing services make: ``SevdeskClient``'s, and the fake's."""

    async def parts(self) -> list[Part]: ...

    async def get_contact(self, contact_id: int) -> Contact | None: ...

    async def invoices_by_number(self, invoice_number: str) -> list[Invoice]: ...


type SevdeskConnect = Callable[[], AbstractAsyncContextManager[SevdeskReads]]
"""A sevDesk client for one block - the real one after its identity check, or the fake; raises an
``IntegrationError``."""


def sevdesk_connect(settings: SevdeskSettings, *, transport: InnerTransport | None = None) -> SevdeskConnect:
    """sevDesk from the settings: the fake client exactly in the mode ``fake``, else the real one, which confirms the
    account on every connect. Building it reads nothing."""
    if settings.mode is IntegrationMode.FAKE:
        return lambda: FakeSevdeskClient.connect(settings)
    return lambda: SevdeskClient.connect(settings, transport=transport)


def part_ids(settings: SevdeskSettings) -> Mapping[str, int]:
    """Each subject label's part (``SEVDESK__PART_IDS``, PD4); in the mode ``fake`` without one configured, the
    fake's own parts, so the demo data previews against the fake as it is."""
    if settings.mode is IntegrationMode.FAKE and not settings.part_ids:
        return FAKE_PART_IDS
    return settings.part_ids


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
