import enum
import uuid
from datetime import datetime

from sqlalchemy import UUID, CheckConstraint, DateTime, Enum, ForeignKey, Index, Text, UniqueConstraint, false, text
from sqlalchemy.orm import Mapped, mapped_column

from ..shared import TimestampMixin
from .base import BillingBase


class LessonStatus(enum.StrEnum):
    PLANNED = "planned"
    """Known, not confirmed: imported from the calendar or added by hand."""
    HELD = "held"
    """Ticked: it took place."""
    CANCELLED = "cancelled"
    """Cancelled late or not attended; the appointment stayed in the calendar."""
    NOT_HELD = "not_held"
    """Did not take place and costs nothing."""


class CancellationKind(enum.StrEnum):
    """Who cancelled a lesson (decision AC). The kind fixes the status a cancellation may have."""

    FAMILY = "family"
    """The family: ``cancelled`` when late, ``not_held`` when in time."""
    MAINTAINER = "maintainer"
    """The maintainer: always ``not_held`` - it costs nothing (decision M)."""
    NO_SHOW = "no_show"
    """Nobody came: always ``cancelled``, without a time."""


class CancellationChannel(enum.StrEnum):
    """How a cancellation reached the maintainer (decision AC)."""

    WHATSAPP = "whatsapp"
    PHONE = "phone"
    EMAIL = "email"


class CancellationReason(enum.StrEnum):
    """The reason given for a family's late cancellation or a no-show (decision AC, M21): closed and optional, never
    free text and never a health value. Nothing computes with it."""

    EMERGENCY = "emergency"
    SCHOOL = "school"
    OTHER = "other"


# The table of the billing spec's "Cancellations", which ``CancellationRequest`` checks first: a kind only on a
# cancelled or not_held lesson; no_show only cancelled and without time or channel; maintainer only not_held and with
# a time; no time and no channel without a kind.
CK_LESSON_CANCELLATION = (
    "(cancellation_kind IS NOT NULL OR (cancelled_at IS NULL AND cancellation_channel IS NULL))"
    " AND (cancellation_kind IS NULL"
    " OR (cancellation_kind = 'family' AND status IN ('cancelled', 'not_held'))"
    " OR (cancellation_kind = 'maintainer' AND status = 'not_held' AND cancelled_at IS NOT NULL)"
    " OR (cancellation_kind = 'no_show' AND status = 'cancelled' AND cancelled_at IS NULL"
    " AND cancellation_channel IS NULL))"
)


# A reason only on a cancelled lesson with a kind (M21); `ck_lesson_cancellation` keeps the maintainer's kind off a
# cancelled lesson. `IS NOT NULL` is explicit: a comparison with a missing kind is NULL, which a CHECK lets through.
CK_LESSON_CANCELLATION_REASON = (
    "cancellation_reason IS NULL OR (status = 'cancelled' AND cancellation_kind IS NOT NULL)"
)


def _enum_values(enum_type: type[enum.StrEnum]) -> list[str]:
    return [item.value for item in enum_type]


class Lesson(TimestampMixin, BillingBase):
    """One appointment of one student (billing spec, "A lesson's life").

    Rule G holds in the database: minutes are divisible by 15 and the lesson's own rate (PD3), if any, by 4 - so
    every amount is a whole cent. ``billable`` is only ever true for a ``held`` or ``cancelled`` lesson.
    ``student_party_id`` and ``payer_party_id`` are ``RESTRICT``: the CRM's delete guard names a party with a lesson
    before the database refuses it (PD9).
    """

    __tablename__ = "lesson"
    __table_args__ = BillingBase.extend_table_args(
        UniqueConstraint("student_party_id", "starts_at", name="uq_lesson_student_start"),
        CheckConstraint("minutes > 0 AND minutes % 15 = 0", name="ck_lesson_quarter_hour_minutes"),
        CheckConstraint(
            "rate_cents_per_hour >= 0 AND rate_cents_per_hour % 4 = 0", name="ck_lesson_quarter_hour_cents"
        ),
        CheckConstraint("NOT billable OR status IN ('held', 'cancelled')", name="ck_lesson_billable_status"),
        CheckConstraint(CK_LESSON_CANCELLATION, name="ck_lesson_cancellation"),
        CheckConstraint(CK_LESSON_CANCELLATION_REASON, name="ck_lesson_cancellation_reason"),
        # The delete guard asks for a party's lessons as payer, as it does for the student (uq_lesson_student_start).
        Index("ix_lesson_payer_party_id", "payer_party_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)

    student_party_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("core.party.id", ondelete="RESTRICT"), nullable=False
    )

    subject: Mapped[str] = mapped_column(Text, nullable=False)
    """The label of the calendar title (``Mathe``), not a ``core.subject`` (PD4)."""
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    minutes: Mapped[int] = mapped_column(nullable=False)

    status: Mapped[LessonStatus] = mapped_column(
        Enum(
            LessonStatus,
            name="lesson_status",
            schema="billing",
            values_callable=_enum_values,
        ),
        nullable=False,
        default=LessonStatus.PLANNED,
        server_default=text("'planned'"),
    )
    billable: Mapped[bool] = mapped_column(nullable=False, default=False, server_default=false())

    payer_party_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("core.party.id", ondelete="RESTRICT"), nullable=True
    )
    """Who pays, stored when the lesson becomes billable (PD1): the CRM's payer then, kept when ``pays_for`` changes
    later. ``None`` while the lesson is not billable, and for a billable one whose student had several payers."""

    calendar_event_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("billing.calendar_event.id", ondelete="RESTRICT"), nullable=True, unique=True
    )
    """The occurrence the lesson comes from; ``None`` for a lesson added by hand. ``RESTRICT``: only the import deletes
    an occurrence with its lesson, and the lesson first."""

    rate_cents_per_hour: Mapped[int | None] = mapped_column(nullable=True)
    """The lesson's own rate (PD3); ``None`` resolves the student's rate or the default."""
    note: Mapped[str | None] = mapped_column(Text, nullable=True)

    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    """When a person first decided the lesson's outcome (decision AA): a write that says it is a person's decision and
    sets a status other than ``planned`` or sets ``billable``. ``None`` while nobody decided - and again once the
    lesson returns to ``planned``; the import never sets it."""

    cancellation_kind: Mapped[CancellationKind | None] = mapped_column(
        Enum(CancellationKind, name="cancellation_kind", schema="billing", values_callable=_enum_values),
        nullable=True,
    )
    """Who cancelled (decision AC); ``None`` for a lesson without a recorded cancellation. A status set through
    ``update_lesson`` clears it with the other details."""
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    """When the cancellation reached the maintainer, on a whole minute; required for ``maintainer``, ``None`` for a
    ``no_show`` and for a family's cancellation recorded without a time."""
    cancellation_channel: Mapped[CancellationChannel | None] = mapped_column(
        Enum(CancellationChannel, name="cancellation_channel", schema="billing", values_callable=_enum_values),
        nullable=True,
    )
    """Through which channel the cancellation came; optional, never for a ``no_show``."""
    cancellation_reason: Mapped[CancellationReason | None] = mapped_column(
        Enum(CancellationReason, name="cancellation_reason", schema="billing", values_callable=_enum_values),
        nullable=True,
    )
    """The reason given for a ``cancelled`` lesson, as sent (M21); cleared with the other details."""
