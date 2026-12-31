from fastapi import APIRouter, status

from app.api.v1.common import DBSession, Page, PageQuery, error_responses
from app.core.auth import Scope, require_scopes
from app.services.billing import subject_parts as subject_parts_service
from app.services.billing.errors import (
    SevdeskPartUnknownError,
    SevdeskRefusedError,
    SevdeskUnavailableError,
    SubjectPartChangedError,
)
from app.services.crm.errors import SubjectNotFoundError

from .params import Sevdesk, SevdeskAccountId, SubjectId
from .schemas import SevdeskPartResponse, SubjectPartRequest, SubjectPartResponse

router = APIRouter()


@router.get("/subject-parts", dependencies=[require_scopes(Scope.BILLING_READ)])
async def list_subject_parts(
    params: PageQuery, session: DBSession, account_id: SevdeskAccountId
) -> Page[SubjectPartResponse]:
    """List every CRM subject by title with the sevDesk part it is billed as: `part_id` is `null` while the subject has
    no link in the configured sevDesk account, and its lessons are `subject_without_part`. Calls no sevDesk; the
    parts' names are in `GET /sevdesk-parts`."""
    links, total = await subject_parts_service.list_subject_links(session, account_id, **params.model_dump())
    return Page.of([SubjectPartResponse.from_model(link) for link in links], total=total, params=params)


@router.put(
    "/subject-parts/{subject_id}",
    dependencies=[require_scopes(Scope.BILLING_WRITE)],
    responses=error_responses(
        SubjectNotFoundError,
        SubjectPartChangedError,
        SevdeskPartUnknownError,
        SevdeskUnavailableError,
        SevdeskRefusedError,
    ),
)
async def put_subject_part(
    subject_id: SubjectId, request: SubjectPartRequest, session: DBSession, sevdesk: Sevdesk
) -> SubjectPartResponse:
    """Link the subject to a sevDesk part, from now on: a lesson whose label is the subject's title is billed as it,
    without a restart. Stored charges and invoices stay as they are.

    sevDesk is read first: a part the account does not list is `sevdesk_part_unknown`. When the subject has another
    link than `expected_part_id` by now, it is `subject_part_changed` and nothing changes; the part that is linked
    already is no conflict. Writes nothing to sevDesk. A read that fails is `sevdesk_unavailable`, a refused
    configuration `sevdesk_refused`."""
    link = await subject_parts_service.link_subject(
        session,
        sevdesk,
        subject_id,
        part_id=int(request.part_id),
        expected_part_id=int(request.expected_part_id) if request.expected_part_id is not None else None,
    )
    return SubjectPartResponse.from_model(link)


@router.delete(
    "/subject-parts/{subject_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[require_scopes(Scope.BILLING_WRITE)],
    responses=error_responses(SubjectNotFoundError, SevdeskRefusedError),
)
async def delete_subject_part(subject_id: SubjectId, session: DBSession, account_id: SevdeskAccountId) -> None:
    """Remove the subject's link in the configured sevDesk account; idempotent. Its open lessons are
    `subject_without_part` until it is linked again; stored charges and invoices stay as they are. Without a configured
    account it is `sevdesk_refused`. Calls no sevDesk."""
    await subject_parts_service.unlink_subject(session, account_id, subject_id)


@router.get(
    "/sevdesk-parts",
    dependencies=[require_scopes(Scope.BILLING_READ)],
    responses=error_responses(SevdeskUnavailableError, SevdeskRefusedError),
)
async def list_sevdesk_parts(params: PageQuery, sevdesk: Sevdesk) -> Page[SevdeskPartResponse]:
    """List the parts of the configured sevDesk account by name, for the choice of a subject's part. Reads sevDesk and
    stores nothing: a read that fails is `sevdesk_unavailable`, a refused configuration `sevdesk_refused`."""
    parts = await subject_parts_service.list_sevdesk_parts(sevdesk)
    page = parts[params.offset : params.offset + params.limit]
    return Page.of([SevdeskPartResponse.from_model(part) for part in page], total=len(parts), params=params)
