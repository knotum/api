"""Creating an invoice draft in sevDesk (billing spec, "Pricing, charges and invoices", "Invoice states", PD2, PD4,
PD10, decision R; money rules 8 and 10; SF6-1).

The create repeats the preview and compares its fingerprint (PD2), then follows ADR 0010's steps: the invoice row in
state ``pending`` and one charge per lesson are committed, ``saveInvoice`` is sent once and never repeated, and the
outcome is stored in a second transaction. The request-wide session is one transaction, so ``create_invoice`` takes
the ``Database`` and opens two short sessions of its own: one before the call, one after.

- **Before anything is stored** the client must be able to send: a missing ``SEVDESK__HOUR_UNIT_ID`` or
  ``SEVDESK__CONTACT_PERSON_ID`` is ``sevdesk_refused``, and so is the fake client of ``SEVDESK__MODE=fake`` on a
  database that is not local (``local_host_class``): its drafts exist nowhere, so its charges belong on demo data only.
- **Before the call.** The lessons are locked ``FOR UPDATE`` first: of two creates naming one lesson, the second waits
  for the first to commit, finds its charge and is ``lesson_charged`` before it sends anything. Then the preview runs
  on the locked lessons - its blockers, its prices (``builder.price``), its routes (``route_lesson``), its findings
  (``lesson_findings``) - so nothing changes between what is compared and what is stored. A blocker is
  ``invoice_blocked``, another fingerprint ``preview_outdated``; neither stores or sends anything.
- **``dry_run``** (PD10) is known before anything is stored: the client's ``plans_writes``. The answer is the planned
  draft with the ``saveInvoice`` request the client planned; no row is written and nothing leaves.
- **The outcome needs proof.** ``failed`` only when sevDesk rejected the request (a ``4xx``,
  ``IntegrationRejectedError``) or the knotum API refused to send it (``IntegrationRefusedError``); its charges are
  voided. Everything else - a
  lost connection, a ``5xx``, an answer that cannot be read - is ``unknown``, and its charges stay active until a
  reconcile decides. The outcome is stored only on a row still ``pending``: one a reconcile resolved keeps its state.
- **Read-back** (money rule 10). After a ``2xx`` the invoice and its positions are read back; there must be as many
  positions as the draft submitted, and their gross sum, sevDesk's ``sumGross`` and its ``sumNet`` must each equal
  ``total_cents`` to the cent: the knotum API sends no VAT, so a net sum that differs shows a changed tax. A
  difference, a refused listing or a read that fails sets ``drift``: the draft is not proven, and nothing is corrected
  silently.

The draft carries what the preview planned, each position named by the part's name frozen at the preview (PD4), and
never a ``customerInternalNote`` (decision R). No log line names a person, a contact or a sevDesk id.
"""

import uuid
from collections.abc import Mapping, Sequence
from contextlib import AsyncExitStack, nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import Database
from app.core.db.local_host import NotLocalError, local_host_class
from app.core.db.models import Invoice, InvoiceState, Lesson, LessonCharge, RateSource
from app.core.logging import get_logger
from app.integrations.errors import IntegrationRefusedError, IntegrationRejectedError
from app.integrations.sevdesk.invoices import InvoiceDraft, PositionDraft
from app.integrations.transport import PlannedRequest

from . import builder
from .charges import active_charge, void_invoice_charges
from .errors import InvoiceBlockedError, LessonChargedError, PreviewOutdatedError, SevdeskRefusedError
from .preview import InvoicePreview, preview_invoice
from .sevdesk import SevdeskApi, SevdeskConnect, translated

FAILED_VOID_REASON = "failed"
"""Why a failed create's charges were voided: sevDesk rejected the draft, or it was never sent."""

logger = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class PlannedDraft:
    """What a create in ``dry_run`` answers (PD10): the planned invoice and the request it would have sent."""

    lesson_ids: tuple[uuid.UUID, ...]
    payer_id: uuid.UUID
    invoice: builder.PlannedInvoice
    fingerprint: str
    request: PlannedRequest


@dataclass(frozen=True, slots=True)
class _ReadBack:
    """What the read-back proved: sevDesk's ``sumGross``, status and number - ``None`` where the read did not
    answer - and whether the sum differs or is not proven."""

    sum_cents: int | None
    status: int | None
    number: str | None
    drift: bool


@dataclass(frozen=True, slots=True)
class _Created:
    sevdesk_invoice_id: int
    read_back: _ReadBack


async def create_invoice(
    database: Database,
    connect: SevdeskConnect,
    lesson_ids: Sequence[uuid.UUID],
    fingerprint: str,
    *,
    part_ids: Mapping[str, int],
    default_cents_per_hour: int,
    principal_type: str,
    principal_id: str,
    now: datetime,
) -> Invoice | PlannedDraft:
    """Create the draft for ``lesson_ids`` whose preview had ``fingerprint``; return the invoice as stored - in
    state ``created``, ``failed`` or ``unknown`` - or, in ``dry_run``, the ``PlannedDraft``.

    Before anything is stored a refusal of the connection is ``sevdesk_refused`` and a failed read
    ``sevdesk_unavailable``; then ``lesson_not_found``, ``mixed_payers``, ``lesson_charged``, ``invoice_blocked`` and
    ``preview_outdated`` answer as the module says. Once the pending row is committed sevDesk's answer is not raised
    but stored as the invoice's state; a failure of the database in the second session, or a cancellation, can still
    raise, and leaves the row ``pending`` - charged, as a reconcile finds it.
    """
    async with AsyncExitStack() as stack:
        async with translated("invoice_create"):
            client = await stack.enter_async_context(connect())
        refuse_unsendable(client, database)

        async with database.session() as session:
            preview = await _ready(
                session,
                client,
                lesson_ids,
                fingerprint,
                part_ids=part_ids,
                default_cents_per_hour=default_cents_per_hour,
                now=now,
            )
            assert preview.invoice is not None and preview.payer_id is not None
            assert preview.sevdesk_contact_id is not None and preview.fingerprint is not None
            assert client.hour_unit_id is not None
            draft = invoice_draft(
                preview.invoice, contact_id=int(preview.sevdesk_contact_id), hour_unit_id=client.hour_unit_id
            )
            if client.plans_writes:
                async with translated("invoice_create"):
                    planned = await client.save_invoice(draft)
                assert isinstance(planned, PlannedRequest)
                return PlannedDraft(
                    lesson_ids=preview.lesson_ids,
                    payer_id=preview.payer_id,
                    invoice=preview.invoice,
                    fingerprint=preview.fingerprint,
                    request=planned,
                )
            invoice_id = await _store_pending(
                session, preview, principal_type=principal_type, principal_id=principal_id
            )

        # Committed: the row and its charges exist before the request leaves (money rule 8).
        outcome = await save_draft(client, draft, invoice_id, total_cents=preview.invoice.total_cents)

    async with database.session() as session:
        return await store_outcome(session, invoice_id, outcome)


def invoice_draft(
    invoice: builder.PlannedInvoice | builder.PlannedTopup, *, contact_id: int, hour_unit_id: int
) -> InvoiceDraft:
    """The ``saveInvoice`` draft of a planned invoice or top-up: its dates and texts, and per position the subject's
    part, the part's name frozen at the preview (PD4), the description, the minutes and the frozen rate. No
    ``customerInternalNote`` (decision R)."""
    return InvoiceDraft(
        contact_id=contact_id,
        invoice_date=invoice.invoice_date,
        delivery_date=invoice.delivery_from,
        delivery_date_until=invoice.delivery_until,
        header=invoice.header,
        tax_text=invoice.tax_text,
        head_text=invoice.head_text,
        foot_text=invoice.foot_text,
        time_to_pay=invoice.time_to_pay_days,
        positions=tuple(
            PositionDraft(
                name=position.part_name,
                minutes=position.minutes,
                price_cents=position.rate_cents_per_hour,
                unity_id=hour_unit_id,
                part_id=position.part_id,
                text=position.description,
            )
            for position in invoice.positions
        ),
    )


def refuse_unsendable(client: SevdeskApi, database: Database) -> None:
    """Refuse, before anything is stored, a create whose draft could not be sent - so no click leaves a ``failed``
    row behind - or whose drafts the fake client would keep only in memory while its charges land on a database
    that is not local."""
    for name, value in [("HOUR_UNIT_ID", client.hour_unit_id), ("CONTACT_PERSON_ID", client.contact_person_id)]:
        if value is None:
            logger.warning("invoice_create_refused", setting=name)
            raise SevdeskRefusedError(f"SEVDESK__{name} is not set")
    if client.writes_in_process:
        # The engine's URL carries the cache size `Database.from_url` adds; any other parameter still refuses.
        url = database.engine.url.difference_update_query(["prepared_statement_cache_size"])
        try:
            local_host_class(url.render_as_string(hide_password=False))
        except NotLocalError:
            logger.warning("invoice_create_refused", setting="MODE")
            raise SevdeskRefusedError("The fake sevDesk creates invoices only on a local database") from None


async def _ready(
    session: AsyncSession,
    client: SevdeskApi,
    lesson_ids: Sequence[uuid.UUID],
    fingerprint: str,
    *,
    part_ids: Mapping[str, int],
    default_cents_per_hour: int,
    now: datetime,
) -> InvoicePreview:
    """Lock the lessons, then preview them on the open client: a charged lesson is ``lesson_charged``, a blocker
    ``invoice_blocked``, another fingerprint ``preview_outdated``."""
    # In the order of their ids, so two creates naming overlapping lessons never wait for each other in a circle.
    await session.execute(select(Lesson.id).where(Lesson.id.in_(set(lesson_ids))).order_by(Lesson.id).with_for_update())
    charged = list(await session.scalars(select(Lesson.id).where(Lesson.id.in_(set(lesson_ids)), active_charge())))
    if charged:
        raise LessonChargedError(f"{len(charged)} of the lessons have an active charge")

    preview = await preview_invoice(
        session,
        lambda: nullcontext(client),
        lesson_ids,
        part_ids=part_ids,
        default_cents_per_hour=default_cents_per_hour,
        now=now,
    )
    if preview.blockers:
        raise InvoiceBlockedError(f"the preview reports {len(preview.blockers)} blockers")
    if preview.fingerprint != fingerprint:
        raise PreviewOutdatedError("the fingerprint differs from the selection's now")
    return preview


async def _store_pending(
    session: AsyncSession, preview: InvoicePreview, *, principal_type: str, principal_id: str
) -> uuid.UUID:
    """The invoice in state ``pending`` and one charge per position, frozen as planned (decisions F and O). Its
    ``created_at`` is the database clock at the insert, not the transaction's start: the reconcile's graces count
    from it (``RECONCILE_GRACE`` and ``UNKNOWN_RECONCILE_GRACE`` in ``invoice_actions.py``).

    No party lock is taken: every party named here - the payer, each student - is named by a locked lesson under a
    ``RESTRICT`` key, so none can be deleted before this transaction ends."""
    assert preview.invoice is not None and preview.payer_id is not None and preview.sevdesk_contact_id is not None
    planned = preview.invoice
    invoice = Invoice(
        id=uuid.uuid4(),
        payer_party_id=preview.payer_id,
        state=InvoiceState.PENDING,
        sevdesk_contact_id=preview.sevdesk_contact_id,
        invoice_date=planned.invoice_date,
        delivery_from=planned.delivery_from,
        delivery_until=planned.delivery_until,
        head_text=planned.head_text,
        foot_text=planned.foot_text,
        total_cents=planned.total_cents,
        principal_type=principal_type,
        principal_id=principal_id,
        created_at=func.clock_timestamp(),
    )
    session.add(invoice)
    await session.flush()
    session.add_all(
        LessonCharge(
            lesson_id=position.lesson_id,
            invoice_id=invoice.id,
            student_party_id=position.student_id,
            minutes=position.minutes,
            rate_cents_per_hour=position.rate_cents_per_hour,
            rate_source=RateSource(position.rate_source.value),
            amount_cents=position.amount_cents,
            description=position.description,
            part_name=position.part_name,
            principal_type=principal_type,
            principal_id=principal_id,
        )
        for position in planned.positions
    )
    await session.flush()
    return invoice.id


async def save_draft(
    client: SevdeskApi, draft: InvoiceDraft, invoice_id: uuid.UUID, *, total_cents: int
) -> InvoiceState | _Created:
    """Send ``saveInvoice`` once - never repeated, whatever it answers - and read a created draft back.

    ``failed`` needs proof: a rejection (``4xx``) or a refusal before sending. Anything else that goes wrong is
    ``unknown``: the draft may exist."""
    try:
        saved = await client.save_invoice(draft)
    except (IntegrationRejectedError, IntegrationRefusedError) as exc:
        logger.warning("invoice_create_failed", invoice_id=str(invoice_id), error=type(exc).__name__, status=exc.status)
        return InvoiceState.FAILED
    except Exception as exc:  # OutcomeUnknownError, and whatever else leaves the outcome unproven
        logger.warning("invoice_create_unknown", invoice_id=str(invoice_id), error=type(exc).__name__)
        return InvoiceState.UNKNOWN
    if isinstance(saved, PlannedRequest):
        # Not sent: the mode changed under the client. Nothing exists in sevDesk.
        logger.warning("invoice_create_failed", invoice_id=str(invoice_id), error="PlannedRequest", status=None)
        return InvoiceState.FAILED
    sevdesk_invoice_id = saved.invoice.id
    read_back = await _read_back(
        client, sevdesk_invoice_id, invoice_id, position_count=len(draft.positions), total_cents=total_cents
    )
    return _Created(sevdesk_invoice_id, read_back)


async def _read_back(
    client: SevdeskApi, sevdesk_invoice_id: int, invoice_id: uuid.UUID, *, position_count: int, total_cents: int
) -> _ReadBack:
    """The created draft read back: the positions' number against ``position_count``, the number submitted, and their
    gross sum, sevDesk's ``sumGross`` and its ``sumNet`` each against ``total_cents`` (money rule 10). The number shows
    a lost or an added position the sums cannot: one of 0 cents. A read that fails, a draft that is not found, a refused
    listing, or an invoice or a position without its sum leaves the draft unproven: ``drift``."""
    try:
        invoice = await client.get_invoice(sevdesk_invoice_id)
        positions = await client.invoice_positions(sevdesk_invoice_id)
    except Exception as exc:  # the draft exists: a failed read flags it, it never fails the create
        logger.warning("invoice_create_read_back_failed", invoice_id=str(invoice_id), error=type(exc).__name__)
        return _ReadBack(sum_cents=None, status=None, number=None, drift=True)
    if invoice is None:
        logger.warning("invoice_create_read_back_failed", invoice_id=str(invoice_id), error="not found")
        return _ReadBack(sum_cents=None, status=None, number=None, drift=True)
    sums = [position.sum_gross_cents for position in positions]
    proven = None not in sums and invoice.sum_gross_cents is not None
    positions_cents = sum(cents for cents in sums if cents is not None)
    drift = (
        not proven
        or len(positions) != position_count
        or positions_cents != total_cents
        or invoice.sum_gross_cents != positions_cents
        or invoice.sum_net_cents != total_cents
    )
    if drift:
        logger.warning("invoice_create_drift", invoice_id=str(invoice_id))
    return _ReadBack(
        sum_cents=invoice.sum_gross_cents, status=invoice.status, number=invoice.invoice_number, drift=drift
    )


async def store_outcome(session: AsyncSession, invoice_id: uuid.UUID, outcome: InvoiceState | _Created) -> Invoice:
    """Store the call's outcome on the invoice, if it is still ``pending``; a ``failed`` one's charges are voided.

    A reconcile may have resolved the row meanwhile: its state stands, and the call's outcome is only logged - at error
    level when sevDesk saved a draft the row does not name, a draft no invoice row holds. Billing's only alert path is a
    job's finding (``REPORT_LABEL`` in ``app/workers/jobs.py``), which a request has not."""
    invoice = await session.scalar(select(Invoice).where(Invoice.id == invoice_id).with_for_update())
    assert invoice is not None, "an invoice row is never deleted"
    if invoice.state is not InvoiceState.PENDING:
        if isinstance(outcome, _Created) and invoice.sevdesk_invoice_id != str(outcome.sevdesk_invoice_id):
            logger.error(
                "invoice_create_draft_unbound",
                invoice_id=str(invoice_id),
                state=invoice.state.value,
                sevdesk_invoice_id=outcome.sevdesk_invoice_id,
            )
        else:
            logger.warning("invoice_create_outcome_kept", invoice_id=str(invoice_id), state=invoice.state.value)
        return invoice

    match outcome:
        case _Created(sevdesk_invoice_id=sevdesk_invoice_id, read_back=read_back):
            invoice.state = InvoiceState.CREATED
            invoice.sevdesk_invoice_id = str(sevdesk_invoice_id)
            invoice.sevdesk_number = read_back.number
            invoice.sevdesk_status = read_back.status
            invoice.sevdesk_total_cents = read_back.sum_cents
            invoice.drift = read_back.drift
            if read_back.status is not None:
                invoice.refreshed_at = datetime.now(UTC)
        case InvoiceState.FAILED:
            invoice.state = InvoiceState.FAILED
            await void_invoice_charges(session, invoice_id, FAILED_VOID_REASON)
        case _:
            invoice.state = InvoiceState.UNKNOWN
    await session.flush()
    await session.refresh(invoice)
    return invoice
