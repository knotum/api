"""``Cache-Control: no-store`` on every response of a route whose response schema carries a plaintext secret.

A token, a client secret or a one-time token is shown once, in the response that creates it (user-authentication
spec, "Plaintext exists once"); no cache between the knotum API and a client may keep that response - the portal's
backend, a reverse proxy, an HTTP library. RFC 6749, section 5.1 demands the header of the token endpoint, and its
denials come from the same endpoint (section 5.2).

A schema types such a value as ``PlaintextSecret``; the routes follow from their response schemas, so a new route
that returns one gets the header without being named anywhere. The middleware sets it after routing, on the way
out, so it reaches every response of such a route alike: the success, an OAuth2 denial ``create_token`` returns and
every error its exception handlers answer. Only the catch-all 500 is built outside it, and it carries no secret.
"""

from collections.abc import Callable
from typing import Annotated, Any

from fastapi import FastAPI
from fastapi.routing import APIRoute, iter_route_contexts
from pydantic import TypeAdapter, WithJsonSchema
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

SECRET_FORMAT = "password"
NO_STORE = "no-store"

PlaintextSecret = Annotated[str, WithJsonSchema({"type": "string", "format": SECRET_FORMAT})]
"""A secret a response shows in plain text. Its JSON schema says ``format: password``, the OpenAPI hint to obscure
the value, and every response of a route whose response schema holds one says ``Cache-Control: no-store``."""


def no_store_operations(app: FastAPI) -> frozenset[str]:
    """The operation IDs of the routes whose response schema carries a ``PlaintextSecret``."""
    return frozenset(_secret_routes(app))


def register_no_store(app: FastAPI) -> None:
    """Send ``Cache-Control: no-store`` with every response of the routes whose response carries a secret.

    Call once in ``main.py``, after every route is registered: the routes are derived right away.
    """
    app.add_middleware(NoStoreMiddleware, endpoints=frozenset(_secret_routes(app).values()))


class NoStoreMiddleware:
    """Marks every response ``no-store`` whose route the router matched to one of ``endpoints``.

    Keyed on the endpoint the router put into the scope - the route object it puts there is the one its router
    built, without the prefix and the operation ID the app gives it. A response without a matched route, such as an
    unknown path, stays as it is.
    """

    def __init__(self, app: ASGIApp, *, endpoints: frozenset[Callable[..., Any]]) -> None:
        self.app = app
        self.endpoints = endpoints

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_no_store(message: Message) -> None:
            if message["type"] == "http.response.start" and scope.get("endpoint") in self.endpoints:
                MutableHeaders(scope=message)["Cache-Control"] = NO_STORE
            await send(message)

        await self.app(scope, receive, send_no_store)


def _secret_routes(app: FastAPI) -> dict[str, Callable[..., Any]]:
    """The routes as the app serves them whose response schema carries a ``PlaintextSecret``, at any depth: each
    one's operation ID with its endpoint."""
    return {
        context.unique_id: route.endpoint
        for context in iter_route_contexts(app.routes)
        if isinstance(route := context.original_route, APIRoute)
        and route.response_model is not None
        and _marks_secret(TypeAdapter(route.response_model).json_schema(mode="serialization"))
    }


def _marks_secret(node: Any) -> bool:
    """Whether a JSON schema marks a value as a plaintext secret - nested models too, as its ``$defs`` hold them."""
    if isinstance(node, dict):
        return node.get("format") == SECRET_FORMAT or any(_marks_secret(value) for value in node.values())
    if isinstance(node, list):
        return any(_marks_secret(value) for value in node)
    return False
