import enum
import uuid
from datetime import date, datetime

from sqlalchemy import UUID, CheckConstraint, Date, DateTime, Enum, ForeignKey, Index, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from ..shared import TimestampMixin
from .base import BillingBase


class PrepaidEntryKind(enum.StrEnum):
    """What a credit entry is (billing spec, PD12)."""

    TOPUP = "topup"
    """The credit of a top-up invoice the knotum API created, posted once sevDesk issued it."""
    ADJUSTMENT = "adjustment"
    """A manual correction with a sign and a mandatory note - a top-up invoice written by hand in sevDesk included,
    named in the note."""


def _enum_values(enum_type: type[enum.StrEnum]) -> list[str]:
    return [item.value for item in enum_type]


class PrepaidEntry(TimestampMixin, BillingBase):
    """A credit on a credit account (billing spec, PD12); a lesson's debit is a ``LessonCharge``, not an entry.

    An entry is never deleted: a correction voids it (``voided_at``, ``void_reason``), and the row stays. A top-up's
    credit names its invoice, one active credit per invoice; an adjustment names none and carries its note.
    """

    __tablename__ = "prepaid_entry"
    __table_args__ = BillingBase.extend_table_args(
        CheckConstraint(
            "(kind = 'topup' AND amount_cents > 0) OR (kind = 'adjustment' AND amount_cents <> 0)",
            name="ck_prepaid_entry_amount",
        ),
        CheckConstraint("(kind = 'topup') = (invoice_id IS NOT NULL)", name="ck_prepaid_entry_source"),
        CheckConstraint(
            "kind <> 'adjustment' OR (note IS NOT NULL AND btrim(note) <> '')", name="ck_prepaid_entry_note"
        ),
        Index("uq_prepaid_entry_invoice_active", "invoice_id", unique=True, postgresql_where=text("voided_at IS NULL")),
        # A balance sums an account's entries.
        Index("ix_prepaid_entry_prepaid_account_id", "prepaid_account_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)

    prepaid_account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("billing.prepaid_account.id"), nullable=False)
    kind: Mapped[PrepaidEntryKind] = mapped_column(
        Enum(PrepaidEntryKind, name="prepaid_entry_kind", schema="billing", values_callable=_enum_values),
        nullable=False,
    )
    amount_cents: Mapped[int] = mapped_column(nullable=False)
    """The credit in cents: above 0 for a top-up, any sign but 0 for an adjustment."""
    effective_on: Mapped[date] = mapped_column(Date, nullable=False)
    """The day the entry counts from; a top-up's is its invoice date."""
    invoice_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("billing.invoice.id"), nullable=True)
    """The top-up invoice; set exactly for a top-up."""
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    """Why the balance was corrected; mandatory for an adjustment."""
    principal_type: Mapped[str] = mapped_column(Text, nullable=False)
    """Who wrote the entry, as in ``auth.auth_audit_log``."""
    principal_id: Mapped[str] = mapped_column(Text, nullable=False)

    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    """When the entry stopped counting; ``None`` while it is active. The row stays."""
    void_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
