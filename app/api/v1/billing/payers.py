from datetime import UTC, datetime

from fastapi import APIRouter, status

from app.api.v1.common import DBSession, error_responses
from app.core.auth import Scope, require_scopes
from app.services.billing import lessons as lessons_service
from app.services.billing import payers as payers_service
from app.services.billing.errors import (
    DeferralNotAfterTodayError,
    LessonChargedError,
    LessonNotFoundError,
    PrepaidAccountAlreadyOpenError,
    PrepaidAccountClosedError,
    SevdeskContactAlreadyLinkedError,
)
from app.services.crm.errors import PartyNotFoundError

from .params import BillingWriter, Charger, LessonId, PartyId, StudentId
from .schemas import (
    DeferralPutRequest,
    DeferralResponse,
    LessonPayerResponse,
    ManualBillingPutRequest,
    ManualBillingResponse,
    SevdeskContactPutRequest,
    SevdeskContactResponse,
    StudentPayerResponse,
)

router = APIRouter()


@router.get(
    "/students/{party_id}/payer",
    dependencies=[require_scopes(Scope.BILLING_READ)],
    responses=error_responses(PartyNotFoundError),
)
async def get_student_payer(party_id: StudentId, session: DBSession) -> StudentPayerResponse:
    """Read who pays for a student now, whether that payer has a sevDesk contact, and whether it is billed by hand.

    A lesson that becomes billable stores this payer; lessons that are billable already keep theirs.
    """
    return StudentPayerResponse.from_model(await payers_service.get_student_payer(session, party_id))


@router.post(
    "/lessons/{lesson_id}/resolve-payer",
    responses=error_responses(LessonNotFoundError, LessonChargedError, PrepaidAccountClosedError),
)
async def resolve_lesson_payer(lesson_id: LessonId, session: DBSession, charging: Charger) -> LessonPayerResponse:
    """Resolve the payer of a billable lesson afresh and store it, replacing the payer it got when it became billable.

    A lesson that is not billable has no payer and stays as it is. A lesson charged on an invoice keeps the payer it
    was billed to. A lesson charged to a credit account follows the new payer's route: charged to its account at the
    same rate, or its charge voided; a charge on a closed credit account is frozen, and a new payer is then
    `prepaid_account_closed`.
    """
    lesson = await lessons_service.resolve_lesson_payer(session, lesson_id, charging=charging)
    return LessonPayerResponse.from_model(lesson)


@router.put(
    "/parties/{party_id}/sevdesk-contact",
    dependencies=[require_scopes(Scope.BILLING_WRITE)],
    responses=error_responses(PartyNotFoundError, SevdeskContactAlreadyLinkedError),
)
async def put_sevdesk_contact(
    party_id: PartyId, request: SevdeskContactPutRequest, session: DBSession
) -> SevdeskContactResponse:
    """Link the party to its sevDesk contact, the recipient of its invoices. Idempotent.

    A party has one contact and a contact one party: another link is removed first.
    """
    contact = await payers_service.link_sevdesk_contact(session, party_id, request.sevdesk_contact_id)
    return SevdeskContactResponse.from_model(contact)


@router.delete(
    "/parties/{party_id}/sevdesk-contact",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[require_scopes(Scope.BILLING_WRITE)],
    responses=error_responses(PartyNotFoundError),
)
async def delete_sevdesk_contact(party_id: PartyId, session: DBSession) -> None:
    """Remove the party's sevDesk contact link. Idempotent: a party without one answers 204 too."""
    await payers_service.unlink_sevdesk_contact(session, party_id)


@router.put(
    "/parties/{party_id}/manual-billing",
    dependencies=[require_scopes(Scope.BILLING_WRITE)],
    responses=error_responses(PartyNotFoundError, PrepaidAccountAlreadyOpenError),
)
async def put_manual_billing(
    party_id: PartyId, request: ManualBillingPutRequest, session: DBSession
) -> ManualBillingResponse:
    """Mark the party as a payer billed by hand: their lessons never reach a draft. Idempotent.

    A payer with an open credit account is `prepaid_account_already_open`: its lessons are settled to the account."""
    return ManualBillingResponse.from_model(
        await payers_service.put_manual_payer(session, party_id, **request.model_dump())
    )


@router.delete(
    "/parties/{party_id}/manual-billing",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[require_scopes(Scope.BILLING_WRITE)],
    responses=error_responses(PartyNotFoundError),
)
async def delete_manual_billing(party_id: PartyId, session: DBSession) -> None:
    """Unmark the party; its lessons are billed by invoice again. Idempotent: an unmarked party answers 204 too."""
    await payers_service.delete_manual_payer(session, party_id)


@router.put(
    "/parties/{party_id}/deferral",
    responses=error_responses(PartyNotFoundError, DeferralNotAfterTodayError),
)
async def put_deferral(
    party_id: PartyId, request: DeferralPutRequest, session: DBSession, principal: BillingWriter
) -> DeferralResponse:
    """Defer the payer's block until a day, or move its deferral there. Idempotent.

    `until` is a day in `Europe/Berlin` after today, else `deferral_not_after_today`. The block shows as `deferred`
    until the day before and is `ready` again on that day; a new open lesson of the payer joins it meanwhile. A
    deferral only groups: the invoice preview and the create ignore it. The deferral keeps the party from being
    deleted until it is deleted."""
    deferral = await payers_service.put_deferral(
        session,
        party_id,
        until=request.until,
        now=datetime.now(UTC),
        principal_type=principal.principal_type,
        principal_id=str(principal.principal_id),
    )
    return DeferralResponse.from_model(deferral)


@router.delete(
    "/parties/{party_id}/deferral",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[require_scopes(Scope.BILLING_WRITE)],
    responses=error_responses(PartyNotFoundError),
)
async def delete_deferral(party_id: PartyId, session: DBSession) -> None:
    """Release the payer's block ("bill now"). Idempotent: a party without a deferral answers 204 too."""
    await payers_service.delete_deferral(session, party_id)
