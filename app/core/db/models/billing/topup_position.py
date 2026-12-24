import uuid

from sqlalchemy import UUID, CheckConstraint, ForeignKey, Index, Text
from sqlalchemy.orm import Mapped, mapped_column

from ..shared import TimestampMixin
from .base import BillingBase


class TopupPosition(TimestampMixin, BillingBase):
    """A top-up invoice's position as sent (billing spec, "Tables", decisions O and T; SFP-2a): a child, a subject and
    the minutes bought, at the child's rate frozen at the preview. A top-up bills no lesson, so it has no
    ``LessonCharge``; reconcile and a draft's drift compare these rows instead, and the next top-up's proposal reads
    them. A row is never changed or deleted. ``invoice_id`` and ``student_party_id`` are ``RESTRICT``: the CRM's
    delete guard names the child before the database refuses it (PD9).
    """

    __tablename__ = "topup_position"
    __table_args__ = BillingBase.extend_table_args(
        CheckConstraint("minutes > 0 AND minutes % 15 = 0", name="ck_topup_position_quarter_hour_minutes"),
        CheckConstraint(
            "rate_cents_per_hour >= 0 AND rate_cents_per_hour % 4 = 0", name="ck_topup_position_quarter_hour_cents"
        ),
        CheckConstraint("amount_cents >= 0", name="ck_topup_position_amount_cents"),
        Index("ix_topup_position_invoice_id", "invoice_id"),
        # The delete guard asks for a party's positions.
        Index("ix_topup_position_student_party_id", "student_party_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)

    invoice_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("billing.invoice.id", ondelete="RESTRICT"), nullable=False)
    student_party_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("core.party.id", ondelete="RESTRICT"), nullable=False
    )
    """The child the credit is bought for."""
    subject: Mapped[str] = mapped_column(Text, nullable=False)
    """The subject's label of ``SEVDESK__PART_IDS`` (``GET /subjects``), as requested: the next proposal reads it, since
    a part's name cannot be mapped back to its label."""
    part_name: Mapped[str] = mapped_column(Text, nullable=False)
    """The position's name as sent: the sevDesk part's name (PD4)."""
    minutes: Mapped[int] = mapped_column(nullable=False)
    """Whole hours, sent as the quantity ``minutes / 60``; quarter hours only in a remainder top-up (M6)."""
    rate_cents_per_hour: Mapped[int] = mapped_column(nullable=False)
    """The child's rate frozen at the preview (rule G)."""
    amount_cents: Mapped[int] = mapped_column(nullable=False)
    """``minutes // 15 * (rate_cents_per_hour // 4)``: the one formula."""
    description: Mapped[str] = mapped_column(Text, nullable=False)
    """``TOPUP_POSITION_DESCRIPTION`` as sent, with the child's first name on a top-up for several children."""
