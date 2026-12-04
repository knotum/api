"""Request vocabulary of the routes Microsoft Graph calls, with their bounds (calendar-categories spec, decision X).

The body is a batch of raw notifications: ``app/services/calendar/notifications.py`` reads each one, so one it
cannot use is dropped alone instead of refusing the request.
"""

import unicodedata
from typing import Annotated, Any

from fastapi import Depends, Query
from pydantic import AfterValidator, BaseModel, Field

MAX_BODY_BYTES = 1024 * 1024
MAX_NOTIFICATIONS = 1000
MAX_VALIDATION_TOKEN_LENGTH = 4096


def _without_control_characters(token: str) -> str:
    if any(unicodedata.category(char) == "Cc" for char in token):
        raise ValueError("Value must not hold a control character")
    return token


def _validation_token(
    token: Annotated[
        str | None,
        Query(alias="validationToken", min_length=1, max_length=MAX_VALIDATION_TOKEN_LENGTH),
        AfterValidator(_without_control_characters),
    ] = None,
) -> str | None:
    return token


class NotificationBatch(BaseModel):
    """Graph's body: the notifications under ``value``; every other field is ignored."""

    value: list[Any] = Field(max_length=MAX_NOTIFICATIONS)


def _notifications(batch: NotificationBatch | None = None) -> list[Any]:
    """A validation request comes without a body."""
    return [] if batch is None else batch.value


ValidationToken = Annotated[str | None, Depends(_validation_token)]
"""The token of a validation request, decoded; ``None`` for a notification."""
Notifications = Annotated[list[Any], Depends(_notifications)]
"""The raw notifications of the body, at most ``MAX_NOTIFICATIONS``."""
