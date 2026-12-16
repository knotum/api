"""The fake sevDesk client of ``SEVDESK__MODE=fake``: sevDesk's reads the billing services use, answered in-process
from synthetic data (billing spec, "sevDesk in ``dry_run`` and without a token").

Nothing leaves the process: the fake opens no HTTP client, needs no token and runs no identity check. Its data is
the synthetic catalog below - parts for the demo subjects and contacts for the demo payers, which ``just seed-demo``
links (``app/cli/seed_demo.py``). The mode is refused with ``SEVDESK__ACCOUNT=live`` (``SevdeskSettings``), so a
production that lost its token never answers from here.
"""

from collections.abc import AsyncGenerator, Iterable
from contextlib import asynccontextmanager
from typing import Self

from app.integrations.config import IntegrationAccount
from app.integrations.errors import IntegrationRefusedError

from .config import SevdeskSettings
from .models import Contact, Invoice, Part

FAKE_PARTS = (
    Part(id=9001, name="Mathe-Online"),
    Part(id=9002, name="Englisch-Online"),
    Part(id=9003, name="Physik-Online"),
)
"""The fake's parts, one per subject of the demo data."""
FAKE_PART_IDS = {"Mathe": 9001, "Englisch": 9002, "Physik": 9003}
"""``SEVDESK__PART_IDS`` for the fake: each demo subject's part."""
FAKE_CONTACTS = (Contact(id=9101, customer_number="9101"), Contact(id=9102, customer_number="9102"))
"""The fake's contacts, which ``just seed-demo`` links to its two payers."""


class FakeSevdeskClient:
    """sevDesk's reads over synthetic data, in the shape of ``SevdeskClient``'s; it lists no invoice."""

    def __init__(self, *, parts: Iterable[Part] = FAKE_PARTS, contacts: Iterable[Contact] = FAKE_CONTACTS) -> None:
        self._parts = tuple(parts)
        self._contacts = {contact.id: contact for contact in contacts}

    def __repr__(self) -> str:
        return "FakeSevdeskClient()"

    @classmethod
    @asynccontextmanager
    async def connect(cls, settings: SevdeskSettings) -> AsyncGenerator[Self]:
        """The fake, for the settings' account: a ``live`` one is refused, whatever loaded the settings."""
        if settings.account is IntegrationAccount.LIVE:
            raise IntegrationRefusedError("the fake sevDesk client is refused for a live account")
        yield cls()

    async def parts(self) -> list[Part]:
        return list(self._parts)

    async def get_contact(self, contact_id: int) -> Contact | None:
        return self._contacts.get(contact_id)

    async def invoices_by_number(self, invoice_number: str) -> list[Invoice]:
        return []
