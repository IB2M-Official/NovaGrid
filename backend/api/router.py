"""
NovaGrid — API Router
=====================
Aggregates all versioned endpoint modules.
"""

from fastapi import APIRouter

from api.tasks import router as tasks_router
from api.network import router as network_router

api_router = APIRouter()
api_router.include_router(tasks_router, prefix="/tasks", tags=["Tasks"])
api_router.include_router(network_router, prefix="/network", tags=["Network"])
