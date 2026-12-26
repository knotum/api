import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.common import DBSession, Page, error_responses
from app.core.auth import Scope, require_scopes
from app.services.billing import invoice_actions as actions_service
from app.services.billing import invoice_create as create_service
from app.services.billing import invoices as invoices_service
from app.services.billing import preview as preview_service
from app.services.billing.errors import (
    InvoiceBlockedError,
    InvoiceNotFoundError,
    InvoiceReconcileTooEarlyError,
    InvoiceStateError,
    LessonChargedError,
    LessonNotFoundError,
    MixedPayersError,
    PrepaidAccountClosedError,
    PreviewOutdatedError,
    SevdeskRefusedError,
    SevdeskUnavailableError,
)

from .params import (
    INVOICE_LOCATION,
    BillableLessonListQuery,
    BillingConfig,
    BillingDatabase,
    BillingWriter,
    InvoiceId,
    InvoiceListQuery,
    PartIds,
    Sevdesk,
)
from .schemas import (
    InvoiceCreateRequest,
    InvoiceDetailResponse,
    InvoicePreviewRequest,
    InvoicePreviewResponse,
    InvoiceReconcileResponse,
    InvoiceRefreshResponse,
    InvoiceResponse,
    InvoiceSummaryResponse,
    LessonResponse,
    PlannedDraftResponse,
)

router = APIRouter()


@router.get("/billable-lessons", dependencies=[require_scopes(Scope.BILLING_READ)])
async def list_billable_lessons(
    params: BillableLessonListQuery, session: DBSession, settings: BillingConfig
) -> Page[LessonResponse]:
    """List the open lessons by start - billable, ended and not charged yet - each once, with its stored payer and
    its name, its route (`invoice`, `manual` for a payer billed by hand, or `prepaid` inside the window of the payer's
    open credit account) and its price as the invoice preview would freeze it now. A lesson leaves the list when it is
    charged. Calls no sevDesk.

    `lesson_id`, repeated, reads the rows of a block: the open lessons among the ids, also of a block without a
    payer; more than 100 ids are a `422`."""
    reads, total = await invoices_service.list_billable_lessons(
        session,
        limit=params.limit,
        offset=params.offset,
        now=datetime.now(UTC),
        default_cents_per_hour=settings.default_rate_cents_per_hour,
        payer_id=params.payer_id,
        lesson_ids=params.lesson_id,
    )
    return Page.of([LessonResponse.from_model(read) for read in reads], total=total, params=params)


# A preview stores nothing, so it reads (`billing:read`), though it is a `POST`: its body is a selection.
@router.post(
    "/invoices/preview",
    dependencies=[require_scopes(Scope.BILLING_READ)],
    responses=error_responses(LessonNotFoundError, MixedPayersError, SevdeskUnavailableError, SevdeskRefusedError),
)
async def preview_invoice(
    request: InvoicePreviewRequest,
    session: DBSession,
    sevdesk: Sevdesk,
    part_ids: PartIds,
    settings: BillingConfig,
) -> InvoicePreviewResponse:
    """Preview the invoice for lessons of one payer: the positions with their frozen rates, the texts, the dates, the
    total and a fingerprint - or every blocker at once, with no invoice. Warnings block nothing. Stores nothing.

    Only a selection without a blocker reads sevDesk, for the parts' names. Lessons of more than one stored payer are
    `mixed_payers`; an id without a lesson `lesson_not_found`. A sevDesk read that fails, or answers what the preview
    cannot use - a configured part sevDesk does not list - is `sevdesk_unavailable`; a configuration that is refused
    - no token, the account not confirmed - is `sevdesk_refused`.
    """
    preview = await preview_service.preview_invoice(
        session,
        sevdesk,
        request.lesson_ids,
        part_ids=part_ids,
        default_cents_per_hour=settings.default_rate_cents_per_hour,
        now=datetime.now(UTC),
    )
    return InvoicePreviewResponse.from_model(preview)


# The answer's status depends on the mode, so both bodies are documented here and the response model is left out.
@router.post(
    "/invoices",
    status_code=status.HTTP_201_CREATED,
    response_model=None,
    responses={
        status.HTTP_201_CREATED: {
            "model": InvoiceResponse,
            "description": "The invoice as stored: `created`, `failed` or `unknown`.",
        },
        status.HTTP_200_OK: {
            "model": PlannedDraftResponse,
            "description": "In `dry_run`: the draft it would have created; nothing stored, nothing sent.",
        },
        **error_responses(
            LessonNotFoundError,
            MixedPayersError,
            InvoiceBlockedError,
            LessonChargedError,
            PreviewOutdatedError,
            SevdeskUnavailableError,
            SevdeskRefusedError,
        ),
    },
)
async def create_invoice(
    request: InvoiceCreateRequest,
    response: Response,
    database: BillingDatabase,
    sevdesk: Sevdesk,
    part_ids: PartIds,
    settings: BillingConfig,
    principal: BillingWriter,
) -> InvoiceResponse | PlannedDraftResponse:
    """Create the sevDesk draft for the lessons of a preview, with that preview's fingerprint.

    The preview is repeated: a blocker is `invoice_blocked`, a lesson charged meanwhile - by another create, say -
    `lesson_charged`, and a selection that would make another invoice now - a changed rate, duration, payer, part
    name or day - `preview_outdated`; none of them stores or sends anything. Then the invoice and one charge per lesson
    are stored as `pending` before `saveInvoice` is sent, exactly once. The answer is `201` with the invoice in the
    state the call proved: `created` - read back, `drift` set when a sum, gross or net, or the number of positions
    differs from what was sent, or they could not be read back to prove them equal -, `failed` when sevDesk rejected
    the draft or it was never sent (the lessons are open again), or `unknown` when the outcome is not proven (the
    lessons stay charged until a reconcile decides). In `dry_run` it answers `200` with the planned draft and the
    request it would have sent, and stores nothing. The `Location` header of a `201` points to the invoice.

    A sevDesk read that fails before anything is stored is `sevdesk_unavailable`; a configuration that is refused -
    no token, the account not confirmed, no hour unit or contact person, the fake sevDesk on a database that is not
    local - `sevdesk_refused`."""
    created = await create_service.create_invoice(
        database,
        sevdesk,
        request.lesson_ids,
        request.fingerprint,
        part_ids=part_ids,
        default_cents_per_hour=settings.default_rate_cents_per_hour,
        principal_type=principal.principal_type,
        principal_id=str(principal.principal_id),
        now=datetime.now(UTC),
    )
    if isinstance(created, create_service.PlannedDraft):
        response.status_code = status.HTTP_200_OK
        return PlannedDraftResponse.from_model(created)
    response.headers["Location"] = INVOICE_LOCATION.format(invoice_id=created.id)
    async with database.session(write=False) as session:
        return InvoiceResponse.from_model(
            await invoices_service.get_invoice(session, created.id, now=datetime.now(UTC))
        )


@router.get("/invoices", dependencies=[require_scopes(Scope.BILLING_READ)])
async def list_invoices(params: InvoiceListQuery, session: DBSession) -> Page[InvoiceResponse]:
    """List the invoices of one view, newest first: by invoice date, then by when they were stored, then by id, so
    paging is stable. Each carries its kind, its payer's name, its lesson count - a top-up's minutes instead -, and its
    display state and open amount as of today in Berlin; the view selects by that same display state, so a view, its
    count in `GET /invoices/summary` and its items agree. Only the invoices the knotum API created are listed. Calls no
    sevDesk."""
    reads, total = await invoices_service.list_invoices(
        session,
        limit=params.limit,
        offset=params.offset,
        now=datetime.now(UTC),
        view=params.view,
        q=params.q,
        payer_id=params.payer_id,
        kind=params.kind,
    )
    return Page.of([InvoiceResponse.from_model(read) for read in reads], total=total, params=params)


@router.get("/invoices/summary", dependencies=[require_scopes(Scope.BILLING_READ)])
async def get_invoice_summary(session: DBSession) -> InvoiceSummaryResponse:
    """The invoice list at a glance: the number of invoices in each view - each the `total` of `GET /invoices` with
    that `view` -, the open sum over the view `open` with a part payment counted by what is left, when the invoice
    refresh last succeeded, and whether the knotum API sends invoices. As of today in Berlin; calls no sevDesk."""
    return InvoiceSummaryResponse.from_model(await invoices_service.invoice_summary(session, now=datetime.now(UTC)))


@router.get(
    "/invoices/{invoice_id}",
    dependencies=[require_scopes(Scope.BILLING_READ)],
    responses=error_responses(InvoiceNotFoundError),
)
async def get_invoice(invoice_id: InvoiceId, session: DBSession) -> InvoiceDetailResponse:
    """One invoice as listed, with its positions - every charge by the lesson's start, voided ones included, each naming
    its student; a top-up's positions per child and subject, in the order they were sent - and a history derived from
    stored columns only: created, sent, partly paid, paid, overdue, cancelled or discarded. Calls no sevDesk."""
    return InvoiceDetailResponse.from_detail(
        await invoices_service.get_invoice_detail(session, invoice_id, now=datetime.now(UTC))
    )


# The actions on a stored invoice (billing spec, "Invoice states", "Credit accounts"): each reads sevDesk before it
# changes anything, and a read that fails changes nothing.
_ACTION_ERRORS = error_responses(InvoiceNotFoundError, InvoiceStateError, SevdeskUnavailableError, SevdeskRefusedError)
_RECONCILE_ERRORS = error_responses(
    InvoiceNotFoundError,
    InvoiceStateError,
    InvoiceReconcileTooEarlyError,
    SevdeskUnavailableError,
    SevdeskRefusedError,
)


@router.post(
    "/invoices/{invoice_id}/reconcile", dependencies=[require_scopes(Scope.BILLING_WRITE)], responses=_RECONCILE_ERRORS
)
async def reconcile_invoice(invoice_id: InvoiceId, session: DBSession, sevdesk: Sevdesk) -> InvoiceReconcileResponse:
    """Resolve a `pending` or `unknown` invoice: is its draft in sevDesk?

    Reads every invoice of the sevDesk contact frozen on the invoice - not the payer's contact now - and looks for
    invoices of type `RE` sevDesk created at most five minutes before the invoice was stored that no other invoice
    names. Exactly one whose gross and net sums and positions (quantity, price, description) equal the invoice's makes
    it `created`; none at all makes it `failed` and opens its lessons again; several, or invoices that differ, leave it
    as it is, and the answer lists them as `candidates` to compare in sevDesk. An invoice written by hand for the
    contact in the meantime is a candidate too and may keep this one undecided: reconcile first, then write by hand.
    A `pending` invoice stored less than three minutes ago (its create may still be running) and an `unknown` one stored
    less than 15 minutes ago (sevDesk may still be saving its draft) are `invoice_reconcile_too_early`: try later. Any
    other state is `invoice_state`. A sevDesk read that fails or lists less than it counts is `sevdesk_unavailable`
    and changes nothing."""
    reconciled = await actions_service.reconcile_invoice(session, sevdesk, invoice_id)
    return InvoiceReconcileResponse.from_model(await _read(session, invoice_id), reconciled)


@router.post("/invoices/{invoice_id}/refresh", responses=_ACTION_ERRORS)
async def refresh_invoice(
    invoice_id: InvoiceId, session: DBSession, sevdesk: Sevdesk, principal: BillingWriter
) -> InvoiceRefreshResponse:
    """Read a draft or an issued invoice from sevDesk: its status, number, positions, sums and payment state.

    A draft sevDesk reports issued (status 200 or more) becomes `issued`. What sevDesk reports paid, its gross sum,
    the day it was paid, the due day and when it was sent are stored, and the display state follows from them.
    `drift` is set when a sum, gross or net, or the positions differ from what was sent, and `differences` names which;
    it is cleared when they agree again. An invoice sevDesk does not know - a draft deleted there, which `discard` then
    records - is flagged `sevdesk_missing` and keeps everything else as last read, with empty `differences`; the next
    successful read clears the flag. A refresh never changes a lesson's charge, and the scheduled refresh does exactly
    the same once a day.

    The refresh that first reads a top-up issued posts its credit: one entry on its account with sevDesk's gross sum and
    invoice date. A later refresh posts nothing. No credit is posted for a sum of 0 or below, for a top-up sevDesk
    reports cancelled (status 1000 with nothing paid) or on a closed account. An issued top-up's `drift` stays `false`,
    whatever its positions: `sevdesk_amount_differs` shows when sevDesk's sum and the credit differ or a credit is
    missing. An invoice without a sevDesk draft is `invoice_state`; a sevDesk read that fails is `sevdesk_unavailable`
    and stores nothing, and so is an issued invoice's read that lacks the invoice date, the gross sum or the paid
    amount, or reports a paid amount below 0 or a payment term that is no whole number of days; a draft's such read
    stores no payment state and answers as usual."""
    refreshed = await actions_service.refresh_invoice(
        session,
        sevdesk,
        invoice_id,
        now=datetime.now(UTC),
        principal_type=principal.principal_type,
        principal_id=str(principal.principal_id),
    )
    return InvoiceRefreshResponse.from_model(await _read(session, invoice_id), refreshed.differences)


@router.post(
    "/invoices/{invoice_id}/discard", dependencies=[require_scopes(Scope.BILLING_WRITE)], responses=_ACTION_ERRORS
)
async def discard_invoice(invoice_id: InvoiceId, session: DBSession, sevdesk: Sevdesk) -> InvoiceResponse:
    """Record that a draft was deleted in sevDesk: `discarded`, and its lessons are open again.

    Only after sevDesk answers that the draft does not exist. A draft that still exists, and any invoice that is no
    draft - an issued one, whatever sevDesk says - are `invoice_state`; a sevDesk read that fails is
    `sevdesk_unavailable`. Neither changes a charge."""
    await actions_service.discard_invoice(session, sevdesk, invoice_id)
    return InvoiceResponse.from_model(await _read(session, invoice_id))


@router.post(
    "/invoices/{invoice_id}/mark-cancelled",
    dependencies=[require_scopes(Scope.BILLING_WRITE)],
    responses=error_responses(
        InvoiceNotFoundError,
        InvoiceStateError,
        PrepaidAccountClosedError,
        SevdeskUnavailableError,
        SevdeskRefusedError,
    ),
)
async def mark_invoice_cancelled(invoice_id: InvoiceId, session: DBSession, sevdesk: Sevdesk) -> InvoiceResponse:
    """Record that an issued invoice was cancelled in sevDesk (Storno): `cancelled`, and its lessons are open again.

    Only when the invoices of the sevDesk contact frozen on the invoice, read whole, hold exactly one cancellation
    (`SR`) that names the invoice as its origin and whose gross sum (`sumGross`) is the invoice's gross sum negated, to
    the cent; the net sums are not compared. A partial cancellation, none, and an invoice that is not issued are
    `invoice_state`; a sevDesk read that fails or lists less than it counts is `sevdesk_unavailable`. Neither changes a
    charge. This is the one way an issued invoice's charges change. A cancelled top-up's credit is voided; on a closed
    account, which stays at balance 0, that is `prepaid_account_closed` and changes nothing."""
    await actions_service.mark_invoice_cancelled(session, sevdesk, invoice_id)
    return InvoiceResponse.from_model(await _read(session, invoice_id))


@router.post(
    "/invoices/{invoice_id}/accept-sevdesk-amount",
    responses=error_responses(
        InvoiceNotFoundError,
        InvoiceStateError,
        PrepaidAccountClosedError,
        SevdeskUnavailableError,
        SevdeskRefusedError,
    ),
)
async def accept_sevdesk_amount(
    invoice_id: InvoiceId, session: DBSession, sevdesk: Sevdesk, principal: BillingWriter
) -> InvoiceResponse:
    """Accept the sum sevDesk shows for an issued top-up as its credit: the answer to `sevdesk_amount_differs`.

    Reads the top-up from sevDesk first - the invoice and its positions, as a refresh does, without holding any lock
    while sevDesk answers - and stores what it read. Then, if the gross sum read differs from the active credit, the
    credit is voided (the row stays) and one with the sum read is posted, in one transaction; the same sum changes
    nothing. Afterwards the top-up carries neither `drift` nor `sevdesk_amount_differs` and leaves `attention`. Two
    calls at once leave one active credit. Only reads sevDesk: up to three requests.

    An invoice that is no issued top-up, or one sevDesk does not know, reports cancelled (settle it with
    `mark-cancelled`) or no longer reports issued, is `invoice_state`, and so is a sum of 0 or below, and a read that
    another one stored meanwhile contradicts: refresh and try again. A closed account, which stays at balance 0, is
    `prepaid_account_closed`; a read that fails or does not parse is `sevdesk_unavailable`, a refused configuration
    `sevdesk_refused`. Each changes nothing."""
    await actions_service.accept_sevdesk_amount(
        session,
        sevdesk,
        invoice_id,
        now=datetime.now(UTC),
        principal_type=principal.principal_type,
        principal_id=str(principal.principal_id),
    )
    return InvoiceResponse.from_model(await _read(session, invoice_id))


async def _read(session: AsyncSession, invoice_id: uuid.UUID) -> invoices_service.InvoiceRead:
    """The invoice as a response shows it: with its display state as of now."""
    return await invoices_service.get_invoice(session, invoice_id, now=datetime.now(UTC))
