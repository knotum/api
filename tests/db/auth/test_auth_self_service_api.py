"""A person's own password and sessions under `/me`, run through the real app against the test database
(user-authentication spec, P1-2; AUTH-24)."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import AuthSettings, PasswordLogin, UserPrincipal, validate_access_token
from app.core.auth.passwords import MAX_PASSWORD_LENGTH
from app.core.db.models import UserActionToken, UserActionTokenPurpose, UserSession
from app.services.auth import self_service
from app.services.auth.results import SelfServiceDenial
from tests.db.auth.logins import LoginClientCredentials, password_caller

pytestmark = pytest.mark.db

NEW_PASSWORD = "another horse battery staple"
INVALID_GRANT = {"detail": "Invalid credentials or refresh token", "code": "invalid_grant"}
INVALID_CURRENT_PASSWORD = {"detail": "The current password is wrong", "code": "invalid_current_password"}
UNAUTHORIZED = {"detail": "Invalid authentication credentials", "code": "unauthorized"}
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


def _answer(response: httpx.Response) -> tuple[int, Any]:
    """Status and body together, so that an unexpected `204` fails on the comparison, not on parsing."""
    return response.status_code, response.json() if response.content else None


def _bearer(login: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {login['access_token']}"}


def _sid(settings: AuthSettings, login: dict) -> UUID:
    principal = validate_access_token(login["access_token"], settings)
    assert isinstance(principal, UserPrincipal) and isinstance(principal.login, PasswordLogin)
    return principal.login.session_id


async def test_a_password_change_ends_every_other_session_and_open_password_tokens_but_keeps_the_callers(
    token_api: AsyncClient,
    operator: AsyncClient,
    login_client,
    make_login_account,
    session: AsyncSession,
    password: str,
    auth_settings: AuthSettings,
    audit_events,
    live_tokens,
):
    account = await make_login_account()
    caller = await _logged_in(token_api, login_client, password)
    other = await _logged_in(token_api, login_client, password)
    link_code = await operator.post(f"/users/{account.id}/discord-link-code")
    assert link_code.status_code == 201, link_code.text
    session.add(
        UserActionToken(
            user_account_id=account.id,
            purpose=UserActionTokenPurpose.INVITATION,
            token_hash="test-hash-invitation",
            expires_at=datetime.now(UTC) + timedelta(hours=1),
            issued_by="cli",
        )
    )
    reset = (await operator.post(f"/users/{account.id}/password-reset")).json()["token"]
    account.failed_login_count = 3
    await session.flush()

    changed = await _change(token_api, caller, password)

    assert changed.status_code == 204, changed.text
    assert (await _refresh(token_api, login_client, other)).json() == INVALID_GRANT
    assert (await _refresh(token_api, login_client, caller)).status_code == 200
    assert (await _login(token_api, login_client, password)).json() == INVALID_GRANT
    await _logged_in(token_api, login_client, NEW_PASSWORD)
    redeemed = await operator.post("/password/redeem", json={"token": reset, "new_password": password})
    assert _answer(redeemed) == (422, {"detail": "Invalid or expired token", "code": "invalid_action_token"})
    # The invitation is gone with the reset; a Discord link code sets no password and stays.
    assert [token.purpose for token in await live_tokens(account.id)] == [UserActionTokenPurpose.DISCORD_LINK]
    await session.refresh(account)
    assert account.failed_login_count == 0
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

    # Longer than any password can be: refused as a request, neither verified nor counted nor echoed.
    too_long = await _change(token_api, caller, "x" * (MAX_PASSWORD_LENGTH + 1))
    assert (too_long.status_code, too_long.json()["code"]) == (422, "validation_error")
    assert "x" * 20 not in too_long.text

    refused = [await _change(token_api, caller, "not the password") for _ in range(threshold)]
    # Locked now: the right password is refused too, and neither counted nor checked.
    refused.append(await _change(token_api, caller, password))

    assert [_answer(r) for r in refused] == [(422, INVALID_CURRENT_PASSWORD)] * (threshold + 1)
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

    assert [_answer(r) for r in refused] == [(404, SESSION_NOT_FOUND)] * 2
    assert (_answer(ended), _answer(again)) == ((204, None), (404, SESSION_NOT_FOUND))
    assert (await _refresh(token_api, login_client, other)).json() == INVALID_GRANT
    assert (await _refresh(token_api, login_client, caller)).status_code == 200
    await session.refresh(foreign)
    assert foreign.revoked_at is None
    # The caller may end the session it calls through, too: a logout of its own.
    assert _answer(await end(_sid(auth_settings, caller))) == (204, None)
    own = await session.get(UserSession, _sid(auth_settings, caller), populate_existing=True)
    assert own is not None and own.revoked_reason == "logout"


@pytest.mark.parametrize("ended", ["revoked", "expired"])
async def test_an_access_token_whose_session_has_ended_loses_the_self_service_at_once(
    ended: str,
    token_api: AsyncClient,
    login_client,
    make_login_account,
    session: AsyncSession,
    password: str,
    auth_settings: AuthSettings,
    audit_events,
    monkeypatch,
):
    account = await make_login_account()
    caller = await _logged_in(token_api, login_client, password)
    other = await _logged_in(token_api, login_client, password)
    own = await session.get_one(UserSession, _sid(auth_settings, caller))
    if ended == "revoked":
        own.revoked_at = datetime.now(UTC)
    else:
        own.expires_at = datetime.now(UTC)
    await session.flush()
    verified = []
    monkeypatch.setattr(self_service, "verify_secret_async", lambda *args: verified.append(args))

    answers = [
        await _change(token_api, caller, password),
        await _change(token_api, caller, "not the password"),
        await token_api.get("/me/sessions", headers=_bearer(caller)),
        await token_api.delete(f"/me/sessions/{_sid(auth_settings, other)}", headers=_bearer(caller)),
    ]

    assert [_answer(answer) for answer in answers] == [(401, UNAUTHORIZED)] * 4
    assert {answer.headers["www-authenticate"] for answer in answers} == {'Bearer scope="account:self"'}
    # Neither verified nor counted, and the live session it aimed at still refreshes.
    await session.refresh(account)
    assert (verified, account.failed_login_count) == ([], 0)
    assert "password.change_denied" not in await audit_events(account.id)
    assert (await _refresh(token_api, login_client, other)).status_code == 200


@pytest.mark.parametrize("locked", ["before the request", "while the password was verified"])
async def test_a_refused_change_costs_one_verification_and_never_hashes_the_new_password(
    locked: str,
    make_login_account,
    add_user_session,
    session: AsyncSession,
    password: str,
    auth_settings: AuthSettings,
    monkeypatch,
):
    """Right or wrong, a refused change takes the same time - else concurrent attempts past the lock would tell the
    right password by an extra Argon2. A login locked beforehand is not even verified against the real hash."""
    account = await make_login_account()
    lock = datetime.now(UTC) + timedelta(minutes=1)
    verified, hashed = [], []
    verify, hash_, lock_account = (
        self_service.verify_secret_async,
        self_service.hash_secret_async,
        self_service.lock_user_account,
    )

    async def counting_verify(*args: Any) -> bool:
        verified.append(args)
        return await verify(*args)

    async def counting_hash(*args: Any) -> str:
        hashed.append(args)
        return await hash_(*args)

    async def locked_meanwhile(*args: Any, **kwargs: Any) -> Any:
        locked_account = await lock_account(*args, **kwargs)
        locked_account.locked_until = lock
        return locked_account

    monkeypatch.setattr(self_service, "verify_secret_async", counting_verify)
    monkeypatch.setattr(self_service, "hash_secret_async", counting_hash)
    if locked == "before the request":
        account.locked_until = lock
        await session.flush()
    else:
        monkeypatch.setattr(self_service, "lock_user_account", locked_meanwhile)
    caller = password_caller(account.id, account.party_id, (await add_user_session(account.id)).id)

    denial = await self_service.change_password(
        session, auth_settings, caller=caller, current_password=password, new_password=NEW_PASSWORD
    )

    assert denial is SelfServiceDenial.INVALID_CURRENT_PASSWORD
    assert (len(verified), len(hashed)) == ((0, 0) if locked == "before the request" else (1, 0))
