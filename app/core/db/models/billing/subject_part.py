from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Integer
from sqlalchemy.orm import Mapped, mapped_column

from ..shared import TimestampMixin
from .base import BillingBase


class SubjectPart(TimestampMixin, BillingBase):
    """The sevDesk part a CRM subject is billed as, in one sevDesk account (billing spec, PD4; ADR 0014).

    A part id means something in its account only, so the account is part of the key: a link made for the trial is
    never one of the live account. ``CASCADE``: the CRM's delete of a subject knows nothing of billing, and a
    subject without a link blocks the preview.
    """

    __tablename__ = "subject_part"

    sevdesk_account_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    """The ``SevClient`` id; ``FAKE_ACCOUNT_ID`` (0) for the fake client."""

    subject_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("core.subject.id", ondelete="CASCADE"), primary_key=True, autoincrement=False
    )

    part_id: Mapped[int] = mapped_column(BigInteger, nullable=False)

    __table_args__ = BillingBase.extend_table_args(
        CheckConstraint("sevdesk_account_id >= 0", name="ck_subject_part_account"),
        CheckConstraint("part_id > 0", name="ck_subject_part_part"),
    )
