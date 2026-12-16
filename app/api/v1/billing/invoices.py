from datetime import UTC, datetime

from fastapi import APIRouter

from app.api.v1.common import DBSession, Page, PageQuery, error_responses
from app.core.auth import Scope, require_scopes
from app.services.billing import invoices as invoices_service
from app.services.billing import preview as preview_service
from app.services.billing.errors import (
    LessonNotFoundError,
    MixedPayersError,
    SevdeskRefusedError,
    SevdeskUnavailableError,
)

from .params import BillingConfig, PartIds, Sevdesk
from .schemas import BillableLessonResponse, InvoicePreviewRequest, InvoicePreviewResponse

router = APIRouter()


@router.get("/billable-lessons", dependencies=[require_scopes(Scope.BILLING_READ)])
async def list_billable_lessons(params: PageQuery, session: DBSession) -> Page[BillableLessonResponse]:
    """List the open lessons by start - billable, ended and not charged yet - each once, with its route: `invoice`,
    or `manual` for a payer billed by hand. A lesson leaves the list when it is charged."""
    billable, total = await invoices_service.list_billable_lessons(
        session, limit=params.limit, offset=params.offset, now=datetime.now(UTC)
    )
    return Page.of([BillableLessonResponse.from_billable(item) for item in billable], total=total, params=params)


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
