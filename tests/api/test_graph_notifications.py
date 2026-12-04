"""The routes Microsoft Graph calls, without a database (calendar-categories spec, P0-6, decision X).

A validation request and every refused request must answer without touching the database: their session is a guard
that fails the request on any use, so a route that reads a row answers ``500``, not what the test expects.
"""

import json
from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from app.api.graph.params import MAX_BODY_BYTES, MAX_NOTIFICATIONS, MAX_VALIDATION_TOKEN_LENGTH
from app.core.db.dependencies import get_db_session
from app.main import app
from app.services.calendar import jobs
from app.services.calendar.notifications import client_state_digest

ROUTES = ("/graph/notifications", "/graph/lifecycle")
OPENAPI = Path(__file__).resolve().parents[2] / "openapi.json"


class _UntouchableSession:
    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"the database was used ({name})")


async def _guard_session() -> AsyncIterator[object]:
    yield _UntouchableSession()


@pytest.fixture
async def graph() -> AsyncIterator[AsyncClient]:
    app.dependency_overrides[get_db_session] = _guard_session
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://testserver"
        ) as client:
            yield client
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize(
    ("query", "token"),
    [
        ("validationToken=synthetic-token", "synthetic-token"),
        ("validationToken=Validation%3A%20a%2Bb%26c%3Dd%2F%C3%A9", "Validation: a+b&c=d/é"),
        ("validationToken=" + "x" * MAX_VALIDATION_TOKEN_LENGTH, "x" * MAX_VALIDATION_TOKEN_LENGTH),
    ],
)
async def test_a_validation_request_is_answered_with_the_decoded_token(
    graph: AsyncClient, route: str, query: str, token: str
):
    response = await graph.post(f"{route}?{query}", headers={"content-type": "text/plain; charset=utf-8"})

    assert response.status_code == 200
    assert response.headers["content-type"].split(";")[0] == "text/plain"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.text == token


@pytest.mark.parametrize("route", ROUTES)
async def test_a_validation_request_with_a_notification_body_is_answered_before_the_body_counts(
    graph: AsyncClient, route: str
):
    notification = {"subscriptionId": "s", "clientState": "c", "resourceData": {"id": "e"}, "lifecycleEvent": "missed"}

    response = await graph.post(f"{route}?validationToken=synthetic-token", json={"value": [notification]})

    assert (response.status_code, response.text) == (200, "synthetic-token")


def test_the_debounce_is_decision_d():
    assert (jobs.TAG_DELAY, jobs.TAG_MAX_DELAY) == (timedelta(seconds=10), timedelta(seconds=60))


def test_the_client_state_digest_is_sha256():
    """A known answer (FIPS 180-2, "abc"): the fixtures digest with the same function, so they cannot tell."""
    assert client_state_digest("abc") == bytes.fromhex(
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    )


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize(
    "token",
    ["x" * (MAX_VALIDATION_TOKEN_LENGTH + 1), "a%0Ab", "a%00b", "a%7Fb", "a%C2%85b", ""],
    ids=["too-long", "newline", "nul", "delete", "c1-control", "empty"],
)
async def test_a_validation_token_too_long_or_with_a_control_character_is_refused(
    graph: AsyncClient, route: str, token: str
):
    response = await graph.post(f"{route}?validationToken={token}")

    assert response.status_code == 422
    assert response.json()["code"] == "validation_error"
    assert response.headers.get("x-content-type-options") is None


async def _too_large_stream() -> AsyncIterator[bytes]:
    for _ in range(3):
        yield b" " * (MAX_BODY_BYTES // 2)


@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.parametrize("length", ["truthful", "lying", "missing"])
async def test_a_body_above_the_bound_is_refused_while_it_is_read(graph: AsyncClient, route: str, length: str):
    headers = {"content-type": "application/json"}
    if length == "truthful":
        response = await graph.post(route, content=b" " * (MAX_BODY_BYTES + 1), headers=headers)
    elif length == "lying":
        response = await graph.post(
            route, content=b" " * (2 * MAX_BODY_BYTES), headers={**headers, "content-length": "2"}
        )
    else:
        response = await graph.post(route, content=_too_large_stream(), headers=headers)

    assert response.status_code == 413


@pytest.mark.parametrize("route", ROUTES)
async def test_a_batch_above_the_bound_is_refused(graph: AsyncClient, route: str):
    notification = {"subscriptionId": "s", "clientState": "c", "resourceData": {"id": "e"}, "lifecycleEvent": "missed"}

    response = await graph.post(route, json={"value": [notification] * (MAX_NOTIFICATIONS + 1)})

    assert response.status_code == 422
    assert response.json()["errors"][0]["loc"] == ["body", "value"]


@pytest.mark.parametrize("route", ROUTES)
async def test_a_body_at_the_bounds_reaches_the_database(graph: AsyncClient, route: str):
    """The guard is real: a batch within both bounds is read, so the guard session fails it."""
    notification = {"subscriptionId": "s", "clientState": "c", "resourceData": {"id": "e"}, "lifecycleEvent": "missed"}
    body = json.dumps({"value": [notification] * MAX_NOTIFICATIONS}).encode()
    padded = body[:-1] + b" " * (MAX_BODY_BYTES - len(body)) + body[-1:]

    response = await graph.post(route, content=padded, headers={"content-type": "application/json"})

    assert len(padded) == MAX_BODY_BYTES
    assert response.status_code == 500


@pytest.mark.parametrize("route", ROUTES)
async def test_a_body_that_is_no_json_object_is_refused(graph: AsyncClient, route: str):
    for content in (b"[" * 100_000, b"not json", b'{"value": 1}'):
        response = await graph.post(route, content=content, headers={"content-type": "application/json"})

        assert response.status_code in {400, 422}


def test_the_graph_routes_are_not_in_the_contract():
    generated = app.openapi()
    committed = json.loads(OPENAPI.read_text())

    for schema in (generated, committed):
        assert not [path for path in schema["paths"] if path.startswith("/graph")]
        assert "graph" not in {tag["name"] for tag in schema["tags"]}
