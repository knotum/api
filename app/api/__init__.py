from fastapi import APIRouter

from .graph import graph_router
from .system import system_router
from .v1.router import router as v1_router

router = APIRouter()
router.include_router(system_router)
router.include_router(v1_router)
router.include_router(graph_router, include_in_schema=False)


__all__ = [
    "router",
]
