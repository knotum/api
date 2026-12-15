"""The caller: what a token carries, and a person's own account - their password and their sessions
(user-authentication spec, "Self-service")."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Path, status
from fastapi.responses import JSONResponse

from app.api.v1.common import DBSession, Page, PageQuery, domain_error_response, error_responses
from app.core.auth import Principal
from app.core.auth.dependencies import AuthConfig, require_scopes
from app.services.auth import self_service
from app.services.auth.errors import (
    InvalidCurrentPasswordError,
    UserAccountNotFoundError,
    UserAccountStateError,
    UserSessionNotFoundError,
    WeakPasswordError,
)

from .params import Myself, MyselfByPassword
from .schemas import MeResponse, OwnSession, PasswordChangeRequest

router = APIRouter(prefix="/me")

# No scope: any valid token may ask what it carries.
AnyPrincipal = Annotated[Principal, require_scopes()]
SessionId = Annotated[UUID, Path(description="ID of one of the caller's sessions, as `GET /me/sessions` lists it.")]


@router.get("")
async def get_me(principal: AnyPrincipal) -> MeResponse:
    """Report what the calling token carries. Answers from the token alone, without asking the database."""
    return MeResponse.from_principal(principal)


@router.post(
    "/password",
    status_code=status.HTTP_204_NO_CONTENT,
    response_model=None,
    responses=error_responses(
        WeakPasswordError, InvalidCurrentPasswordError, UserAccountNotFoundError, UserAccountStateError
    ),
)
async def change_own_password(
    request: PasswordChangeRequest, session: DBSession, settings: AuthConfig, principal: MyselfByPassword
) -> JSONResponse | None:
    """Change the caller's password; it needs a token of a password login and the current password.

    A wrong current password counts towards the login's lock, and while the login is locked the right one is refused
    with the same `invalid_current_password`. A change ends every other session of the account and the unused
    invitations and resets; the calling session stays.
    """
    denial = await self_service.change_own_password(
        session, settings, principal, current_password=request.current_password, new_password=request.new_password
    )
    # Returned, not raised: the counted failure and its audit entry must commit (decision O).
    return domain_error_response(denial) if denial is not None else None


@router.get("/sessions")
async def list_own_sessions(params: PageQuery, session: DBSession, principal: Myself) -> Page[OwnSession]:
    """List the caller's live sessions, newest first; `current` marks the one the calling token belongs to."""
    sessions, total = await self_service.list_own_sessions(session, principal, **params.model_dump())
    items = [OwnSession.from_model(item, current_session_id=principal.session_id) for item in sessions]
    return Page.of(items, total=total, params=params)


@router.delete(
    "/sessions/{session_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=error_responses(UserSessionNotFoundError),
)
async def end_own_session(session_id: SessionId, session: DBSession, principal: Myself) -> None:
    """End one of the caller's live sessions, so its refresh token stops working; its access tokens live out their
    short lifetime. Ending the calling session logs the caller out."""
    await self_service.end_own_session(session, principal, session_id)
