"""The caller: what its token carries, and - for a person who logged in with their password - their own password
and sessions (user-authentication spec, "Self-service")."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Path, Request, status
from fastapi.responses import JSONResponse

from app.api.v1.common import DBSession, Page, PageQuery, error_responses
from app.core.auth import Principal
from app.core.auth.dependencies import AuthConfig, require_scopes
from app.core.logging import bind_request_log_context
from app.services.auth import self_service
from app.services.auth.errors import UserSessionNotFoundError, WeakPasswordError
from app.services.auth.results import SelfServiceDenial

from .errors import INVALID_CURRENT_PASSWORD, SESSION_ENDED
from .params import AccountOwner
from .schemas import MeResponse, PasswordChangeRequest, UserSessionListItem

router = APIRouter()

_DENIALS = {
    SelfServiceDenial.INVALID_CURRENT_PASSWORD: INVALID_CURRENT_PASSWORD,
    SelfServiceDenial.SESSION_ENDED: SESSION_ENDED,
}

# No scope: any valid token may ask what it carries.
AnyPrincipal = Annotated[Principal, require_scopes()]

SessionId = Annotated[
    UUID, Path(description="ID of one of the caller's sessions.", examples=["5c1d7e2a-3b4f-4a6e-9d8c-7b6a5f4e3d2c"])
]


@router.get("/me")
async def get_me(principal: AnyPrincipal) -> MeResponse:
    """Report what the calling token carries. Answers from the token alone, without asking the database."""
    return MeResponse.from_principal(principal)


@router.post(
    "/me/password",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    responses=error_responses(INVALID_CURRENT_PASSWORD, WeakPasswordError),
)
async def change_my_password(
    request: Request, body: PasswordChangeRequest, session: DBSession, settings: AuthConfig, caller: AccountOwner
) -> JSONResponse | None:
    """Change the caller's password; it needs the current one and a token from a password login.

    A wrong current password counts toward the lock of the password login, and while it is locked the current
    password is refused even when right - the same `invalid_current_password` for both. A change ends every other
    session of the account and its unused invitation and reset tokens; the caller's session stays. An access token
    whose session has ended is a `401`, even before it expires.
    """
    denial = await self_service.change_password(
        session,
        settings,
        caller=caller,
        current_password=body.current_password,
        new_password=body.new_password,
    )
    return _refuse(request, denial) if denial is not None else None


@router.get("/me/sessions")
async def list_my_sessions(params: PageQuery, session: DBSession, caller: AccountOwner) -> Page[UserSessionListItem]:
    """List the caller's live sessions - every login of their account that has not ended - oldest first.

    An access token whose session has ended is a `401`, even before it expires.
    """
    sessions, total = await self_service.list_own_sessions(session, caller=caller, **params.model_dump())
    return Page.of(
        [UserSessionListItem.from_model(item, current_session_id=caller.session_id) for item in sessions],
        total=total,
        params=params,
    )


@router.delete(
    "/me/sessions/{session_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    responses=error_responses(UserSessionNotFoundError),
)
async def revoke_my_session(
    request: Request, session_id: SessionId, session: DBSession, caller: AccountOwner
) -> JSONResponse | None:
    """End one of the caller's live sessions, the current one included, so its refresh token stops working.

    Its access tokens are refused here at once - a `401` on every route of the caller's password and sessions - and
    live out their short lifetime elsewhere. A session of another person answers like an unknown one.
    """
    denial = await self_service.revoke_own_session(session, caller=caller, session_id=session_id)
    return _refuse(request, denial) if denial is not None else None


def _refuse(request: Request, denial: SelfServiceDenial) -> JSONResponse:
    """Answer a refused write. Returned, not raised: a counted failure and its audit entry must commit."""
    if denial is SelfServiceDenial.SESSION_ENDED:
        # The guard's reason for the same answer: the session ended a moment later.
        bind_request_log_context(request, auth_reason="session_ended")
    return _DENIALS[denial].response()
