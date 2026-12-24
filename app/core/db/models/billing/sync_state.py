from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from ..shared import TimestampMixin
from .base import BillingBase


class SyncSource(StrEnum):
    """A copy billing keeps of another system (billing spec, decision AJ)."""

    CALENDAR_IMPORT = "calendar_import"
    INVOICE_REFRESH = "invoice_refresh"


class SyncFailure(StrEnum):
    """Why a run failed, as a closed set of stable codes (billing spec, decision AJ)."""

    # Stored and answered as spelled here, so renaming an error class changes neither; a source adds its own line.
    CALENDAR_UNAVAILABLE = "calendar_unavailable"
    SEVDESK_UNAVAILABLE = "sevdesk_unavailable"
    SEVDESK_REFUSED = "sevdesk_refused"


class SyncState(TimestampMixin, BillingBase):
    """How current one of billing's copies is (billing spec, "Sync status", decision AJ): one row per source, the
    source is the key. Written only by ``record_sync`` in ``app/services/billing/sync_state.py``. It holds counts and
    a failure's code - never an error's message, an id or a name.
    """

    __tablename__ = "sync_state"
    __table_args__ = BillingBase.extend_table_args(
        # The values of `SyncSource`.
        CheckConstraint("source IN ('calendar_import', 'invoice_refresh')", name="ck_sync_state_source"),
        # The values of `SyncFailure`; without a failure it is NULL.
        CheckConstraint(
            "failure IN ('calendar_unavailable', 'sevdesk_unavailable', 'sevdesk_refused')",
            name="ck_sync_state_failure",
        ),
    )

    source: Mapped[str] = mapped_column(Text, primary_key=True)
    succeeded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    """The last run that read everything."""
    attempted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    """The last run, whatever its outcome."""
    failure: Mapped[str | None] = mapped_column(Text, nullable=True)
    """The failing run's ``SyncFailure``; ``None`` after a success."""
    counts: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    """The last successful run's counts: the import's ``ImportCounts``, the refresh's ``RefreshCounts``."""
