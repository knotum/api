from fastapi import APIRouter, Response, status

from app.api.v1.common import DBSession, Page, error_responses
from app.core.auth import Scope, require_scopes
from app.services.billing import prepaid as prepaid_service
from app.services.billing.errors import (
    PayerBilledByHandError,
    PrepaidAccountAlreadyOpenError,
    PrepaidAccountNotFoundError,
    PrepaidAccountStartsBeforeLastCloseError,
)
from app.services.crm.errors import PartyNotFoundError

from .params import PREPAID_ACCOUNT_LOCATION, AccountId, PrepaidAccountListQuery
from .schemas import PrepaidAccountCreateRequest, PrepaidAccountResponse, PrepaidAccountUpdateRequest

router = APIRouter(prefix="/prepaid-accounts")


@router.get("", dependencies=[require_scopes(Scope.BILLING_READ)])
async def list_prepaid_accounts(params: PrepaidAccountListQuery, session: DBSession) -> Page[PrepaidAccountResponse]:
    """List credit accounts, newest `opened_on` first, each with its balance at the time of the request and the
    students its payer pays for."""
    reads, total = await prepaid_service.list_prepaid_accounts(
        session, limit=params.limit, offset=params.offset, payer_id=params.payer_id
    )
    return Page.of([PrepaidAccountResponse.from_model(read) for read in reads], total=total, params=params)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    dependencies=[require_scopes(Scope.BILLING_WRITE)],
    responses=error_responses(
        PartyNotFoundError,
        PayerBilledByHandError,
        PrepaidAccountAlreadyOpenError,
        PrepaidAccountStartsBeforeLastCloseError,
    ),
)
async def open_prepaid_account(
    request: PrepaidAccountCreateRequest, response: Response, session: DBSession
) -> PrepaidAccountResponse:
    """Open a credit account for a payer, at balance 0. From `opened_on` on, the payer's lessons without an active
    charge are settled to it, not invoiced. A payer has one open account at a time, and a new one starts on or after
    the day the last one closed. A payer billed by hand is `payer_billed_by_hand`: remove the mark first
    (`DELETE /parties/{party_id}/manual-billing`). The `Location` header points to it."""
    account = await prepaid_service.open_prepaid_account(
        session,
        request.payer_id,
        opened_on=request.opened_on,
        default_topup_cents=request.default_topup_cents,
        note=request.note,
    )
    response.headers["Location"] = PREPAID_ACCOUNT_LOCATION.format(account_id=account.id)
    return PrepaidAccountResponse.from_model(await prepaid_service.prepaid_account_read(session, account.id))


@router.get(
    "/{account_id}",
    dependencies=[require_scopes(Scope.BILLING_READ)],
    responses=error_responses(PrepaidAccountNotFoundError),
)
async def get_prepaid_account(account_id: AccountId, session: DBSession) -> PrepaidAccountResponse:
    """Read a credit account with its balance at the time of the request and the students its payer pays for."""
    return PrepaidAccountResponse.from_model(await prepaid_service.prepaid_account_read(session, account_id))


@router.patch(
    "/{account_id}",
    dependencies=[require_scopes(Scope.BILLING_WRITE)],
    responses=error_responses(PrepaidAccountNotFoundError),
)
async def update_prepaid_account(
    account_id: AccountId, request: PrepaidAccountUpdateRequest, session: DBSession
) -> PrepaidAccountResponse:
    """Change a credit account's default top-up or note. Only the fields that are sent change; an empty body changes
    nothing."""
    account = await prepaid_service.update_prepaid_account(session, account_id, **request.model_dump())
    return PrepaidAccountResponse.from_model(await prepaid_service.prepaid_account_read(session, account.id))
