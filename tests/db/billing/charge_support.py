"""Charges for the billing tests: an invoice row and a lesson's charge on it, as an invoice create would store them,
and the ``Charging`` the lesson writes take. The rows are written directly; every value is synthetic.
"""

import datetime as dt
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db.models import Invoice, InvoiceState, Lesson, LessonCharge, RateSource
from app.services.billing.prepaid import Charging

CHARGING = Charging(3000, "application", "operator")
"""What a lesson write charges with in a test: the default rate of 3000 cents per hour, as the ``client`` fixture's."""


async def charge(
    session: AsyncSession, lesson_id: uuid.UUID, *, voided: bool = False, rate_cents_per_hour: int = 3000
) -> LessonCharge:
    """Charge the lesson on a new invoice of its payer - its student without one; ``voided`` voids the charge."""
    lesson = await session.get(Lesson, lesson_id)
    assert lesson is not None
    invoice = Invoice(
        id=uuid.uuid4(),
        payer_party_id=lesson.payer_party_id or lesson.student_party_id,
        state=InvoiceState.FAILED if voided else InvoiceState.CREATED,
        sevdesk_contact_id="1",
        invoice_date=dt.date(2026, 12, 15),
        delivery_from=lesson.starts_at.date(),
        head_text="Synthetic head",
        foot_text="Synthetic foot",
        total_cents=lesson.minutes // 15 * (rate_cents_per_hour // 4),
        principal_type="application",
        principal_id="operator",
    )
    session.add(invoice)
    await session.flush()
    lesson_charge = LessonCharge(
        lesson_id=lesson.id,
        invoice_id=invoice.id,
        student_party_id=lesson.student_party_id,
        minutes=lesson.minutes,
        rate_cents_per_hour=rate_cents_per_hour,
        rate_source=RateSource.STUDENT,
        amount_cents=invoice.total_cents,
        description="Synthetic position",
        part_name="Mathe-Online",
        principal_type="application",
        principal_id="operator",
        voided_at=dt.datetime(2026, 12, 15, 13, tzinfo=dt.UTC) if voided else None,
        void_reason="failed" if voided else None,
    )
    session.add(lesson_charge)
    await session.flush()
    return lesson_charge
