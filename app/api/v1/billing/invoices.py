from datetime import UTC, datetime

from fastapi import APIRouter

from app.api.v1.common import DBSession, Page, PageQuery
from app.core.auth import Scope, require_scopes
from app.services.billing import invoices as invoices_service

from .schemas import BillableLessonResponse

router = APIRouter()


@router.get("/billable-lessons", dependencies=[require_scopes(Scope.BILLING_READ)])
async def list_billable_lessons(params: PageQuery, session: DBSession) -> Page[BillableLessonResponse]:
    """List the open lessons by start - billable, ended and not charged yet - each once, with its route: `invoice`,
    or `manual` for a payer billed by hand. A lesson leaves the list when it is charged."""
    billable, total = await invoices_service.list_billable_lessons(
        session, limit=params.limit, offset=params.offset, now=datetime.now(UTC)
    )
    return Page.of([BillableLessonResponse.from_billable(item) for item in billable], total=total, params=params)
