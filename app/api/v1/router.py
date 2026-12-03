from fastapi import APIRouter

from . import auth, billing, calendar, crm

router = APIRouter(prefix="/api/v1")
router.include_router(auth.router)
router.include_router(crm.router)
router.include_router(billing.router)
router.include_router(calendar.router)
