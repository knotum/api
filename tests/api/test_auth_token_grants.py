"""The token endpoint without a database: parsing the form, dispatching on the grant, and turning a denial into its
OAuth2 answer (AUTH-1, AUTH-5, AUTH-6, AUTH-18, AUTH-19, AUTH-24; user-authentication spec, P0-8; the Discord-user
grant: bot-decoupling spec, P0-7)."""

import inspect
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from app.api.v1.auth.token import (
    create_token,
    get_exchange_discord_user,
    get_issue_client_token,
    get_issue_user_token,
    get_refresh_user_token,
)
from app.api.v1.common import DBSession
from app.core.auth import CreatedAccessToken
from app.core.auth.dependencies import get_auth_settings
from app.core.auth.inputs import MAX_BIGINT
from app.core.db.dependencies import get_db_session
from app.core.logging import LogFormat, LoggingSettings, LogLevel, configure_logging
from app.main import app
from app.services.auth import InvalidClientCredentialsError, InvalidClientScopeError, IssuedUserToken, TokenDenial
from tests.api.stubbed_app import SETTINGS

DISCORD_USER_GRANT = "urn:knotum:params:oauth:grant-type:discord-user"
SNOWFLAKE = 123456789012345678
"""A Discord user ID above 2**53: a float or a JavaScript number would round it."""
CLIENT_CREDENTIALS = {"grant_type": "client_credentials", "scope": "auth:clients:manage"}


class _Fakes:
    """The token endpoint with its database, settings and all four grant seams faked: each seam records its keyword
    arguments and answers ``result`` - or raises it."""

    def __init__(self, result: object) -> None:
        self.result = result
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def _fake(self, name: str):
        async def fake(session, settings, **kwargs):
            self.calls.append((name, kwargs))
            if isinstance(self.result, Exception):
                raise self.result
            return self.result

        return fake

    def __enter__(self) -> _Fakes:
        app.dependency_overrides[get_db_session] = lambda: "session"
        app.dependency_overrides[get_auth_settings] = lambda: SETTINGS
        app.dependency_overrides[get_issue_client_token] = lambda: self._fake("client_credentials")
        app.dependency_overrides[get_issue_user_token] = lambda: self._fake("password")
        app.dependency_overrides[get_refresh_user_token] = lambda: self._fake("refresh_token")
        app.dependency_overrides[get_exchange_discord_user] = lambda: self._fake("discord_user")
        return self

    def __exit__(self, *_exc: object) -> None:
        app.dependency_overrides.clear()


async def _post(data: dict[str, str], **kwargs: Any) -> httpx.Response:
    """Every answer of the endpoint - token, denial or refused form - forbids caching (AUTH-24; RFC 6749, 5.1)."""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        response = await client.post("/api/v1/auth/token", data=data, **kwargs)
    assert (response.headers["cache-control"], response.headers["pragma"]) == ("no-store", "no-cache")
    return response


def _token(*, scope: str) -> CreatedAccessToken:
    return CreatedAccessToken(
        access_token="encoded-token",
        token_type="bearer",
        expires_at=datetime.now(UTC) + timedelta(minutes=15),
        expires_in=900,
        scope=scope,
    )


ISSUED = IssuedUserToken(
    token=_token(scope="account:self crm:read:own"), refresh_token="sf_rt_refresh", refresh_expires_in=2592000
)
EXCHANGED = _token(scope="crm:read:own")


def _exchange_form(discord_user_id: str | None = str(SNOWFLAKE), **fields: str) -> dict[str, str]:
    """The form of the Discord-user grant; ``discord_user_id=None`` leaves the field out."""
    form = {"grant_type": DISCORD_USER_GRANT, **fields}
    return form if discord_user_id is None else form | {"discord_user_id": discord_user_id}


@pytest.fixture
def restore_logging():
    """Put the logging configuration back, so the turned-up level ends with the test."""
    yield
    configure_logging(LoggingSettings())


async def test_the_client_credentials_grant_calls_its_seam_and_answers_the_clients_token():
    with _Fakes(_token(scope="auth:clients:manage")) as fakes:
        response = await _post({**CLIENT_CREDENTIALS, "client_id": "integration", "client_secret": "secret"})

    assert response.status_code == 200
    assert response.json() == {
        "access_token": "encoded-token",
        "token_type": "bearer",
        "expires_in": 900,
        "scope": "auth:clients:manage",
    }
    assert fakes.calls == [
        (
            "client_credentials",
            {"client_id": "integration", "client_secret": "secret", "requested_scopes": "auth:clients:manage"},
        )
    ]


async def test_the_client_authenticates_with_http_basic_too():
    with _Fakes(_token(scope="auth:clients:manage")) as fakes:
        response = await _post(CLIENT_CREDENTIALS, auth=("integration", "secret"))

    assert response.status_code == 200
    assert [(kwargs["client_id"], kwargs["client_secret"]) for _, kwargs in fakes.calls] == [("integration", "secret")]


async def test_an_unsupported_grant_type_is_refused_before_any_seam():
    with _Fakes(AssertionError("no seam is called")) as fakes:
        response = await _post({"grant_type": "authorization_code"}, auth=("integration", "secret"))

    assert response.status_code == 400
    assert response.json() == {"detail": "Unsupported grant_type", "code": "unsupported_grant_type"}
    assert fakes.calls == []


@pytest.mark.parametrize(
    ("denial", "status", "body", "challenge"),
    [
        (
            InvalidClientCredentialsError("invalid"),
            401,
            {"detail": "Invalid client credentials", "code": "invalid_client"},
            "Bearer",
        ),
        (
            InvalidClientScopeError("invalid scope"),
            400,
            {"detail": "Invalid requested scope", "code": "invalid_scope"},
            None,
        ),
    ],
)
async def test_a_client_credentials_denial_is_answered_with_its_oauth2_error(
    denial: Exception, status: int, body: dict[str, str], challenge: str | None
):
    with _Fakes(denial):
        response = await _post(CLIENT_CREDENTIALS, auth=("integration", "wrong"))

    assert (response.status_code, response.json()) == (status, body)
    assert response.headers.get("www-authenticate") == challenge


async def test_the_password_grant_calls_its_seam_and_answers_with_the_refresh_token():
    with _Fakes(ISSUED) as fakes:
        response = await _post(
            {"grant_type": "password", "username": "anna@example.org", "password": "pw", "scope": "account:self"},
            auth=("portal", "secret"),
        )

    assert response.status_code == 200
    assert response.json() == {
        "access_token": "encoded-token",
        "token_type": "bearer",
        "expires_in": 900,
        "scope": "account:self crm:read:own",
        "refresh_token": "sf_rt_refresh",
        "refresh_expires_in": 2592000,
    }
    assert fakes.calls == [
        (
            "password",
            {
                "client_id": "portal",
                "client_secret": "secret",
                "username": "anna@example.org",
                "password": "pw",
                "requested_scopes": "account:self",
            },
        )
    ]


async def test_the_refresh_token_grant_calls_its_seam():
    with _Fakes(ISSUED) as fakes:
        response = await _post({
            "grant_type": "refresh_token",
            "refresh_token": "sf_rt_old",
            "client_id": "portal",
            "client_secret": "s",
        })

    assert response.status_code == 200
    assert fakes.calls == [
        (
            "refresh_token",
            {"client_id": "portal", "client_secret": "s", "refresh_token": "sf_rt_old", "requested_scopes": None},
        )
    ]


@pytest.mark.parametrize(
    ("denial", "status", "body"),
    [
        (TokenDenial.INVALID_CLIENT, 401, {"detail": "Invalid client credentials", "code": "invalid_client"}),
        (
            TokenDenial.UNAUTHORIZED_CLIENT,
            400,
            {"detail": "Client may not use this grant", "code": "unauthorized_client"},
        ),
        (TokenDenial.INVALID_GRANT, 400, {"detail": "Invalid credentials or refresh token", "code": "invalid_grant"}),
        (TokenDenial.INVALID_SCOPE, 400, {"detail": "Invalid requested scope", "code": "invalid_scope"}),
    ],
)
@pytest.mark.parametrize(
    "form",
    [
        {"grant_type": "password", "username": "anna@example.org", "password": "pw"},
        {"grant_type": "refresh_token", "refresh_token": "sf_rt_old"},
        {"grant_type": DISCORD_USER_GRANT, "discord_user_id": str(SNOWFLAKE)},
    ],
)
async def test_every_denial_is_answered_with_its_oauth2_error(
    denial: TokenDenial, status: int, body: dict[str, str], form: dict[str, str]
):
    with _Fakes(denial):
        response = await _post(form, auth=("portal", "secret"))

    assert (response.status_code, response.json()) == (status, body)


@pytest.mark.parametrize(
    ("form", "denial", "status"),
    [
        (CLIENT_CREDENTIALS, InvalidClientCredentialsError("invalid"), 401),
        (CLIENT_CREDENTIALS, InvalidClientScopeError("invalid scope"), 400),
        ({"grant_type": "password", "username": "a@example.org", "password": "pw"}, TokenDenial.INVALID_GRANT, 400),
    ],
    ids=["invalid-client", "invalid-scope", "invalid-grant"],
)
async def test_a_denial_commits_the_session_so_the_audit_entry_it_wrote_survives(
    form: dict[str, str], denial: object, status: int
):
    """The services write the denial's audit entry - and a person's failed-login counter - before they deny; the
    endpoint returns the error, since an exception reaching the session dependency would roll it back."""
    outcome: list[str] = []

    async def tracked_session():
        try:
            yield "session"
        except BaseException:
            outcome.append("rolled back")
            raise
        outcome.append("committed")

    with _Fakes(denial):
        app.dependency_overrides[get_db_session] = tracked_session
        response = await _post(form, auth=("portal", "secret"))

    assert response.status_code == status
    assert outcome == ["committed"]


@pytest.mark.parametrize(
    ("form", "basic_auth"),
    [
        ({"grant_type": "client_credentials"}, None),
        ({"grant_type": "password", "password": "pw"}, ("portal", "secret")),
        ({"grant_type": "password", "username": "anna@example.org"}, ("portal", "secret")),
        ({"grant_type": "password", "username": "", "password": "pw"}, ("portal", "secret")),
        ({"grant_type": "refresh_token"}, ("portal", "secret")),
        ({"grant_type": "refresh_token", "refresh_token": ""}, ("portal", "secret")),
    ],
)
async def test_a_parameter_the_grant_needs_and_lacks_is_invalid_request(
    form: dict[str, str], basic_auth: tuple[str, str] | None
):
    with _Fakes(AssertionError("no seam is called")) as fakes:
        response = await _post(form, auth=basic_auth)

    assert response.status_code == 422
    assert response.json() == {"detail": "A required parameter is missing", "code": "invalid_request"}
    assert fakes.calls == []


@pytest.mark.parametrize(
    ("username", "password", "accepted"),
    [
        ("a" * 242 + "@example.org", "p" * 128, True),
        ("a" * 243 + "@example.org", "pw", False),
        ("anna@example.org", "p" * 129, False),
    ],
)
async def test_an_over_long_username_or_password_is_invalid_request_before_any_look_up(
    username: str, password: str, accepted: bool
):
    with _Fakes(ISSUED) as fakes:
        response = await _post(
            {"grant_type": "password", "username": username, "password": password}, auth=("portal", "secret")
        )

    assert (response.status_code == 200) is accepted
    assert len(fakes.calls) == int(accepted)
    if not accepted:
        assert response.json() == {"detail": "A required parameter is missing", "code": "invalid_request"}


async def test_the_discord_user_grant_calls_its_seam_and_answers_without_a_refresh_token():
    with _Fakes(EXCHANGED) as fakes:
        response = await _post(_exchange_form(scope="crm:read:own"), auth=("bot", "secret"))

    assert response.status_code == 200
    assert response.json() == {
        "access_token": "encoded-token",
        "token_type": "bearer",
        "expires_in": 900,
        "scope": "crm:read:own",
    }
    assert fakes.calls == [
        (
            "discord_user",
            {
                "client_id": "bot",
                "client_secret": "secret",
                "discord_user_id": SNOWFLAKE,
                "requested_scopes": "crm:read:own",
            },
        )
    ]


@pytest.mark.parametrize("discord_user_id", ["0", str(MAX_BIGINT)])
async def test_the_smallest_and_the_largest_discord_user_id_reach_the_seam_as_ints(discord_user_id: str):
    with _Fakes(EXCHANGED) as fakes:
        response = await _post(_exchange_form(discord_user_id), auth=("bot", "secret"))

    assert response.status_code == 200
    assert [kwargs["discord_user_id"] for _, kwargs in fakes.calls] == [int(discord_user_id)]


@pytest.mark.parametrize(
    "discord_user_id",
    # The type's own refusals are `test_discord_user_id.py`'s; here the form's wiring: missing, and one malformed.
    [None, "1e3"],
)
async def test_a_missing_or_malformed_discord_user_id_is_invalid_request_before_any_look_up(
    discord_user_id: str | None,
):
    with _Fakes(AssertionError("no seam is called")) as fakes:
        response = await _post(_exchange_form(discord_user_id), auth=("bot", "secret"))

    assert response.status_code == 422
    assert response.json() == {"detail": "A required parameter is missing", "code": "invalid_request"}
    assert fakes.calls == []


async def test_the_request_log_names_no_discord_user_id(restore_logging, capsys):
    """Discord user IDs appear in audit rows only, never in the request log (bot-decoupling spec, "Security rules")."""
    configure_logging(LoggingSettings(level=LogLevel.DEBUG, format=LogFormat.JSON))
    capsys.readouterr()

    with _Fakes(TokenDenial.INVALID_GRANT):
        denied = await _post(_exchange_form(), auth=("bot", "secret"))
        malformed = await _post(_exchange_form(f"{SNOWFLAKE}x"), auth=("bot", "secret"))

    output = capsys.readouterr().out
    assert (denied.status_code, malformed.status_code) == (400, 422)
    assert output.count("http_request_") >= 2, "the requests were logged"
    assert str(SNOWFLAKE) not in output


def test_create_token_shares_the_function_scoped_request_session():
    """``DBSession`` commits before the response is sent: a denial's audit entry is durable once it is answered."""
    assert inspect.signature(create_token).parameters["session"].annotation == DBSession
