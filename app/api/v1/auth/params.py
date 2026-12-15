"""Parameter aliases the auth routes share."""

from typing import Annotated

from fastapi import Path

from app.core.auth import ApplicationPrincipal, Principal, Scope, UserPrincipal
from app.core.auth.dependencies import require_application_scopes, require_scopes, require_user_scopes
from app.core.auth.inputs import DiscordUserId

LoginClient = Annotated[ApplicationPrincipal, require_application_scopes(Scope.AUTH_USERS_LOGIN)]
"""A client acting on a person's behalf: `auth:users:login` in `application` mode; a person's token is refused
whatever it carries."""

ExchangeClient = Annotated[ApplicationPrincipal, require_application_scopes(Scope.AUTH_USERS_EXCHANGE)]
"""The bot acting for the Discord user who sent a command: `auth:users:exchange` in `application` mode; a person's
token is refused whatever it carries."""

Myself = Annotated[UserPrincipal, require_user_scopes(Scope.ACCOUNT_SELF)]
"""A person acting on their own account (`account:self`); an application's token is refused whatever it carries."""

MyselfByPassword = Annotated[UserPrincipal, require_user_scopes(Scope.ACCOUNT_SELF, password_login=True)]
"""A person acting on their own account who logged in with their password (decision S)."""

ManageUsers = Annotated[Principal, require_scopes(Scope.AUTH_USERS_MANAGE)]
"""The caller of an admin route (`auth:users:manage`); its principal is the actor of the audit entry."""

DiscordUserIdPath = Annotated[DiscordUserId, Path(description="The Discord user's snowflake, as a decimal string.")]
