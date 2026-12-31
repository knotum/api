from datetime import UTC, datetime

from fastapi import APIRouter

from app.api.v1.common import DBSession, Page
from app.core.auth import Scope, require_scopes
from app.services.billing import blocks as blocks_service

from .params import BillingConfig, PayerBlockListQuery, SevdeskAccountId
from .schemas import PayerBlockResponse, PayerBlockSummaryResponse

router = APIRouter(prefix="/billable-payers")


@router.get("", dependencies=[require_scopes(Scope.BILLING_READ)])
async def list_payer_blocks(
    params: PayerBlockListQuery, session: DBSession, settings: BillingConfig, account: SevdeskAccountId
) -> Page[PayerBlockResponse]:
    """List the open lessons as blocks, one per payer and route - one block is one invoice - ordered by the block's
    oldest lesson. A lesson without a stored payer forms a block of its own under its student.

    Each block carries its lessons' ids and total, its next lesson, its deferral and its state: `ready`, `deferred`
    or `blocked`, with the invoice preview's blockers and warnings that need no sevDesk read. Calls no sevDesk."""
    blocks, total = await blocks_service.list_payer_blocks(
        session,
        limit=params.limit,
        offset=params.offset,
        now=datetime.now(UTC),
        default_cents_per_hour=settings.default_rate_cents_per_hour,
        sevdesk_account_id=account,
        state=params.state,
    )
    return Page.of([PayerBlockResponse.from_model(block) for block in blocks], total=total, params=params)


@router.get("/summary", dependencies=[require_scopes(Scope.BILLING_READ)])
async def get_payer_block_summary(
    session: DBSession, settings: BillingConfig, account: SevdeskAccountId
) -> PayerBlockSummaryResponse:
    """The numbers above the blocks: the `ready` blocks and their total, the `deferred` blocks and their total, the
    `blocked` blocks, and the lessons not confirmed yet. Calls no sevDesk."""
    summary = await blocks_service.block_summary(
        session,
        now=datetime.now(UTC),
        default_cents_per_hour=settings.default_rate_cents_per_hour,
        sevdesk_account_id=account,
    )
    return PayerBlockSummaryResponse.from_model(summary)
