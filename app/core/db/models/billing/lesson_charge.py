import enum
import uuid
from datetime import datetime

from sqlalchemy import UUID, CheckConstraint, DateTime, Enum, ForeignKey, Index, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from ..shared import TimestampMixin
from .base import BillingBase


class RateSource(enum.StrEnum):
    """Where a lesson's rate comes from (billing spec, "Pricing, charges and invoices": ``resolve_rate``)."""

    DEFAULT = "default"
    """``BILLING__DEFAULT_RATE_CENTS_PER_HOUR``."""
    STUDENT = "student"
    """The student's ``billing.rate`` valid on the lesson's Berlin day."""
    LESSON = "lesson"
    """The lesson's own rate (PD3)."""


def _enum_values(enum_type: type[enum.StrEnum]) -> list[str]:
    return [item.value for item in enum_type]


UQ_LESSON_CHARGE_ACTIVE = "uq_lesson_charge_active"
"""One active charge per lesson (decision O, money rule 5): the database rules out a lesson charged twice, on whatever
path."""
CK_LESSON_CHARGE_TARGET = "ck_lesson_charge_target"
"""A charge is on exactly one path: an invoice or a credit account (decision O)."""


class LessonCharge(TimestampMixin, BillingBase):
    """The frozen price of one lesson: an invoice position, or a debit on a credit account (billing spec, decision O).

    A charge names exactly one of ``invoice_id`` and ``prepaid_account_id`` (``ck_lesson_charge_target``). Minutes,
    rate, amount, description and part name are a snapshot: no change of a lesson or a rate alters a charge (money rule
    2). A correction voids a charge (``voided_at``, ``void_reason``) and books anew; a charge is never deleted, and
    ``uq_lesson_charge_active`` keeps one active charge per lesson, on whatever path. ``lesson_id`` is ``RESTRICT``,
    so a lesson with charge history - a voided charge included - is never deleted (money rule 14).
    ``student_party_id`` is ``RESTRICT``: the CRM's delete guard names the party before the database refuses it (PD9).
    """

    __tablename__ = "lesson_charge"
    __table_args__ = BillingBase.extend_table_args(
        Index(UQ_LESSON_CHARGE_ACTIVE, "lesson_id", unique=True, postgresql_where=text("voided_at IS NULL")),
        # Rule G on the frozen record itself: quarter hours at a rate divisible by four, so its amount is whole cents.
        CheckConstraint("minutes % 15 = 0", name="ck_lesson_charge_quarter_hour_minutes"),
        CheckConstraint("rate_cents_per_hour % 4 = 0", name="ck_lesson_charge_quarter_hour_cents"),
        CheckConstraint("amount_cents >= 0", name="ck_lesson_charge_amount_cents"),
        CheckConstraint("num_nonnulls(invoice_id, prepaid_account_id) = 1", name=CK_LESSON_CHARGE_TARGET),
        # Whether a lesson has any charge, voided ones included: the import's question and the RESTRICT check.
        Index("ix_lesson_charge_lesson_id", "lesson_id"),
        Index("ix_lesson_charge_invoice_id", "invoice_id"),
        # A credit account's balance sums its active charges.
        Index("ix_lesson_charge_prepaid_account_id", "prepaid_account_id"),
        # The delete guard asks for a party's charges.
        Index("ix_lesson_charge_student_party_id", "student_party_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)

    lesson_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("billing.lesson.id", ondelete="RESTRICT"), nullable=False)
    invoice_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("billing.invoice.id"), nullable=True)
    """The invoice the lesson is a position of; ``None`` for a debit on a credit account."""
    prepaid_account_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("billing.prepaid_account.id"), nullable=True
    )
    """The credit account the lesson is settled to (decision S); ``None`` for an invoice position."""

    student_party_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("core.party.id", ondelete="RESTRICT"), nullable=False
    )
    """The lesson's student when it was charged; the snapshot starts here."""
    minutes: Mapped[int] = mapped_column(nullable=False)
    rate_cents_per_hour: Mapped[int] = mapped_column(nullable=False)
    rate_source: Mapped[RateSource] = mapped_column(
        Enum(RateSource, name="rate_source", schema="billing", values_callable=_enum_values), nullable=False
    )
    amount_cents: Mapped[int] = mapped_column(nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    """The position's description as sent; ``''`` for a debit on a credit account: nothing was sent."""
    part_name: Mapped[str] = mapped_column(Text, nullable=False)
    """The position's name as sent: the sevDesk part's name (PD4); ``''`` as ``description``."""
    principal_type: Mapped[str] = mapped_column(Text, nullable=False)
    """Who charged the lesson, as in ``auth.auth_audit_log``."""
    principal_id: Mapped[str] = mapped_column(Text, nullable=False)

    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    """When the charge stopped counting; ``None`` while it is active. The row stays."""
    void_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
