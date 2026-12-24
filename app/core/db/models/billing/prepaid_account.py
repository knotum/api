import uuid
from datetime import date

from sqlalchemy import UUID, CheckConstraint, Date, ForeignKey, Index, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from ..shared import TimestampMixin
from .base import BillingBase

UQ_PREPAID_ACCOUNT_PAYER_OPEN = "uq_prepaid_account_payer_open"
"""One open credit account per payer (billing spec, "Credit accounts")."""

DEFAULT_TOPUP_CENTS = 10000
"""A family's top-up when none is given: 100 EUR (decision T)."""


class PrepaidAccount(TimestampMixin, BillingBase):
    """A payer's credit account (billing spec, decision S): one per payer at a time, for every child the payer pays
    for. Its window is ``[opened_on, closed_on)``; an open account has no ``closed_on``.

    No column stores a balance (money rule 6): it is the sum of the account's active entries minus its active charges.
    ``payer_party_id`` is ``RESTRICT``: the CRM's delete guard names a party with an account before the database
    refuses it (PD9).
    """

    __tablename__ = "prepaid_account"
    __table_args__ = BillingBase.extend_table_args(
        Index(UQ_PREPAID_ACCOUNT_PAYER_OPEN, "payer_party_id", unique=True, postgresql_where=text("closed_on IS NULL")),
        CheckConstraint("default_topup_cents BETWEEN 1 AND 500000", name="ck_prepaid_account_default_topup_cents"),
        # A window ends on or after its first day; closed on the day it opened, it holds no day.
        CheckConstraint("closed_on IS NULL OR closed_on >= opened_on", name="ck_prepaid_account_window"),
        # The delete guard and the last close ask for every account of a party, closed ones included.
        Index("ix_prepaid_account_payer_party_id", "payer_party_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)

    payer_party_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("core.party.id", ondelete="RESTRICT"), nullable=False)
    opened_on: Mapped[date] = mapped_column(Date, nullable=False)
    """The first Berlin day of the window."""
    closed_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    """The first Berlin day after the window (exclusive); ``None`` while the account is open."""
    default_topup_cents: Mapped[int] = mapped_column(
        nullable=False, default=DEFAULT_TOPUP_CENTS, server_default=text(str(DEFAULT_TOPUP_CENTS))
    )
    """The family's usual top-up, shown beside a top-up's sum; the maintainer changes each top-up freely."""
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
