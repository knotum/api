import uuid
from datetime import date

from sqlalchemy import Date, ForeignKey, Text
from sqlalchemy.orm import Mapped, mapped_column

from ..shared import TimestampMixin
from .base import BillingBase


class PayerDeferral(TimestampMixin, BillingBase):
    """A payer's block held back until a Berlin day (billing spec, decision AB): while the Berlin day is before
    ``until`` the payer's block shows as ``deferred``; from ``until`` on the row is inactive and stays until a
    ``DELETE`` or a ``PUT`` replaces it. A deferral groups and never blocks: the preview and the create ignore it.

    The payer is the key - a payer is deferred or not - so the table has no ``id`` of its own. ``RESTRICT``: the CRM's
    delete guard names a deferred party before the database refuses it (PD9).
    """

    __tablename__ = "payer_deferral"

    payer_party_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("core.party.id", ondelete="RESTRICT"), primary_key=True
    )

    until: Mapped[date] = mapped_column(Date, nullable=False)
    """The Berlin day the block is ready again."""
    principal_type: Mapped[str] = mapped_column(Text, nullable=False)
    """Who set the deferral, as in ``auth.auth_audit_log``."""
    principal_id: Mapped[str] = mapped_column(Text, nullable=False)
