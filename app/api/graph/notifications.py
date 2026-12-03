"""The two routes Microsoft Graph calls (calendar-categories spec, decision X; ADR 0011, point 2).

They take no token - Graph cannot present one - and anyone can call them: what they accept is bounded by the
``clientState`` check of the service and by the bounds of ``params.py``. A body above ``MAX_BODY_BYTES`` is refused
while it is read, a ``Content-Length`` above it before. A request with a ``validationToken`` is Graph's validation
of a new subscription: it is answered with the token and reads no row. Any other request is answered ``202`` once
its jobs are stored - whether a notification counted or not, so no caller learns which subscription exists - and a
failing write answers ``5xx``, which Graph retries.
"""

from fastapi import APIRouter, Response, status
from fastapi.responses import PlainTextResponse

from app.api.v1.common import DBSession
from app.services.calendar import notifications as notifications_service

from .params import MAX_BODY_BYTES, Notifications, ValidationToken

router = APIRouter(max_body_size=MAX_BODY_BYTES)


@router.post("/notifications")
async def receive_notifications(
    validation_token: ValidationToken, notifications: Notifications, session: DBSession
) -> Response:
    """Store a `calendar.tag_event` job per mailbox and event the change notifications name."""
    if validation_token is not None:
        return _validated(validation_token)
    await notifications_service.accept_notifications(session, notifications)
    return Response(status_code=status.HTTP_202_ACCEPTED)


@router.post("/lifecycle")
async def receive_lifecycle(
    validation_token: ValidationToken, notifications: Notifications, session: DBSession
) -> Response:
    """Store the jobs the lifecycle notifications ask for: a renewal, a new subscription or a sync."""
    if validation_token is not None:
        return _validated(validation_token)
    await notifications_service.accept_lifecycle(session, notifications)
    return Response(status_code=status.HTTP_202_ACCEPTED)


def _validated(validation_token: str) -> Response:
    """Graph's validation request wants the decoded token back as plain text; ``nosniff`` keeps a browser from
    reading the echo as anything else."""
    return PlainTextResponse(validation_token, headers={"X-Content-Type-Options": "nosniff"})
