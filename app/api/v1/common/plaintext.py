"""Responses that carry a plaintext secret are never cached (user-authentication spec, "Plaintext exists once").

A response model types the field that holds a secret the knotum API shows once - a token, a client secret, a
one-time code - as ``PlaintextSecret``. Every response of a route with such a model, success and error alike, then
carries ``NO_STORE_HEADERS``: the middleware stamps each response the app's routing builds, and the catch-all 500
handler, which runs outside every middleware, adds them itself through ``no_store_headers``. RFC 6749, section 5.1
requires both headers for the token endpoint; the other routes get the same answer.
"""

from functools import cache
from typing import Annotated, Any, Final, get_args, get_origin

from fastapi import FastAPI
from fastapi.routing import APIRoute
from pydantic import BaseModel
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send


class _PlaintextSecretMarker:
    """Marks a response field whose value is a secret shown this once; it changes neither validation nor schema."""


PLAINTEXT_SECRET: Final = _PlaintextSecretMarker()
PlaintextSecret = Annotated[str, PLAINTEXT_SECRET]
"""A secret the response shows once: the route that returns it answers with ``NO_STORE_HEADERS``."""

NO_STORE_HEADERS: Final[dict[str, str]] = {"Cache-Control": "no-store", "Pragma": "no-cache"}


def returns_plaintext_secret(route: object) -> bool:
    """Whether ``route`` - the one a request matched, ``scope["route"]`` - answers with a ``PlaintextSecret``."""
    model = route.response_model if isinstance(route, APIRoute) else None
    return model is not None and _carries_plaintext_secret(model)


def no_store_headers(scope: Scope) -> dict[str, str]:
    """``NO_STORE_HEADERS`` if the request's route returns a plaintext secret, else none."""
    return dict(NO_STORE_HEADERS) if returns_plaintext_secret(scope.get("route")) else {}


def register_no_store(app: FastAPI) -> None:
    """Stamp ``NO_STORE_HEADERS`` on every response of a route that returns a plaintext secret."""
    app.add_middleware(_NoStoreMiddleware)


class _NoStoreMiddleware:
    """Adds the headers when the response starts: by then the router has put the matched route into the scope."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_no_store(message: Message) -> None:
            if message["type"] == "http.response.start" and (headers := no_store_headers(scope)):
                MutableHeaders(scope=message).update(headers)
            await send(message)

        await self.app(scope, receive, send_with_no_store)


@cache
def _carries_plaintext_secret(response_model: Any) -> bool:
    return _holds_secret(response_model, set())


def _holds_secret(annotation: Any, seen: set[type[BaseModel]]) -> bool:
    """Whether ``annotation`` holds a ``PlaintextSecret`` anywhere: itself, a field of a model, nested models,
    unions (``... | None``) and containers (``list[...]``) included. ``seen`` stops at a model met before."""
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        if annotation in seen:
            return False
        seen.add(annotation)
        return any(
            PLAINTEXT_SECRET in field.metadata or _holds_secret(field.annotation, seen)
            for field in annotation.model_fields.values()
        )
    if get_origin(annotation) is Annotated:
        return PLAINTEXT_SECRET in annotation.__metadata__ or _holds_secret(get_args(annotation)[0], seen)
    return any(_holds_secret(argument, seen) for argument in get_args(annotation))
