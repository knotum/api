import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.common import DBSession, Page, error_responses
from app.core.auth import Scope, require_scopes
from app.services.billing import invoices as invoices_service
from app.services.billing import prepaid as prepaid_service
from app.services.billing import statement as statement_service
from app.services.billing import topups as topups_service
from app.services.billing.berlin import berlin_day
from app.services.billing.errors import (
    InvoiceBlockedError,
    MixedPayersError,
    PayerBilledByHandError,
    PrepaidAccountAlreadyOpenError,
    PrepaidAccountChargedAheadError,
    PrepaidAccountClosedError,
    PrepaidAccountNotFoundError,
    PrepaidAccountNotSettledError,
    PrepaidAccountStartsBeforeLastCloseError,
    PrepaidAccountTopupOutstandingError,
    PrepaidEntryAlreadyVoidedError,
    PrepaidEntryNotFoundError,
    PrepaidEntryNotVoidableError,
    PreviewOutdatedError,
    SevdeskRefusedError,
    SevdeskUnavailableError,
    TopupAmountOutOfRangeError,
)
from app.services.crm.errors import PartyNotFoundError

from .params import (
    INVOICE_LOCATION,
    PREPAID_ACCOUNT_LOCATION,
    AccountId,
    BillingConfig,
    BillingDatabase,
    BillingWriter,
    Charger,
    EntryId,
    PartIds,
    PrepaidAccountListQuery,
    PrepaidStatementQuery,
    Sevdesk,
)
from .schemas import (
    InvoiceResponse,
    PlannedTopupDraftResponse,
    PrepaidAccountCreateRequest,
    PrepaidAccountResponse,
    PrepaidAccountUpdateRequest,
    PrepaidAdjustmentRequest,
    PrepaidEntryResponse,
    PrepaidEntryVoidRequest,
    PrepaidSettlementResponse,
    PrepaidStatementResponse,
    TopupCreateRequest,
    TopupPreviewRequest,
    TopupPreviewResponse,
)

router = APIRouter(prefix="/prepaid-accounts")


@router.get("", dependencies=[require_scopes(Scope.BILLING_READ)])
async def list_prepaid_accounts(
    params: PrepaidAccountListQuery, session: DBSession, settings: BillingConfig
) -> Page[PrepaidAccountResponse]:
    """List credit accounts, newest `opened_on` first, each with its balance at the time of the request, the students
    its payer pays for, `topup_pending` and `low_credit`. The filter `low_credit` selects the item's own flag, so the
    two cannot disagree."""
    reads, total = await prepaid_service.list_prepaid_accounts(
        session,
        limit=params.limit,
        offset=params.offset,
        now=datetime.now(UTC),
        default_cents_per_hour=settings.default_rate_cents_per_hour,
        payer_id=params.payer_id,
        low_credit_only=params.low_credit,
    )
    return Page.of([PrepaidAccountResponse.from_model(read) for read in reads], total=total, params=params)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    responses=error_responses(
        PartyNotFoundError,
        PayerBilledByHandError,
        PrepaidAccountAlreadyOpenError,
        PrepaidAccountStartsBeforeLastCloseError,
    ),
)
async def open_prepaid_account(
    request: PrepaidAccountCreateRequest, response: Response, session: DBSession, charging: Charger
) -> PrepaidSettlementResponse:
    """Open a credit account for a payer, at balance 0. From `opened_on` on, the payer's ticked lessons are charged to
    it, not invoiced: those ticked already that have no active charge are charged now and listed in
    `charged_lesson_ids`, and the balance counts them. A payer has one open account at a time, and a new one starts on
    or after the day the last one closed. A payer billed by hand is `payer_billed_by_hand`: remove the mark first
    (`DELETE /parties/{party_id}/manual-billing`). The `Location` header points to it."""
    settled = await prepaid_service.open_prepaid_account(
        session,
        request.payer_id,
        opened_on=request.opened_on,
        charging=charging,
        default_topup_cents=request.default_topup_cents,
        note=request.note,
    )
    response.headers["Location"] = PREPAID_ACCOUNT_LOCATION.format(account_id=settled.account.id)
    read = await _account(session, settled.account.id, charging.default_cents_per_hour)
    return PrepaidSettlementResponse.from_settlement(read, settled.charged_lesson_ids)


@router.get(
    "/{account_id}",
    dependencies=[require_scopes(Scope.BILLING_READ)],
    responses=error_responses(PrepaidAccountNotFoundError),
)
async def get_prepaid_account(
    account_id: AccountId, session: DBSession, settings: BillingConfig
) -> PrepaidAccountResponse:
    """Read a credit account with its balance at the time of the request, the students its payer pays for,
    `topup_pending` and `low_credit`."""
    return PrepaidAccountResponse.from_model(await _account(session, account_id, settings.default_rate_cents_per_hour))


@router.patch(
    "/{account_id}",
    dependencies=[require_scopes(Scope.BILLING_WRITE)],
    responses=error_responses(PrepaidAccountNotFoundError),
)
async def update_prepaid_account(
    account_id: AccountId, request: PrepaidAccountUpdateRequest, session: DBSession, settings: BillingConfig
) -> PrepaidAccountResponse:
    """Change a credit account's default top-up or note. Only the fields that are sent change; an empty body changes
    nothing."""
    account = await prepaid_service.update_prepaid_account(session, account_id, **request.model_dump())
    return PrepaidAccountResponse.from_model(await _account(session, account.id, settings.default_rate_cents_per_hour))


@router.post("/{account_id}/settle", responses=error_responses(PrepaidAccountNotFoundError))
async def settle_prepaid_account(
    account_id: AccountId, session: DBSession, charging: Charger
) -> PrepaidSettlementResponse:
    """Charge every lesson in the account's window that is ticked and has no active charge - a `prepaid` block's
    lessons - and list them in `charged_lesson_ids`. A tick charges its lesson itself, and opening the account charges
    the lessons ticked before; this settles any lesson left over, such as one ticked while the account was opened.
    Idempotent: a second call charges nothing. A closed account charges nothing: its lessons go to the invoice."""
    settled = await prepaid_service.settle_account(session, account_id, charging=charging)
    read = await _account(session, settled.account.id, charging.default_cents_per_hour)
    return PrepaidSettlementResponse.from_settlement(read, settled.charged_lesson_ids)


@router.get(
    "/{account_id}/statement",
    dependencies=[require_scopes(Scope.BILLING_READ)],
    responses=error_responses(PrepaidAccountNotFoundError),
)
async def get_prepaid_statement(
    account_id: AccountId, params: PrepaidStatementQuery, session: DBSession
) -> PrepaidStatementResponse:
    """Read a credit account's statement: its top-ups, adjustments and lessons by day - credits before lessons on the
    same day, then by when they were posted - with a running balance, in sections. Each top-up starts a section with
    the carry-over from the one before (negative included), the lessons per child and the remainder; rows before the
    first top-up form a section without one if one of them is active. Computed at the request; voided rows only with
    `include_voided`, and the sections are the same with them and without."""
    statement = await statement_service.prepaid_statement(
        session, account_id, now=datetime.now(UTC), include_voided=params.include_voided
    )
    return PrepaidStatementResponse.from_model(statement)


@router.post(
    "/{account_id}/entries",
    status_code=status.HTTP_201_CREATED,
    responses=error_responses(PrepaidAccountNotFoundError, PrepaidAccountClosedError),
)
async def add_prepaid_adjustment(
    account_id: AccountId, request: PrepaidAdjustmentRequest, session: DBSession, principal: BillingWriter
) -> PrepaidEntryResponse:
    """Post an adjustment to an open credit account: a correction by hand with its sign and a mandatory note, the one
    way to correct a balance. A top-up invoice written by hand in sevDesk is entered this way, named in the note. A
    closed account stays at balance 0: an adjustment to it is `prepaid_account_closed`."""
    entry = await prepaid_service.add_adjustment(
        session,
        account_id,
        amount_cents=request.amount_cents,
        note=request.note,
        effective_on=request.effective_on or berlin_day(datetime.now(UTC)),
        principal_type=principal.principal_type,
        principal_id=str(principal.principal_id),
    )
    return PrepaidEntryResponse.from_model(entry)


@router.post(
    "/{account_id}/entries/{entry_id}/void",
    dependencies=[require_scopes(Scope.BILLING_WRITE)],
    responses=error_responses(
        PrepaidAccountNotFoundError,
        PrepaidEntryNotFoundError,
        PrepaidEntryNotVoidableError,
        PrepaidEntryAlreadyVoidedError,
        PrepaidAccountClosedError,
    ),
)
async def void_prepaid_entry(
    account_id: AccountId, entry_id: EntryId, request: PrepaidEntryVoidRequest, session: DBSession
) -> PrepaidEntryResponse:
    """Void an adjustment of an open credit account: it stops counting, and the row stays with its reason. Only an
    adjustment is voided here: a top-up's credit or a lesson's charge - by the `id` the statement shows - is
    `prepaid_entry_not_voidable`; it follows its invoice or its lesson. On a closed account it is
    `prepaid_account_closed`."""
    entry = await prepaid_service.void_adjustment(session, account_id, entry_id, reason=request.reason)
    return PrepaidEntryResponse.from_model(entry)


@router.post(
    "/{account_id}/close",
    dependencies=[require_scopes(Scope.BILLING_WRITE)],
    responses=error_responses(
        PrepaidAccountNotFoundError,
        PrepaidAccountChargedAheadError,
        PrepaidAccountTopupOutstandingError,
        PrepaidAccountNotSettledError,
    ),
)
async def close_prepaid_account(
    account_id: AccountId, session: DBSession, settings: BillingConfig
) -> PrepaidAccountResponse:
    """Close a credit account at balance 0. While a lesson after today in `Europe/Berlin` is charged to it, the close
    is `prepaid_account_charged_ahead`: untick the lesson, or wait for its day. While a top-up of it is `pending`,
    `created` or `unknown`, it is `prepaid_account_topup_outstanding`: issue it in sevDesk and refresh it, discard it,
    or reconcile it. So it is while the credit of an issued one waits for `accept-sevdesk-amount`: accept
    it, or refresh the invoice if the accept is refused. Any other issued, cancelled, failed or discarded one never
    blocks. Any balance other than 0 is
    `prepaid_account_not_settled`: settle it with an adjustment or, a minus, with a top-up. `closed_on` becomes today -
    tomorrow if a lesson of today is charged - or the day the account opens, if that is later. From then on the
    payer's lessons go to the invoice, those found later inside the closed window included, and a new account may open
    on or after `closed_on`. A closed account is answered as it is."""
    account = await prepaid_service.close_prepaid_account(session, account_id, today=berlin_day(datetime.now(UTC)))
    return PrepaidAccountResponse.from_model(await _account(session, account.id, settings.default_rate_cents_per_hour))


_TOPUP_ERRORS = (
    PrepaidAccountNotFoundError,
    PrepaidAccountClosedError,
    MixedPayersError,
    TopupAmountOutOfRangeError,
)


# A preview stores nothing, so it reads (`billing:read`), though it is a `POST`: its body is a selection.
@router.post(
    "/{account_id}/topups/preview",
    dependencies=[require_scopes(Scope.BILLING_READ)],
    responses=error_responses(*_TOPUP_ERRORS, SevdeskUnavailableError, SevdeskRefusedError),
)
async def preview_topup(
    account_id: AccountId,
    request: TopupPreviewRequest,
    session: DBSession,
    sevdesk: Sevdesk,
    part_ids: PartIds,
    settings: BillingConfig,
) -> TopupPreviewResponse:
    """Preview a top-up invoice for the account: one position per child and subject - the subject's part, the minutes
    as hours, the child's rate valid today in Berlin, no date -, the sum beside the account's default top-up, the
    texts and a fingerprint - or its blockers, with no invoice. Stores nothing and changes no balance.

    Without `positions` it proposes the children, subjects and minutes of the last top-up in whole hours at today's
    rates (`proposed`) - a remainder top-up in quarter hours is skipped; without one, as before the account's first
    top-up, it proposes none, with a total of 0, and no error. `minutes` are whole hours; quarter hours only when the
    total pays the account's minus exactly - else, or with a total below 1 cent,
    `topup_amount_out_of_range`. A child the account's payer does not pay for now - not among the account's `students`
    - is `mixed_payers`. A closed account takes no top-up: `prepaid_account_closed`. Only a top-up without a
    blocker reads sevDesk, for the parts' names: a read that fails is `sevdesk_unavailable`, a refused configuration
    `sevdesk_refused`."""
    preview = await topups_service.preview_topup(
        session,
        sevdesk,
        account_id,
        None if request.positions is None else [position.as_request() for position in request.positions],
        part_ids=part_ids,
        default_cents_per_hour=settings.default_rate_cents_per_hour,
        now=datetime.now(UTC),
    )
    return TopupPreviewResponse.from_model(preview)


# The answer's status depends on the mode, so both bodies are documented here and the response model is left out.
@router.post(
    "/{account_id}/topups",
    status_code=status.HTTP_201_CREATED,
    response_model=None,
    responses={
        status.HTTP_201_CREATED: {
            "model": InvoiceResponse,
            "description": "The top-up invoice as stored: `created`, `failed` or `unknown`.",
        },
        status.HTTP_200_OK: {
            "model": PlannedTopupDraftResponse,
            "description": "In `dry_run`: the draft it would have created; nothing stored, nothing sent.",
        },
        **error_responses(
            *_TOPUP_ERRORS, InvoiceBlockedError, PreviewOutdatedError, SevdeskUnavailableError, SevdeskRefusedError
        ),
    },
)
async def create_topup(
    account_id: AccountId,
    request: TopupCreateRequest,
    response: Response,
    database: BillingDatabase,
    sevdesk: Sevdesk,
    part_ids: PartIds,
    settings: BillingConfig,
    principal: BillingWriter,
) -> InvoiceResponse | PlannedTopupDraftResponse:
    """Create the sevDesk draft of a top-up with a preview's positions and fingerprint. The draft carries no credit:
    no balance changes until sevDesk issues it.

    The preview is repeated: its errors answer as there, a blocker is `invoice_blocked`, and a top-up that would
    differ now - a rate, a part name, the payer's contact or the day changed, or a top-up of the account was stored
    since, so a second create with one preview's fingerprint - is `preview_outdated`; none of them stores or sends
    anything. Then the invoice and its positions are stored as `pending` before `saveInvoice` is sent, exactly once.
    The answer is `201` with the invoice in the state the call proved: `created` (`drift` when a sum, gross or net, or
    the number of positions differs from what was sent, or they could not be read back to prove them equal), `failed`
    (rejected or never sent) or `unknown` (not proven: a reconcile decides). In `dry_run` it answers `200` with the
    planned draft and stores nothing. The `Location` header of a `201` points to the invoice. A sevDesk read that fails
    before anything is stored is `sevdesk_unavailable`; a refused configuration - no token, the account not confirmed,
    no hour unit or contact person, the fake sevDesk on a database that is not local - `sevdesk_refused`."""
    created = await topups_service.create_topup(
        database,
        sevdesk,
        account_id,
        [position.as_request() for position in request.positions],
        request.fingerprint,
        part_ids=part_ids,
        default_cents_per_hour=settings.default_rate_cents_per_hour,
        principal_type=principal.principal_type,
        principal_id=str(principal.principal_id),
        now=datetime.now(UTC),
    )
    if isinstance(created, topups_service.PlannedTopupDraft):
        response.status_code = status.HTTP_200_OK
        return PlannedTopupDraftResponse.from_model(created)
    response.headers["Location"] = INVOICE_LOCATION.format(invoice_id=created.id)
    async with database.session(write=False) as session:
        return InvoiceResponse.from_model(
            await invoices_service.get_invoice(session, created.id, now=datetime.now(UTC))
        )


async def _account(
    session: AsyncSession, account_id: uuid.UUID, default_cents_per_hour: int
) -> prepaid_service.PrepaidAccountRead:
    """The account as a response shows it: its flags as of now in Berlin."""
    return await prepaid_service.prepaid_account_read(
        session, account_id, now=datetime.now(UTC), default_cents_per_hour=default_cents_per_hour
    )
