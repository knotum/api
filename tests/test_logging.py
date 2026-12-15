import json
import logging
from typing import Annotated, Any
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI, Response
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from app.api.v1.common import register_exception_handlers
from app.core.auth import (
    AuthSettings,
    PasswordLogin,
    Principal,
    UserPrincipal,
    create_access_token,
    create_application_access_token,
    require_scopes,
)
from app.core.auth.dependencies import get_auth_settings
from app.core.logging import LogFormat, LoggingSettings, LogLevel, configure_logging, register_request_logging
from app.core.logging.middleware import _logged_path
from app.main import app as real_app

ManageUsersPrincipal = Annotated[Principal, require_scopes("auth:users:manage")]
AccountSelfPrincipal = Annotated[Principal, require_scopes("account:self")]


async def test_request_logging_logs_not_found_with_request_id(capsys):
    configure_logging(LoggingSettings(level=LogLevel.WARNING, format=LogFormat.JSON))
    app = FastAPI()
    register_request_logging(app)
    capsys.readouterr()

    response = await _request(app, "GET", "/missing")

    output = capsys.readouterr().out
    event = json.loads(output)

    assert response.status_code == 404
    assert response.headers["x-request-id"] == event["request_id"]
    assert event["event"] == "http_request_not_found"
    assert event["level"] == "warning"
    assert event["method"] == "GET"
    assert event["path"] == "/missing"
    assert event["status_code"] == 404


async def test_request_logging_includes_auth_context_for_missing_scopes(capsys):
    configure_logging(LoggingSettings(level=LogLevel.WARNING, format=LogFormat.JSON))
    app = FastAPI()
    app.dependency_overrides[get_auth_settings] = _settings
    register_request_logging(app)

    @app.post("/write")
    async def write(principal: ManageUsersPrincipal):
        return {"client_id": principal.client_id}

    token = create_application_access_token(
        _settings(),
        principal_id=uuid4(),
        client_id="integration",
        scopes=["auth:clients:manage"],
    )
    capsys.readouterr()

    response = await _request(app, "POST", "/write", headers={"Authorization": f"Bearer {token.access_token}"})

    output = capsys.readouterr().out
    event = json.loads(output)

    assert response.status_code == 403
    assert event["event"] == "http_request_forbidden"
    assert event["auth_reason"] == "missing_scopes"
    assert event["client_id"] == "integration"
    assert event["required_scopes"] == ["auth:users:manage"]
    assert event["missing_scopes"] == ["auth:users:manage"]


async def test_request_logging_identifies_the_person_behind_a_request(capsys):
    """A person's token says who called - their account and party - on a granted and a forbidden request
    alike, but never the session."""
    configure_logging(LoggingSettings(level=LogLevel.INFO, format=LogFormat.JSON))
    app = FastAPI()
    app.dependency_overrides[get_auth_settings] = _settings
    register_request_logging(app)

    @app.get("/account")
    async def account(principal: AccountSelfPrincipal):
        return {"client_id": principal.client_id}

    @app.post("/write")
    async def write(principal: ManageUsersPrincipal):
        return {"client_id": principal.client_id}

    user_id, party_id, session_id = uuid4(), uuid4(), uuid4()
    person = UserPrincipal(
        principal_id=user_id,
        client_id="portal",
        scopes=frozenset({"account:self"}),
        party_id=party_id,
        roles=frozenset(),
        login=PasswordLogin(session_id=session_id),
    )
    headers = {"Authorization": f"Bearer {create_access_token(_settings(), person).access_token}"}
    capsys.readouterr()

    granted = await _request(app, "GET", "/account", headers=headers)
    forbidden = await _request(app, "POST", "/write", headers=headers)

    events = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    requests = [event for event in events if event["event"].startswith("http_request_")]
    assert (granted.status_code, forbidden.status_code) == (200, 403)
    assert [event["event"] for event in requests] == ["http_request_completed", "http_request_forbidden"]
    for event in requests:
        assert event["principal_type"] == "user"
        assert event["user_id"] == str(user_id)
        assert event["party_id"] == str(party_id)
        assert str(session_id) not in json.dumps(event)


@pytest.mark.parametrize(
    ("path", "status", "logged"),
    [
        ("/api/v1/auth/discord-links/123456789012345678", 401, "/api/v1/auth/discord-links/{discord_user_id}"),
        ("/api/v1/auth/discord-links/123456789012345678/x", 404, "/api/v1/auth/discord-links/{discord_user_id}/x"),
    ],
    ids=["matched-route", "unmatched-path"],
)
async def test_request_logging_redacts_a_discord_user_id_from_the_path(capsys, path: str, status: int, logged: str):
    """A Discord user ID is identity data: it appears in audit rows only, never in the request log
    (bot-decoupling spec, "Security rules") - also on a path no route matches."""
    configure_logging(LoggingSettings(level=LogLevel.WARNING, format=LogFormat.JSON))
    capsys.readouterr()

    response = await _request(real_app, "GET", path)

    output = capsys.readouterr().out
    event = json.loads(output)

    assert response.status_code == status
    assert event["path"] == logged
    assert "123456789012345678" not in json.dumps(event)


async def test_request_logging_redacts_a_discord_user_id_behind_a_trailing_slash_redirect(capsys):
    """`redirect_slashes` matches against a copy of the scope, so routing never populates `path_params` for the
    redirect response - the redaction must not depend on routing state to still catch the snowflake here."""
    configure_logging(LoggingSettings(level=LogLevel.INFO, format=LogFormat.JSON))
    capsys.readouterr()

    response = await _request(real_app, "GET", "/api/v1/auth/discord-links/123456789012345678/")

    events = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    requests = [event for event in events if event["event"].startswith("http_request_")]

    assert response.status_code == 307
    assert len(requests) == 1
    assert "123456789012345678" not in json.dumps(requests[0])


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/discord-links", "/discord-links"),
        ("/discord-links/", "/discord-links/"),
        ("/discord-links/123456789012345678", "/discord-links/{discord_user_id}"),
        ("/discord-links/123456789012345678/", "/discord-links/{discord_user_id}/"),
        ("/discord-links/123456789012345678/x", "/discord-links/{discord_user_id}/x"),
        ("/discord-links//123456789012345678", "/discord-links//{discord_user_id}"),
        ("/discord-links///123456789012345678", "/discord-links///{discord_user_id}"),
        ("/api/v1/auth/discord-links/1", "/api/v1/auth/discord-links/{discord_user_id}"),
        ("/api/v1/auth/discord-links/redeem", "/api/v1/auth/discord-links/redeem"),
        ("/api/v1/auth/discord-links/-1", "/api/v1/auth/discord-links/{discord_user_id}"),
        ("/api/v1/auth/me", "/api/v1/auth/me"),
        ("/api/v1/billing/payment-requests/RE-1234", "/api/v1/billing/payment-requests/{invoice_number}"),
        ("/api/v1/billing/payment-requests/ABC", "/api/v1/billing/payment-requests/{invoice_number}"),
        ("/", "/"),
        ("", ""),
    ],
)
def test_logged_path_redacts_the_segment_after_a_redacted_key(path: str, expected: str):
    assert _logged_path(path) == expected


@pytest.mark.parametrize(
    ("path", "status", "event", "level"),
    [
        ("/health", 200, None, None),
        ("/health", 503, "http_probe_unhealthy", "warning"),
        ("/boom", 500, "http_request_failed", "error"),
    ],
    ids=["healthy-probe-is-silent", "unhealthy-probe-warns", "other-5xx-errors"],
)
async def test_a_probe_is_logged_only_when_unhealthy(capsys, path: str, status: int, event: str | None, level: str):
    configure_logging(LoggingSettings(level=LogLevel.WARNING, format=LogFormat.JSON))
    app = FastAPI()
    register_request_logging(app)

    @app.get(path)
    async def answer(response: Response):
        response.status_code = status
        return {}

    capsys.readouterr()

    response = await _request(app, "GET", path)

    output = capsys.readouterr().out
    assert response.status_code == status
    if event is None:
        assert output == ""
    else:
        logged = json.loads(output)
        assert (logged["event"], logged["level"], logged["status_code"]) == (event, level, status)


async def test_request_logging_keeps_the_traceback_when_the_500_envelope_handles_the_exception(capsys):
    configure_logging(LoggingSettings(level=LogLevel.WARNING, format=LogFormat.JSON))
    app = FastAPI()
    register_request_logging(app)
    register_exception_handlers(app)

    @app.get("/boom")
    async def boom():
        raise RuntimeError("kaputt")

    capsys.readouterr()

    response = await _request(app, "GET", "/boom", raise_app_exceptions=False)

    events = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    failed = [event for event in events if event["event"] == "http_request_failed"]

    assert response.json()["code"] == "internal_error"
    assert len(failed) == 1
    assert failed[0]["level"] == "error"
    assert failed[0]["status_code"] == 500
    assert "RuntimeError" in json.dumps(failed[0])
    assert "kaputt" in json.dumps(failed[0])


async def test_500_envelope_carries_the_request_id_of_the_logged_failure_or_the_one_the_client_sent(capsys):
    configure_logging(LoggingSettings(level=LogLevel.WARNING, format=LogFormat.JSON))
    app = _failing_app()
    capsys.readouterr()

    response = await _request(app, "GET", "/boom", raise_app_exceptions=False)
    sent = await _request(app, "GET", "/boom", raise_app_exceptions=False, headers={"x-request-id": "trace-me-42"})

    events = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    failed = next(event for event in events if event["event"] == "http_request_failed")
    assert response.status_code == 500
    assert response.headers["x-request-id"] == failed["request_id"]
    assert sent.headers["x-request-id"] == "trace-me-42"


async def _request(
    app: FastAPI, method: str, path: str, *, raise_app_exceptions: bool = True, **kwargs: Any
) -> httpx.Response:
    transport = ASGITransport(app=app, raise_app_exceptions=raise_app_exceptions)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        return await client.request(method, path, **kwargs)


def _failing_app() -> FastAPI:
    app = FastAPI()
    register_request_logging(app)
    register_exception_handlers(app)

    @app.get("/boom")
    async def boom():
        raise RuntimeError("kaputt")

    return app


def test_configure_logging_disables_uvicorn_access_log():
    """uvicorn's access log prints the raw path, Discord user ids included (DP-5): nothing else shows it on."""
    configure_logging(LoggingSettings(level=LogLevel.INFO, format=LogFormat.JSON))

    assert logging.getLogger("uvicorn").level == logging.NOTSET
    assert logging.getLogger("uvicorn.error").level == logging.NOTSET
    assert logging.getLogger("uvicorn.access").disabled is True


def _settings() -> AuthSettings:
    return AuthSettings(secret_key=SecretStr("test-signing-secret-with-at-least-32-bytes"))
