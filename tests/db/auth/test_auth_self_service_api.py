"""A person's own account under `/me`: the password change and their sessions, run through the real app against
the test database (user-authentication spec, P1-2; AUTH-24)."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import AuthSettings, UserPrincipal, validate_access_token
from app.core.db.models import UserActionTokenPurpose, UserSession
from app.services.auth.action_tokens import issue_action_token
from app.services.auth.audit import AuditEventType, Operator
from tests.db.auth.logins import LoginClientCredentials

pytestmark = pytest.mark.db

EMAIL = "anna.schmidt@example.org"
NEW_PASSWORD = "another horse battery staple"
INVALID_GRANT = {"detail": "Invalid credentials or refresh token", "code": "invalid_grant"}
INVALID_CURRENT_PASSWORD = {"detail": "Invalid current password", "code": "invalid_current_password"}
SESSION_NOT_FOUND = {"detail": "Session not found", "code": "user_session_not_found"}


class Login:
    """One password login through the real token endpoint: its access token's header, refresh token and session."""

    def __init__(self, body: dict, settings: AuthSettings) -> None:
        principal = validate_access_token(body["access_token"], settings)
        assert isinstance(principal, UserPrincipal) and principal.session_id is not None
        self.headers = {"Authorization": f"Bearer {body['access_token']}"}
        self.refresh_token: str = body["refresh_token"]
        self.session_id: UUID = principal.session_id


async def _token(token_api: AsyncClient, client: LoginClientCredentials, **form: str) -> httpx.Response:
    return await token_api.post("/token", auth=client.basic, data=form)


async def _login(
    token_api: AsyncClient, client: LoginClientCredentials, password: str, settings: AuthSettings, email: str = EMAIL
) -> Login:
    response = await _token(token_api, client, grant_type="password", username=email, password=password)
    assert response.status_code == 200, response.text
    return Login(response.json(), settings)


async def _refresh(token_api: AsyncClient, client: LoginClientCredentials, login: Login) -> httpx.Response:
    return await _token(token_api, client, grant_type="refresh_token", refresh_token=login.refresh_token)


async def test_a_password_change_ends_every_other_session_and_open_reset_but_keeps_the_callers(
    token_api,
    login_client,
    make_login_account,
    session: AsyncSession,
    password,
    auth_settings,
    audit_events,
    live_tokens,
):
    account = await make_login_account()
    caller = await _login(token_api, login_client, password, auth_settings)
    other = await _login(token_api, login_client, password, auth_settings)
    await issue_action_token(
        session, auth_settings, user_id=account.id, purpose=UserActionTokenPurpose.PASSWORD_RESET, actor=Operator.CLI
    )

    changed = await token_api.post(
        "/me/password", json={"current_password": password, "new_password": NEW_PASSWORD}, headers=caller.headers
    )

    assert changed.status_code == 204, changed.text
    assert (await _refresh(token_api, login_client, caller)).status_code == 200
    refused = await _refresh(token_api, login_client, other)
    assert (refused.status_code, refused.json()) == (400, INVALID_GRANT)
    ended = await session.get(UserSession, other.session_id, populate_existing=True)
    assert ended is not None and ended.revoked_reason == "password_change"
    assert await live_tokens(account.id) == []
    old = await _token(token_api, login_client, grant_type="password", username=EMAIL, password=password)
    assert old.status_code == 400
    assert (
        await _token(token_api, login_client, grant_type="password", username=EMAIL, password=NEW_PASSWORD)
    ).is_success
    assert (await audit_events(account.id))[AuditEventType.PASSWORD_SET] == 1


async def test_a_wrong_current_password_counts_toward_the_lockout_and_is_committed(
    token_api, login_client, make_login_account, session: AsyncSession, password, auth_settings, audit_events
):
    account = await make_login_account()
    caller = await _login(token_api, login_client, password, auth_settings)

    async def change(current: str, new: str = NEW_PASSWORD) -> httpx.Response:
        return await token_api.post(
            "/me/password", json={"current_password": current, "new_password": new}, headers=caller.headers
        )

    weak = await change("wrong password", new="short")
    wrong = [await change("wrong password") for _ in range(5)]
    while_locked = await change(password)

    assert (weak.status_code, weak.json()["code"]) == (422, "weak_password")
    assert {(r.status_code, r.json() == INVALID_CURRENT_PASSWORD) for r in [*wrong, while_locked]} == {(422, True)}
    # Each request ran in a SAVEPOINT that a raised error rolls back: the counter persisted because it was returned.
    await session.refresh(account)
    assert account.failed_login_count == 5
    assert account.locked_until is not None and account.locked_until > datetime.now(UTC)
    locked_login = await _token(token_api, login_client, grant_type="password", username=EMAIL, password=password)
    assert (locked_login.status_code, locked_login.json()) == (400, INVALID_GRANT)
    assert (await audit_events(account.id))[AuditEventType.PASSWORD_CHANGE_DENIED] == 6


async def test_a_person_sees_and_ends_only_their_own_live_sessions(
    token_api, login_client, make_login_account, session: AsyncSession, password, auth_settings
):
    await make_login_account()
    await make_login_account("ben.weber@example.org")
    first, current, ended = [await _login(token_api, login_client, password, auth_settings) for _ in range(3)]
    foreign = await _login(token_api, login_client, password, auth_settings, email="ben.weber@example.org")
    # One transaction gives every login the same `now()`: spread them out, so the order is the contract's.
    start = datetime(2026, 12, 1, tzinfo=UTC)
    for minutes, login in enumerate((first, current, ended)):
        user_session = await session.get(UserSession, login.session_id)
        assert user_session is not None
        user_session.created_at = start + timedelta(minutes=minutes)
    await session.flush()

    end = await token_api.delete(f"/me/sessions/{ended.session_id}", headers=current.headers)
    listed = await token_api.get("/me/sessions", headers=current.headers)
    refused = [
        await token_api.delete(f"/me/sessions/{session_id}", headers=current.headers)
        for session_id in (foreign.session_id, uuid4(), ended.session_id)
    ]

    assert end.status_code == 204
    assert (await _refresh(token_api, login_client, ended)).json() == INVALID_GRANT
    body = listed.json()
    assert [(item["id"], item["current"], item["client_id"]) for item in body["items"]] == [
        (str(current.session_id), True, login_client.client_id),
        (str(first.session_id), False, login_client.client_id),
    ]
    assert body["total"] == 2
    assert [r.status_code for r in refused] == [404] * 3
    assert [r.json() for r in refused] == [SESSION_NOT_FOUND] * 3
    assert (await _refresh(token_api, login_client, foreign)).status_code == 200
