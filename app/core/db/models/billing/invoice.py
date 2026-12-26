import enum
import uuid
from datetime import date, datetime

from sqlalchemy import (
    UUID,
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Text,
    UniqueConstraint,
    false,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from ..shared import TimestampMixin
from .base import BillingBase


class InvoiceState(enum.StrEnum):
    """Where an invoice stands (billing spec, "Invoice states")."""

    PENDING = "pending"
    """Row and charges are committed; the call to sevDesk has no stored outcome."""
    CREATED = "created"
    """The draft exists in sevDesk; ``sevdesk_invoice_id`` is stored."""
    FAILED = "failed"
    """sevDesk provably rejected the request, or the knotum API refused to send it: the charges are voided."""
    UNKNOWN = "unknown"
    """The outcome is not proven: the draft may exist, so the charges stay active."""
    ISSUED = "issued"
    """sevDesk reports the invoice as issued; its number is final and its charges never change again."""
    CANCELLED = "cancelled"
    """The maintainer cancelled the invoice in sevDesk, and the knotum API read that: the charges are voided."""
    DISCARDED = "discarded"
    """The draft is gone in sevDesk: the charges are voided."""


class InvoiceKind(enum.StrEnum):
    """What an invoice bills (billing spec, "Tables"; SFP-2a)."""

    LESSONS = "lessons"
    """Lessons: its positions are its ``LessonCharge`` rows."""
    TOPUP = "topup"
    """Credit for a credit account: its positions are its ``TopupPosition`` rows, and it bills no lesson."""


def _enum_values(enum_type: type[enum.StrEnum]) -> list[str]:
    return [item.value for item in enum_type]


CK_INVOICE_TOPUP_ACCOUNT = "ck_invoice_topup_account"


class Invoice(TimestampMixin, BillingBase):
    """An invoice of one payer, as the knotum API created it in sevDesk (billing spec, "Pricing, charges and invoices").

    A lessons invoice's positions are its ``LessonCharge`` rows; no lesson points at its invoice, and "billed" is
    derived from the active charges. A top-up's are its ``TopupPosition`` rows, and it names its credit account. Head
    and foot text are frozen as sent. ``payer_party_id`` is ``RESTRICT``: the CRM's delete guard names a party with an
    invoice before the database refuses it (PD9).
    """

    __tablename__ = "invoice"
    __table_args__ = BillingBase.extend_table_args(
        UniqueConstraint("sevdesk_invoice_id", name="uq_invoice_sevdesk_invoice_id"),
        CheckConstraint("total_cents >= 0", name="ck_invoice_total_cents"),
        # A refresh stores sevDesk's payment state whole or not at all (PD7); a paid amount is never below 0.
        CheckConstraint(
            "num_nonnulls(sevdesk_paid_cents, sevdesk_gross_cents, due_on) IN (0, 3)", name="ck_invoice_payment_read"
        ),
        CheckConstraint("sevdesk_paid_cents >= 0", name="ck_invoice_sevdesk_paid_cents"),
        # A top-up names its credit account, and only a top-up does (SFP-2a).
        CheckConstraint("(kind = 'topup') = (prepaid_account_id IS NOT NULL)", name=CK_INVOICE_TOPUP_ACCOUNT),
        # The delete guard asks for a party's invoices.
        Index("ix_invoice_payer_party_id", "payer_party_id"),
        # The proposal reads an account's last top-up.
        Index("ix_invoice_prepaid_account_id", "prepaid_account_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)

    payer_party_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("core.party.id", ondelete="RESTRICT"), nullable=False)
    state: Mapped[InvoiceState] = mapped_column(
        Enum(InvoiceState, name="invoice_state", schema="billing", values_callable=_enum_values), nullable=False
    )
    sevdesk_contact_id: Mapped[str] = mapped_column(Text, nullable=False)
    """The payer's sevDesk contact, frozen at the create: reconcile and mark-cancelled read it."""
    invoice_date: Mapped[date] = mapped_column(Date, nullable=False)
    delivery_from: Mapped[date] = mapped_column(Date, nullable=False)
    delivery_until: Mapped[date | None] = mapped_column(Date, nullable=True)
    head_text: Mapped[str] = mapped_column(Text, nullable=False)
    """Exactly what was sent."""
    foot_text: Mapped[str] = mapped_column(Text, nullable=False)
    """Exactly what was sent."""
    total_cents: Mapped[int] = mapped_column(nullable=False)
    """The sum of the invoice's charges - a top-up's positions -, in cents."""
    sevdesk_invoice_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    sevdesk_number: Mapped[str | None] = mapped_column(Text, nullable=True)
    """sevDesk's number; final once the invoice is issued."""
    sevdesk_status: Mapped[int | None] = mapped_column(nullable=True)
    sevdesk_total_cents: Mapped[int | None] = mapped_column(nullable=True)
    """``sumGross`` as last read, by a create's read-back and a reconcile too; ``sevdesk_gross_cents`` belongs to the
    payment state, which those two do not store."""
    drift: Mapped[bool] = mapped_column(nullable=False, default=False, server_default=false())
    """sevDesk's gross or net sum differs from ``total_cents`` or its positions from what was sent, or they could not be
    read back; nothing is corrected silently."""
    refreshed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sevdesk_paid_cents: Mapped[int | None] = mapped_column(nullable=True)
    """``paidAmount`` as last read: what sevDesk reports paid, a part payment included (SF6-3)."""
    sevdesk_gross_cents: Mapped[int | None] = mapped_column(nullable=True)
    """``sumGross`` as last read: what the open amount is counted from (SF6-3)."""
    sevdesk_pay_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    """``payDate`` as last read, a Berlin day; ``NULL`` until sevDesk records the invoice paid."""
    due_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    """``invoiceDate`` plus ``timeToPay`` days as last read, plus 14 days while ``timeToPay`` reads ``null``."""
    sevdesk_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    """``sendDate`` as last read."""
    sevdesk_missing: Mapped[bool] = mapped_column(nullable=False, default=False, server_default=false())
    """sevDesk's last read answered ``404``: a flag for a person, never a reason to void (PD7; SF6-5). The next
    successful read clears it."""
    refresh_attempted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    """When a refresh last tried to read the invoice, whatever its outcome: the scheduled refresh's order (SF6-5)."""
    kind: Mapped[InvoiceKind] = mapped_column(
        Enum(InvoiceKind, name="invoice_kind", schema="billing", values_callable=_enum_values),
        nullable=False,
        default=InvoiceKind.LESSONS,
        server_default=text("'lessons'"),
    )
    prepaid_account_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("billing.prepaid_account.id"), nullable=True
    )
    """The credit account a top-up adds credit to; ``None`` for a lessons invoice (``ck_invoice_topup_account``)."""
    principal_type: Mapped[str] = mapped_column(Text, nullable=False)
    """Who created the invoice, as in ``auth.auth_audit_log``."""
    principal_id: Mapped[str] = mapped_column(Text, nullable=False)
