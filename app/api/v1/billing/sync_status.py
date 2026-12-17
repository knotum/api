from fastapi import APIRouter

from app.api.v1.common import DBSession
from app.core.auth import Scope, require_scopes
from app.services.billing import sync_state as sync_state_service

from .schemas import SyncStatusResponse

router = APIRouter()


@router.get("/sync-status", dependencies=[require_scopes(Scope.BILLING_READ)])
async def get_sync_status(session: DBSession) -> SyncStatusResponse:
    """How current billing's copies are: when the calendar import and the invoice refresh last succeeded and last
    ran, the failing run's error class and the last success's counts. A source that never ran answers `null` times.

    The calendar import runs by itself every 15 minutes; a successful `POST /calendar/import` counts too, a failing
    one changes nothing here. The invoice refresh runs by itself once a day at 09:00 Berlin; the refresh route
    changes nothing here."""
    return SyncStatusResponse.from_model(await sync_state_service.sync_status(session))
