"""A person's own password and sessions under `/me`, run through the real app against the test database
(user-authentication spec, P1-2; AUTH-24)."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import AuthSettings, PasswordLogin, UserPrincipal, validate_access_token
from app.core.db.models import UserSession
from tests.db.auth.logins import LoginClientCredentials

pytestmark = pytest.mark.db

NEW_PASSWORD = "another horse battery staple"
INVALID_GRANT = {"detail": "Invalid credentials or refresh token", "code": "invalid_grant"}
INVALID_CURRENT_PASSWORD = {"detail": "The current password is wrong", "code": "invalid_current_password"}
SESSION_NOT_FOUND = {"detail": "Session not found", "code": "user_session_not_found"}


async def _login(
    token_api: AsyncClient, client: LoginClientCredentials, password: str, *, username: str = "anna.schmidt@example.org"
) -> httpx.Response:
    form = {"grant_type": "password", "username": username, "password": password}
    return await token_api.post("/token", auth=client.basic, data=form)


async def _logged_in(token_api: AsyncClient, client: LoginClientCredentials, password: str, **form: str) -> dict:
    response = await _login(token_api, client, password, **form)
    assert response.status_code == 200, response.text
    return response.json()


async def _refresh(token_api: AsyncClient, client: LoginClientCredentials, login: dict) -> httpx.Response:
    form = {"grant_type": "refresh_token", "refresh_token": login["refresh_token"]}
    return await token_api.post("/token", auth=client.basic, data=form)


async def _change(token_api: AsyncClient, login: dict, current_password: str) -> httpx.Response:
    body = {"current_password": current_password, "new_password": NEW_PASSWORD}
    return await token_api.post("/me/password", json=body, headers=_bearer(login))


def _bearer(login: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {login['access_token']}"}


def _sid(settings: AuthSettings, login: dict) -> UUID:
    principal = validate_access_token(login["access_token"], settings)
    assert isinstance(principal, UserPrincipal) and isinstance(principal.login, PasswordLogin)
    return principal.login.session_id


async def test_a_password_change_ends_every_other_session_and_open_resets_but_keeps_the_callers(
    token_api: AsyncClient,
    operator: AsyncClient,
    login_client,
    make_login_account,
    session: AsyncSession,
    password: str,
    auth_settings: AuthSettings,
    audit_events,
):
    account = await make_login_account()
    caller = await _logged_in(token_api, login_client, password)
    other = await _logged_in(token_api, login_client, password)
    reset = (await operator.post(f"/users/{account.id}/password-reset")).json()["token"]

    changed = await _change(token_api, caller, password)

    assert changed.status_code == 204, changed.text
    assert (await _refresh(token_api, login_client, other)).json() == INVALID_GRANT
    assert (await _refresh(token_api, login_client, caller)).status_code == 200
    assert (await _login(token_api, login_client, password)).json() == INVALID_GRANT
    await _logged_in(token_api, login_client, NEW_PASSWORD)
    redeemed = await operator.post("/password/redeem", json={"token": reset, "new_password": password})
    assert redeemed.json()["code"] == "invalid_action_token"
    ended = await session.get(UserSession, _sid(auth_settings, other), populate_existing=True)
    assert ended is not None and ended.revoked_reason == "password_change"
    events = await audit_events(account.id)
    assert (events["password.set"], events["session.revoked"]) == (1, 1)


async def test_a_wrong_current_password_counts_toward_the_login_lock_and_commits(
    token_api: AsyncClient,
    login_client,
    make_login_account,
    session: AsyncSession,
    password: str,
    auth_settings: AuthSettings,
    audit_events,
):
    account = await make_login_account()
    caller = await _logged_in(token_api, login_client, password)
    threshold = auth_settings.login_lockout_threshold

    refused = [await _change(token_api, caller, "not the password") for _ in range(threshold)]
    # Locked now: the right password is refused too, and neither counted nor checked.
    refused.append(await _change(token_api, caller, password))

    assert [(r.status_code, r.json()) for r in refused] == [(422, INVALID_CURRENT_PASSWORD)] * (threshold + 1)
    assert (await _login(token_api, login_client, password)).json() == INVALID_GRANT
    await session.refresh(account)
    assert account.failed_login_count == threshold
    assert account.locked_until is not None
    assert (await audit_events(account.id))["password.change_denied"] == threshold + 1


async def test_a_person_lists_exactly_the_live_sessions_of_their_own_account(
    token_api: AsyncClient,
    login_client,
    make_login_account,
    add_user_session,
    session: AsyncSession,
    password: str,
    auth_settings: AuthSettings,
):
    account = await make_login_account()
    other_person = await make_login_account("ben.schmidt@example.org")
    caller = await _logged_in(token_api, login_client, password)
    other = await _logged_in(token_api, login_client, password)
    revoked, expired = await add_user_session(account.id), await add_user_session(account.id)
    revoked.revoked_at = expired.expires_at = datetime.now(UTC)
    await add_user_session(other_person.id)
    await session.flush()

    response = await token_api.get("/me/sessions", headers=_bearer(caller))

    assert response.status_code == 200, response.text
    page = response.json()
    assert page["total"] == 2
    current = {UUID(item["id"]): item["current"] for item in page["items"]}
    assert current == {_sid(auth_settings, caller): True, _sid(auth_settings, other): False}
    assert {key for item in page["items"] for key in item} == {
        "id", "client_id", "client_name", "created_at", "last_used_at", "expires_at", "current",
    }  # fmt: skip


async def test_a_person_ends_their_own_session_but_never_another_persons(
    token_api: AsyncClient,
    login_client,
    make_login_account,
    add_user_session,
    session: AsyncSession,
    password: str,
    auth_settings: AuthSettings,
):
    await make_login_account()
    other_person = await make_login_account("ben.schmidt@example.org")
    caller = await _logged_in(token_api, login_client, password)
    other = await _logged_in(token_api, login_client, password)
    foreign = await add_user_session(other_person.id)

    async def end(session_id: UUID) -> httpx.Response:
        return await token_api.delete(f"/me/sessions/{session_id}", headers=_bearer(caller))

    refused = [await end(foreign.id), await end(uuid4())]
    ended = await end(_sid(auth_settings, other))
    again = await end(_sid(auth_settings, other))

    assert [(r.status_code, r.json()) for r in refused] == [(404, SESSION_NOT_FOUND)] * 2
    assert (ended.status_code, again.status_code) == (204, 404)
    assert (await _refresh(token_api, login_client, other)).json() == INVALID_GRANT
    assert (await _refresh(token_api, login_client, caller)).status_code == 200
    await session.refresh(foreign)
    assert foreign.revoked_at is None
