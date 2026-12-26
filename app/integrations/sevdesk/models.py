"""sevDesk's objects as the knotum API reads them.

sevDesk types numbers and booleans as strings (``"12.50"``, ``"0"``/``"1"``): the models accept them through
pydantic's lax mode but hold strict types. They declare only the fields the knotum API uses and ignore the rest,
so a person's name, address or bank data is never read where it is not needed; a declared name stays out of
``repr``. An amount (``Money``) is ``int`` cents, read from sevDesk's euros through ``Decimal`` once: a sub-cent
value and a ``float`` are refused, never rounded.
"""

from datetime import datetime
from decimal import Decimal, DecimalException, Inexact, localcontext
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field, StrictInt
from pydantic.alias_generators import to_camel


class SevdeskModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, validate_by_name=True, extra="ignore", frozen=True)


class SevdeskObject(SevdeskModel):
    """An object with its own id."""

    id: int


class ObjectRef(SevdeskModel):
    """A reference to another object: ``{"id": "7", "objectName": "Contact"}``."""

    id: int
    object_name: str


def unwrap_single(value: object) -> object:
    """sevDesk's spec types some single objects as a list of one; accept that form too."""
    return value[0] if isinstance(value, list) and len(value) == 1 else value


def _cents(euros: object) -> int:
    """An amount as sevDesk sends it - euros as a string, an integer or a ``Decimal`` (``Reply.json``) - in cents."""
    if isinstance(euros, float):
        raise ValueError("an amount must not pass through float")
    if isinstance(euros, bool) or not isinstance(euros, str | int | Decimal):
        raise ValueError("an amount must be a decimal string or a number")
    try:
        # Exact or refused: an amount longer than the context's precision traps instead of being rounded.
        with localcontext() as context:
            context.traps[Inexact] = True
            cents = Decimal(euros).scaleb(2)
    except DecimalException:
        raise ValueError("an amount must be an exact decimal number") from None
    if not cents.is_finite():
        raise ValueError("an amount must be an exact decimal number")
    if cents != cents.to_integral_value():
        raise ValueError("an amount below a cent")
    return int(cents)


type Money = Annotated[StrictInt, BeforeValidator(_cents)]
"""An amount in ``int`` cents, parsed exactly from the euros sevDesk sends; a read type, never fed cents."""


def _as_text(value: object) -> object:
    """A field sevDesk sends as a string or a number, kept as the text it reads."""
    return str(value) if isinstance(value, int) and not isinstance(value, bool) else value


type RawText = Annotated[str, BeforeValidator(_as_text)]
"""A value kept as sevDesk sent it and parsed only where it is used, so a listing never fails on it."""


class BookkeepingVersion(SevdeskModel):
    version: str


class Account(SevdeskObject):
    """The ``SevClient``: the sevDesk account a token belongs to."""

    name: str = Field(repr=False)


class SevUser(SevdeskObject):
    """A user of the account; only its id and account are read, never its name."""

    sev_client: ObjectRef | None = None


class Unity(SevdeskObject):
    """A unit of quantity, such as hours."""

    name: str


class Contact(SevdeskObject):
    customer_number: str | None = None
    category: ObjectRef | None = None
    sev_client: ObjectRef | None = None


class CustomFieldSetting(SevdeskObject):
    """A ``ContactCustomFieldSetting``: the definition of a custom contact field."""

    name: str
    identifier: str | None = None
    sev_client: ObjectRef | None = None


class Part(SevdeskObject):
    name: str
    part_number: str | None = None
    unity: ObjectRef | None = None
    price_cents: Money | None = Field(default=None, alias="price")
    tax_rate: Decimal | None = None
    status: int | None = None


class InvoiceSequence(SevdeskObject):
    """The ``SevSequence`` that numbers invoices: its format and the next number."""

    format: str
    next_sequence: int
    type: str


class Invoice(SevdeskObject):
    invoice_number: str | None = None
    invoice_type: str | None = None
    """``RE`` for an invoice, ``SR`` for a cancellation; other types (a dunning letter) exist."""
    status: int
    contact: ObjectRef
    contact_person: ObjectRef | None = None
    invoice_date: datetime | None = None
    time_to_pay: RawText | None = None
    """The payment term in days, as the string ``"14"``, or ``null`` - as every issued invoice of SP-SD's run reads
    (``read-back-158``, Q31). Kept raw: only a refresh parses it (``payment_read``), so an older invoice with another
    value never breaks a listing."""
    tax_rule: ObjectRef | None = None
    small_settlement: bool | None = None
    sum_net_cents: Money | None = Field(default=None, alias="sumNet")
    """Compared only, never stored: without VAT it equals ``sumGross``, so another value shows a changed tax."""
    sum_gross_cents: Money | None = Field(default=None, alias="sumGross")
    paid_amount_cents: Money | None = Field(default=None, alias="paidAmount")
    """What has been paid; sevDesk sends it as a JSON number (Q14), which ``Reply.json`` reads as a ``Decimal``."""
    pay_date: datetime | None = None
    """The day sevDesk records the invoice as paid; ``None`` until then, a part payment included (``read-back-195``)."""
    send_date: datetime | None = None
    """When the invoice was sent or marked sent."""
    customer_internal_note: str | None = None
    origin: ObjectRef | None = None
    """What a cancellation (``SR``) cancels: the original invoice (Q12); ``None`` on an ``RE``."""
    created: AwareDatetime | None = Field(default=None, alias="create")
    """When sevDesk created the invoice: how a reconcile tells a draft of the create from an older one."""
    foot_text: str | None = Field(default=None, repr=False)
    sev_client: ObjectRef | None = None


class InvoicePosition(SevdeskObject):
    invoice: ObjectRef
    part: ObjectRef | None = None
    unity: ObjectRef | None = None
    quantity: Decimal
    price_cents: Money | None = Field(default=None, alias="price")
    sum_gross_cents: Money | None = Field(default=None, alias="sumGross")
    """The position's gross sum as sevDesk computed it: what a read-back and a refresh add up (billing spec, S19)."""
    tax_rate: Decimal | None = None
    position_number: int | None = None
    name: str | None = Field(default=None, repr=False)
    text: str | None = Field(default=None, repr=False)
    """The position's description: the lesson's day and time, as sent (``PositionDraft.text``)."""


class SavedInvoice(SevdeskModel):
    """What ``saveInvoice`` answers: the invoice and its positions."""

    invoice: Invoice
    positions: list[InvoicePosition] = Field(default_factory=list, alias="invoicePos")
