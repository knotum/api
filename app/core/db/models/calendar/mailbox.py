import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import UUID, DateTime, Index, LargeBinary, Text, func, true
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from ..shared import TimestampMixin
from .base import CalendarBase


class Mailbox(TimestampMixin, CalendarBase):
    """A lesson mailbox whose default calendar's events get their category (calendar-categories spec, decision J).

    The address is a tutor's personal data: no log line, error or ``repr`` holds it, and an error names a mailbox by
    its id. It is stored as given and unique compared case-insensitively (``uq_mailbox_address_lower``). The
    subscription and delta columns are written by the jobs that bring Graph in line, never by a route, and no route
    shows ``client_state_digest``, ``subscription_id`` or ``delta_link``.
    """

    __tablename__ = "mailbox"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    address: Mapped[str] = mapped_column(Text, nullable=False)
    active: Mapped[bool] = mapped_column(nullable=False, default=True, server_default=true())
    rules: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    """The rules that replace ``CALENDAR__RULES`` for this mailbox, as ``CalendarRule`` dumps; ``None`` - SQL NULL,
    never the JSON ``null`` - uses the global rules."""
    client_state_digest: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    """The SHA-256 digest of the subscription's ``clientState`` (decision L); the value itself is never stored."""
    subscription_id: Mapped[str | None] = mapped_column(Text, nullable=True, unique=True)
    subscription_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    delta_link: Mapped[str | None] = mapped_column(Text, nullable=True)
    delta_window_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    """The start of the window the stored ``delta_link`` encodes (decision Q)."""
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    """When the last ``calendar.sync`` round ended."""

    __table_args__ = CalendarBase.extend_table_args(
        # One mailbox per address, whatever its case: the arbiter of `create_mailbox`'s `ON CONFLICT`.
        Index("uq_mailbox_address_lower", func.lower(address), unique=True),
    )
