"""The fake sevDesk client of ``SEVDESK__MODE=fake``: sevDesk's reads the billing services use, answered in-process
from synthetic data (billing spec, "sevDesk in ``dry_run`` and without a token").

Nothing leaves the process: the fake opens no HTTP client, needs no token and runs no identity check. Its data is
the synthetic catalog below - parts for the demo subjects and contacts for the demo payers, which ``just seed-demo``
links (``app/cli/seed_demo.py``). A draft it saves lives as long as the client: the create reads it back on the
client that saved it, and no later client lists it. The mode is refused with ``SEVDESK__ACCOUNT=live``
(``SevdeskSettings``), so a production that lost its token never answers from here.
"""

import secrets
from collections.abc import AsyncGenerator, Iterable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Self

from app.integrations.config import IntegrationAccount
from app.integrations.errors import IntegrationRefusedError

from .config import SevdeskSettings
from .invoices import (
    CENTS_PER_HOUR_STEP,
    DRAFT_STATUS,
    INVOICE_TYPE,
    MINUTE_STEP,
    InvoiceDraft,
    PositionDraft,
    euros,
    hours,
)
from .models import Contact, Invoice, InvoicePosition, Part, SavedInvoice

FAKE_PARTS = (
    Part(id=9001, name="Mathe-Online"),
    Part(id=9002, name="Englisch-Online"),
    Part(id=9003, name="Physik-Online"),
)
"""The fake's parts, one per subject of the demo data."""
FAKE_ACCOUNT_ID = 0
"""The account the fake's subject links belong to: no real account has it (``SEVDESK__EXPECTED_ACCOUNT_ID`` is
positive), so a link made against the fake is never read for a real one."""
FAKE_CONTACTS = (Contact(id=9101, customer_number="9101"), Contact(id=9102, customer_number="9102"))
"""The fake's contacts, which ``just seed-demo`` links to its two payers."""
FAKE_HOUR_UNIT_ID = 9201
"""The fake's unit of a position counted in hours."""
FAKE_CONTACT_PERSON_ID = 9202
"""The fake's contact person, whom no draft it saves names."""
FAKE_INVOICE_IDS = (10**9, 2**31 - 1)
"""The range a saved draft's id is drawn from: an ``invoice`` row keeps a sevDesk id once, and the fake keeps no
count across processes."""


class FakeSevdeskClient:
    """sevDesk's reads over synthetic data, in the shape of ``SevdeskClient``'s; it lists only the drafts it saved."""

    plans_writes = False
    """The fake saves what it is given: there is no ``dry_run`` in the mode ``fake``."""
    account_id = FAKE_ACCOUNT_ID
    hour_unit_id: int | None = FAKE_HOUR_UNIT_ID
    contact_person_id: int | None = FAKE_CONTACT_PERSON_ID
    writes_in_process = True
    """A saved draft lives in this client only: the create refuses the fake on a database that is not local."""

    def __init__(self, *, parts: Iterable[Part] = FAKE_PARTS, contacts: Iterable[Contact] = FAKE_CONTACTS) -> None:
        self._parts = tuple(parts)
        self._contacts = {contact.id: contact for contact in contacts}
        self._saved: dict[int, SavedInvoice] = {}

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

    async def contact_invoices(self, contact_id: int) -> list[Invoice]:
        return [saved.invoice for saved in self._saved.values() if saved.invoice.contact.id == contact_id]

    async def get_invoice(self, invoice_id: int) -> Invoice | None:
        saved = self._saved.get(invoice_id)
        return saved.invoice if saved is not None else None

    async def invoice_positions(self, invoice_id: int) -> list[InvoicePosition]:
        saved = self._saved.get(invoice_id)
        return list(saved.positions) if saved is not None else []

    async def save_invoice(self, draft: InvoiceDraft) -> SavedInvoice:
        """The draft as sevDesk would hold it: a draft of type ``RE`` without a number, each position's sum its
        quarter hours times the price of one - exact under the quarter-hour rule ``PositionDraft`` keeps."""
        invoice_id = secrets.randbelow(FAKE_INVOICE_IDS[1] - FAKE_INVOICE_IDS[0]) + FAKE_INVOICE_IDS[0]
        reference = {"id": invoice_id, "objectName": "Invoice"}
        sums = [_sum_cents(position) for position in draft.positions]
        positions = [
            InvoicePosition.model_validate({
                "id": invoice_id * 1000 + number,
                "invoice": reference,
                "part": {"id": position.part_id, "objectName": "Part"} if position.part_id is not None else None,
                "unity": {"id": position.unity_id, "objectName": "Unity"},
                "quantity": hours(position.minutes),
                "price": euros(position.price_cents),
                "sumGross": euros(cents),
                "positionNumber": number,
                "name": position.name,
                "text": position.text,
            })
            for number, (position, cents) in enumerate(zip(draft.positions, sums, strict=True))
        ]
        invoice = Invoice.model_validate({
            **reference,
            "invoiceType": INVOICE_TYPE,
            "status": DRAFT_STATUS,
            "contact": {"id": draft.contact_id, "objectName": "Contact"},
            "sumNet": euros(sum(sums)),
            "sumGross": euros(sum(sums)),
            "create": datetime.now(UTC).isoformat(),
        })
        saved = SavedInvoice(invoice=invoice, positions=positions)
        self._saved[invoice_id] = saved
        return saved


def _sum_cents(position: PositionDraft) -> int:
    """A position's sum: its quarter hours times a quarter hour's price, whole cents under the quarter-hour rule."""
    return position.minutes // MINUTE_STEP * (position.price_cents // CENTS_PER_HOUR_STEP)
