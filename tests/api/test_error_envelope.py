"""Every non-2xx response of the real app carries the error envelope (API-1, API-2, API-6; ADR 0006); a 500 of a route
that returns a secret forbids caching too (AUTH-24)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from uuid import uuid4

import pytest

from app.api.v1.common import ErrorResponse
from app.core.auth import Scope
from app.core.db.dependencies import get_db_session
from app.core.db.models import Subject
from app.core.errors import NotFoundError
from app.main import app
from app.services.auth import action_tokens as action_tokens_service
from app.services.auth import users as users_service
from tests.api.stubbed_app import application_headers, stubbed_client

USERS = "/api/v1/auth/users"


class ProbeNotFoundError(NotFoundError):
    message = "Probe not found"


@dataclass(frozen=True)
class Case:
    path: str
    status: int
    code: str
    scopes: tuple[Scope, ...] | None = None
    params: dict[str, str] = field(default_factory=dict)
    raises: Exception | None = None


CASES = {
    "mapped_domain_error": Case(
        path=f"{USERS}/{uuid4()}",
        status=404,
        code="probe_not_found",
        scopes=(Scope.AUTH_USERS_MANAGE,),
        raises=ProbeNotFoundError("probe 7f3a is gone"),
    ),
    "unknown_route": Case(path="/api/v1/nope", status=404, code="not_found"),
    "missing_token": Case(path=USERS, status=401, code="unauthorized"),
    "missing_scope": Case(path=USERS, status=403, code="forbidden", scopes=(Scope.AUTH_CLIENTS_MANAGE,)),
    "malformed_path_parameter": Case(
        path=f"{USERS}/not-a-uuid",
        status=422,
        code="validation_error",
        scopes=(Scope.AUTH_USERS_MANAGE,),
    ),
    "malformed_query_parameter": Case(
        path=USERS,
        status=422,
        code="validation_error",
        scopes=(Scope.AUTH_USERS_MANAGE,),
        params={"limit": "0"},
    ),
}


@pytest.mark.parametrize("case", CASES.values(), ids=CASES.keys())
async def test_error_body_is_the_envelope(case: Case, monkeypatch):
    if case.raises is not None:
        monkeypatch.setattr(users_service, "load_user_account", _raises(case.raises))

    async with stubbed_client() as client:
        response = await client.get(case.path, params=case.params, headers=_headers(case.scopes))

    assert response.status_code == case.status
    envelope = ErrorResponse.model_validate(response.json())
    assert envelope.code == case.code
    assert envelope.detail
    assert "7f3a" not in response.text
    if case.code == "validation_error":
        assert envelope.errors
    else:
        assert "errors" not in response.json()


@pytest.mark.parametrize(
    ("method", "path", "service", "no_store"),
    [
        ("GET", f"{USERS}/{uuid4()}", (users_service, "load_user_account"), False),
        # Built outside every middleware: the handler adds the no-store headers itself (AUTH-24).
        ("POST", f"{USERS}/{uuid4()}/invitation", (action_tokens_service, "issue_action_token"), True),
    ],
    ids=["any_route", "a_route_that_returns_a_secret"],
)
async def test_unexpected_exception_is_a_500_envelope_without_internals(
    method: str, path: str, service: tuple[object, str], no_store: bool, monkeypatch
):
    monkeypatch.setattr(*service, _raises(RuntimeError("connection string leaked: 7f3a")))

    async with stubbed_client(raise_app_exceptions=False) as client:
        response = await client.request(method, path, headers=_headers((Scope.AUTH_USERS_MANAGE,)))

    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error", "code": "internal_error"}
    assert response.headers["x-request-id"]
    assert (response.headers.get("cache-control"), response.headers.get("pragma")) == (
        ("no-store", "no-cache") if no_store else (None, None)
    )


async def test_a_failing_commit_behind_a_write_is_the_500_envelope_not_a_2xx(monkeypatch):
    """Decision N of the CRM API spec: with ``scope="function"`` the session ends before the response is sent."""

    async def create_subject(session, *, title):
        return Subject(id=1, title=title)

    async def failing_session() -> AsyncIterator[object]:
        yield object()
        raise RuntimeError("commit failed: connection 7f3a is gone")

    monkeypatch.setattr("app.services.crm.subjects.create_subject", create_subject)

    async with stubbed_client(raise_app_exceptions=False) as client:
        app.dependency_overrides[get_db_session] = failing_session
        response = await client.post(
            "/api/v1/crm/subjects", json={"title": "Mathematics"}, headers=application_headers(Scope.CRM_WRITE)
        )

    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error", "code": "internal_error"}


@pytest.mark.parametrize("failure", ["missing_token", "invalid_token", "missing_scope"])
async def test_documented_auth_error_examples_are_the_bodies_the_api_returns(failure: str):
    headers = {
        "missing_token": {},
        "invalid_token": {"Authorization": "Bearer not-a-token"},
        "missing_scope": _headers((Scope.AUTH_CLIENTS_MANAGE,)),
    }[failure]

    async with stubbed_client() as client:
        response = await client.get(USERS, headers=headers)

    assert response.json() == _documented_auth_example(USERS, failure)


def _documented_auth_example(path: str, failure: str) -> dict[str, str]:
    responses = app.openapi()["paths"][path]["get"]["responses"]
    if failure == "missing_scope":
        return responses["403"]["content"]["application/json"]["examples"]["forbidden"]["value"]

    return responses["401"]["content"]["application/json"]["examples"][failure]["value"]


def _raises(error: Exception):
    async def _inner(*args, **kwargs):
        raise error

    return _inner


def _headers(scopes: tuple[Scope, ...] | None) -> dict[str, str]:
    # An operator tool, not knotum Bot: the bot's client never holds `auth:*` (bot-decoupling, "Security rules").
    return {} if scopes is None else application_headers(*scopes)
