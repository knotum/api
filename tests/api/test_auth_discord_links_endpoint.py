"""The Discord link routes over their service seams: the wire type, the actor, the 204 (AUTH-9, AUTH-18; no database).
Their status codes, scopes and errors are rows of `test_route_contract.py`."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from app.core.auth import Scope
from app.core.db.models import DiscordAccount
from app.services.auth import discord_link_codes as discord_link_codes_service
from app.services.auth import discord_links as discord_links_service
from tests.api.stubbed_app import application_headers, stubbed_client

SNOWFLAKE = 123456789012345678
PATH = f"/api/v1/auth/discord-links/{SNOWFLAKE}"
PARTY_ID = UUID("11111111-1111-1111-1111-111111111111")
STAMP = datetime(2026, 9, 25, 8, 0, tzinfo=UTC)
REDEEM_PATH = "/api/v1/auth/discord-links/redeem"
CODE = "sf_ua_the-link-code"


def _link() -> DiscordAccount:
    link = DiscordAccount(discord_id=SNOWFLAKE, party_id=PARTY_ID, active=True, is_primary=False)
    link.created_at = link.updated_at = STAMP
    return link


async def test_put_passes_the_id_the_party_and_the_actor_and_answers_the_link_as_a_string(monkeypatch):
    calls: list[dict[str, object]] = []

    async def fake(session: object, **kwargs: object) -> DiscordAccount:
        calls.append(kwargs)
        return _link()

    monkeypatch.setattr(discord_links_service, "link_discord_account", fake)
    async with stubbed_client() as client:
        response = await client.put(
            PATH, json={"party_id": str(PARTY_ID)}, headers=application_headers(Scope.AUTH_USERS_MANAGE)
        )

    assert response.status_code == 200
    assert response.json() == {
        "discord_user_id": str(SNOWFLAKE),
        "party_id": str(PARTY_ID),
        "active": True,
        "created_at": "2026-09-25T08:00:00Z",
        "updated_at": "2026-09-25T08:00:00Z",
    }
    assert calls[0]["discord_user_id"] == SNOWFLAKE and calls[0]["party_id"] == PARTY_ID
    assert getattr(calls[0]["actor"], "client_id") == "operator"  # noqa: B009 (ty: `actor` is typed `object`)


async def test_delete_answers_204(monkeypatch):
    async def fake(session: object, **kwargs: object) -> None:
        return None

    monkeypatch.setattr(discord_links_service, "unlink_discord_account", fake)
    async with stubbed_client() as client:
        response = await client.delete(PATH, headers=application_headers(Scope.AUTH_USERS_MANAGE))

    assert response.status_code == 204


# The type's own refusals are `tests/auth/test_discord_user_id.py`'s; here the path's wiring to it.
@pytest.mark.parametrize("bad", ["1e3"])
async def test_a_malformed_discord_user_id_is_422_and_never_reaches_the_service(monkeypatch, bad: str):
    async def fake(session: object, **kwargs: object) -> DiscordAccount:
        raise AssertionError("the service must not run")

    monkeypatch.setattr(discord_links_service, "link_discord_account", fake)
    async with stubbed_client() as client:
        response = await client.put(
            f"/api/v1/auth/discord-links/{bad}",
            json={"party_id": str(uuid4())},
            headers=application_headers(Scope.AUTH_USERS_MANAGE),
        )

    assert (response.status_code, response.json()["code"]) == (422, "validation_error")


async def test_redeem_passes_the_code_the_id_and_the_actor_and_answers_the_link(monkeypatch):
    calls: list[dict[str, object]] = []

    async def fake(session: object, **kwargs: object) -> DiscordAccount:
        calls.append(kwargs)
        return _link()

    monkeypatch.setattr(discord_link_codes_service, "redeem_discord_link_code", fake)
    async with stubbed_client() as client:
        response = await client.post(
            REDEEM_PATH,
            json={"token": CODE, "discord_user_id": str(SNOWFLAKE)},
            headers=application_headers(Scope.AUTH_USERS_EXCHANGE),
        )

    assert (response.status_code, response.json()["discord_user_id"]) == (200, str(SNOWFLAKE))
    assert (calls[0]["plaintext"], calls[0]["discord_user_id"]) == (CODE, SNOWFLAKE)
    assert getattr(calls[0]["actor"], "client_id") == "operator"  # noqa: B009 (ty: `actor` is typed `object`)


# The type's own refusals are `tests/auth/test_discord_user_id.py`'s; here the body's wiring: a number, and a string.
@pytest.mark.parametrize("discord_user_id", [SNOWFLAKE, "1e3"])
async def test_redeem_refuses_a_discord_user_id_that_is_no_decimal_string(monkeypatch, discord_user_id: object):
    """A JSON number is refused, never rounded: JavaScript may already have turned the snowflake into another user."""

    async def fake(session: object, **kwargs: object) -> DiscordAccount:
        raise AssertionError("the service must not run")

    monkeypatch.setattr(discord_link_codes_service, "redeem_discord_link_code", fake)
    async with stubbed_client() as client:
        response = await client.post(
            REDEEM_PATH,
            json={"token": CODE, "discord_user_id": discord_user_id},
            headers=application_headers(Scope.AUTH_USERS_EXCHANGE),
        )

    assert (response.status_code, response.json()["code"]) == (422, "validation_error")
    assert [error["loc"] for error in response.json()["errors"]] == [["body", "discord_user_id"]]
