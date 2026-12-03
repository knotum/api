from fastapi import APIRouter

from . import notifications

# Outside `/api/v1` and outside `openapi.json` (decision X): no generated client calls Graph's routes. The tag only
# feeds `operation_id`, which every route needs.
graph_router = APIRouter(prefix="/graph", tags=["graph"])
graph_router.include_router(notifications.router)


__all__ = [
    "graph_router",
]
