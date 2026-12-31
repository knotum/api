from fastapi import APIRouter

from app.api.v1.common import DBSession, Page, PageQuery
from app.core.auth import Scope, require_scopes
from app.services.billing.subject_parts import linked_parts

from .params import SevdeskAccountId
from .schemas import BillableSubject

router = APIRouter(prefix="/subjects")


@router.get("", dependencies=[require_scopes(Scope.BILLING_READ)])
async def list_subjects(params: PageQuery, session: DBSession, account_id: SevdeskAccountId) -> Page[BillableSubject]:
    """List the subject labels that have a sevDesk part, alphabetically: the titles of the CRM subjects linked to one in
    the configured sevDesk account. A lesson with one of them never meets `subject_without_part`. Calls no sevDesk;
    `GET /subject-parts` lists the subjects without a link too."""
    labels = sorted(await linked_parts(session, account_id))
    page = labels[params.offset : params.offset + params.limit]
    return Page.of([BillableSubject(label=label) for label in page], total=len(labels), params=params)
