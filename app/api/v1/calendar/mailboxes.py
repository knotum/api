from fastapi import APIRouter, Response, status

from app.api.v1.common import DBSession, Page, PageQuery, error_responses
from app.core.auth import Scope, require_scopes
from app.services.calendar import mailboxes as mailboxes_service
from app.services.calendar.errors import MailboxAlreadyExistsError, MailboxNotFoundError

from .params import MailboxId
from .schemas import Mailbox, MailboxCreateRequest, MailboxUpdateRequest

# There is no delete route: a mailbox is switched off with `active: false`. Every route needs `calendar:manage`,
# reads too: who sees the mailboxes sees whose calendar the knotum API writes.
router = APIRouter(prefix="/mailboxes")


@router.get("", dependencies=[require_scopes(Scope.CALENDAR_MANAGE)])
async def list_mailboxes(params: PageQuery, session: DBSession) -> Page[Mailbox]:
    """List the lesson mailboxes by address, ignoring case."""
    mailboxes, total = await mailboxes_service.list_mailboxes(session, limit=params.limit, offset=params.offset)
    return Page.of([Mailbox.from_model(mailbox) for mailbox in mailboxes], total=total, params=params)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    dependencies=[require_scopes(Scope.CALENDAR_MANAGE)],
    responses=error_responses(MailboxAlreadyExistsError),
)
async def create_mailbox(request: MailboxCreateRequest, session: DBSession) -> Mailbox:
    """Add a lesson mailbox, active, and store the job that brings its Graph subscription in line.

    An address that equals a stored one but for case is `mailbox_already_exists`.
    """
    mailbox = await mailboxes_service.create_mailbox(session, address=request.address, rules=request.rules)
    return Mailbox.from_model(mailbox)


@router.patch(
    "/{mailbox_id}",
    dependencies=[require_scopes(Scope.CALENDAR_MANAGE)],
    responses=error_responses(MailboxNotFoundError),
)
async def update_mailbox(mailbox_id: MailboxId, request: MailboxUpdateRequest, session: DBSession) -> Mailbox:
    """Switch a mailbox off or on, or set its rules; a change stores the job that brings Graph in line.

    Only the fields that are sent change; an empty body, or one that changes nothing, writes nothing.
    """
    sent = {name: getattr(request, name) for name in request.model_fields_set}
    return Mailbox.from_model(await mailboxes_service.update_mailbox(session, mailbox_id, **sent))


@router.post(
    "/{mailbox_id}/sync",
    status_code=status.HTTP_202_ACCEPTED,
    response_class=Response,
    dependencies=[require_scopes(Scope.CALENDAR_MANAGE)],
    responses=error_responses(MailboxNotFoundError),
)
async def sync_mailbox(mailbox_id: MailboxId, session: DBSession) -> None:
    """Ask for a sync of an active mailbox's calendar: the job is stored, and the jobs worker runs it. For a mailbox
    that is inactive at the time of the request nothing is stored. Answers without a body."""
    await mailboxes_service.request_sync(session, mailbox_id)
