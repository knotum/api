from fastapi import APIRouter

from . import mailboxes

router = APIRouter(prefix="/calendar", tags=["calendar"])
router.include_router(mailboxes.router)


__all__ = [
    "router",
]
