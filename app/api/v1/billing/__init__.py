from fastapi import APIRouter

from . import (
    blocks,
    calendar,
    invoices,
    lessons,
    payers,
    payment_requests,
    prepaid,
    rates,
    subject_parts,
    subjects,
    sync_status,
)

router = APIRouter(prefix="/billing", tags=["billing"])
router.include_router(lessons.router)
router.include_router(rates.router)
router.include_router(payers.router)
router.include_router(calendar.router)
router.include_router(invoices.router)
router.include_router(blocks.router)
router.include_router(prepaid.router)
router.include_router(payment_requests.router)
router.include_router(sync_status.router)
router.include_router(subjects.router)
router.include_router(subject_parts.router)


__all__ = [
    "router",
]
