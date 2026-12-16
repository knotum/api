from fastapi import APIRouter

from app.api.v1.common import Page, PageQuery
from app.core.auth import Scope, require_scopes

from .params import PartIds
from .schemas import BillableSubject

router = APIRouter(prefix="/subjects")


@router.get("", dependencies=[require_scopes(Scope.BILLING_READ)])
async def list_subjects(params: PageQuery, part_ids: PartIds) -> Page[BillableSubject]:
    """List the subject labels that have a sevDesk part (`SEVDESK__PART_IDS`), alphabetically: a lesson with one of
    them never meets `subject_without_part`. Reads the configuration only - in `SEVDESK__MODE=fake` without
    `SEVDESK__PART_IDS`, the fake's labels, as the invoice preview takes them."""
    labels = sorted(part_ids)
    page = labels[params.offset : params.offset + params.limit]
    return Page.of([BillableSubject(label=label) for label in page], total=len(labels), params=params)
