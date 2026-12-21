"""Errors the auth API declares itself: the OAuth2 ones (RFC 6749, section 5.2), and the refusal of a person's own
password change, which is returned like them."""

from app.api.v1.common import ApiError
from app.core.auth import Scope

INVALID_REQUEST = ApiError(422, code="invalid_request", detail="A required parameter is missing")
INVALID_CLIENT = ApiError(
    401,
    code="invalid_client",
    detail="Invalid client credentials",
    headers={"WWW-Authenticate": "Bearer"},
)
INVALID_GRANT = ApiError(400, code="invalid_grant", detail="Invalid credentials or refresh token")
INVALID_SCOPE = ApiError(400, code="invalid_scope", detail="Invalid requested scope")
UNAUTHORIZED_CLIENT = ApiError(400, code="unauthorized_client", detail="Client may not use this grant")
UNSUPPORTED_GRANT_TYPE = ApiError(400, code="unsupported_grant_type", detail="Unsupported grant_type")
INVALID_CURRENT_PASSWORD = ApiError(422, code="invalid_current_password", detail="The current password is wrong")
"""A person's own password change refused: a wrong current password, a locked login or none set up - one body for
all three. Not an OAuth2 code; returned rather than raised, so the counted failure commits."""
SESSION_ENDED = ApiError(
    401,
    code="unauthorized",
    detail="Invalid authentication credentials",
    headers={"WWW-Authenticate": f'Bearer scope="{Scope.ACCOUNT_SELF}"'},
)
"""The caller's session ended while their self-service request ran: word for word the 401 ``require_password_login``
answers when it had ended before, which every guarded route documents."""
