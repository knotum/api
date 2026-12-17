"""The client routes over their service seams: the grant mode (ADR 0008) in the grant body, in the revoke path and
per list in the answer, the window of the list (AUTH-6, AUTH-7, API-4), and a new secret no cache keeps (AUTH-24)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest

from app.api.v1.auth.schemas import ApplicationClientResponse
from app.core.auth import Scope
from app.core.db.models import (
    ApplicationClient,
    ApplicationClientScopeGrant,
    ApplicationClientSecret,
    ApplicationClientStatus,
    GrantMode,
)
from app.services.auth.results import CreatedClientSecret
from tests.api.stubbed_app import application_headers, stubbed_client

CLIENTS = "/api/v1/auth/clients"
MANAGE = application_headers(Scope.AUTH_CLIENTS_MANAGE, client_id="admin")
_NOW = datetime(2026, 1, 1, tzinfo=UTC)


async def test_the_list_hands_its_window_to_the_service_and_echoes_it(monkeypatch):
    captured: dict[str, object] = {}

    async def fake_list(session, **kwargs):
        captured.update(kwargs)
        return [_client_model()], 7

    monkeypatch.setattr("app.api.v1.auth.clients.list_application_clients", fake_list)

    async with stubbed_client() as client:
        response = await client.get(CLIENTS, params={"limit": 1, "offset": 3}, headers=MANAGE)

    assert response.status_code == 200
    body = response.json()
    assert (body["total"], body["limit"], body["offset"]) == (7, 1, 3)
    assert [item["client_id"] for item in body["items"]] == ["portal"]
    assert captured == {"limit": 1, "offset": 3}


async def test_the_grant_hands_the_mode_to_the_service(monkeypatch):
    captured: dict[str, Any] = {}

    async def fake_grant(session, **kwargs):
        captured.update(kwargs)
        return _client_model(("crm:read", GrantMode.DELEGATED))

    monkeypatch.setattr("app.api.v1.auth.clients.grant_application_client_scopes", fake_grant)

    async with stubbed_client() as client:
        response = await client.post(
            f"{CLIENTS}/portal/scopes", json={"scopes": ["crm:read"], "mode": "delegated"}, headers=MANAGE
        )

    assert response.status_code == 200
    assert captured == {"client_id": "portal", "scopes": ["crm:read"], "mode": GrantMode.DELEGATED}
    assert (response.json()["application_scopes"], response.json()["delegated_scopes"]) == ([], ["crm:read"])


async def test_the_revoke_hands_the_mode_of_its_path_to_the_service(monkeypatch):
    captured: dict[str, Any] = {}

    async def fake_revoke(session, **kwargs):
        captured.update(kwargs)

    monkeypatch.setattr("app.api.v1.auth.clients.revoke_application_client_scope", fake_revoke)

    async with stubbed_client() as client:
        response = await client.delete(f"{CLIENTS}/portal/scopes/delegated/crm:read", headers=MANAGE)

    assert response.status_code == 204
    assert captured == {"client_id": "portal", "scope_key": "crm:read", "mode": GrantMode.DELEGATED}


async def test_a_new_client_secret_is_answered_in_plain_text_that_no_cache_may_keep(monkeypatch):
    secret = ApplicationClientSecret(id=uuid4(), label="primary", created_at=_NOW)

    async def fake_create(session, **kwargs):
        return CreatedClientSecret(plaintext="sf_cs_the-new-secret", secret=secret)

    monkeypatch.setattr("app.api.v1.auth.clients.create_application_client_secret", fake_create)

    async with stubbed_client() as client:
        response = await client.post(f"{CLIENTS}/portal/secrets", json={"label": "primary"}, headers=MANAGE)

    assert (response.status_code, response.json()["client_secret"]) == (201, "sf_cs_the-new-secret")
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize(
    ("method", "path", "body", "loc"),
    [
        ("POST", f"{CLIENTS}/portal/scopes", {"scopes": ["crm:read"]}, ["body", "mode"]),
        ("POST", f"{CLIENTS}/portal/scopes", {"scopes": ["crm:read"], "mode": "both"}, ["body", "mode"]),
        ("DELETE", f"{CLIENTS}/portal/scopes/both/crm:read", None, ["path", "mode"]),
    ],
    ids=["grant-without-mode", "grant-in-an-unknown-mode", "revoke-in-an-unknown-mode"],
)
async def test_a_grant_or_revoke_names_one_of_the_two_modes(
    method: str, path: str, body: dict[str, Any] | None, loc: list[str]
):
    """No default mode: a grant that leaves the mode out must not land in either one (ADR 0008)."""
    async with stubbed_client() as client:
        response = await client.request(method, path, json=body, headers=MANAGE)

    assert response.status_code == 422
    assert [error["loc"] for error in response.json()["errors"]] == [loc]


def test_the_client_lists_its_grants_per_mode_each_sorted():
    client = _client_model(
        ("crm:write", GrantMode.APPLICATION),
        ("crm:read", GrantMode.DELEGATED),
        ("auth:users:login", GrantMode.APPLICATION),
        ("crm:write", GrantMode.DELEGATED),
        ("account:self", GrantMode.DELEGATED),
    )

    response = ApplicationClientResponse.from_model(client)

    assert response.application_scopes == ["auth:users:login", "crm:write"]
    assert response.delegated_scopes == ["account:self", "crm:read", "crm:write"]


def _client_model(*grants: tuple[str, GrantMode]) -> ApplicationClient:
    return ApplicationClient(
        id=uuid4(),
        client_id="portal",
        name="Portal",
        description=None,
        status=ApplicationClientStatus.ACTIVE,
        secrets=[],
        scope_grants=[ApplicationClientScopeGrant(scope_key=scope_key, mode=mode) for scope_key, mode in grants],
        created_at=_NOW,
        updated_at=_NOW,
    )
