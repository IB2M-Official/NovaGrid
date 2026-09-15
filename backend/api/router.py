"""
NovaGrid — API Router
=====================
Aggregates all versioned endpoint modules.

Route map:
  /api/v1/tasks/*    → B2B workload submission & status queries
  /api/v1/workers/*  → SDK device task claiming & result submission
  /api/v1/network/*  → Fleet monitoring & statistics
"""

from fastapi import APIRouter

from api.tasks import router as tasks_router
from api.workers import router as workers_router
from api.network import router as network_router

api_router = APIRouter()

api_router.include_router(tasks_router,   prefix="/tasks",   tags=["Tasks (B2B)"])
api_router.include_router(workers_router, prefix="/workers", tags=["Workers (SDK)"])
api_router.include_router(network_router, prefix="/network", tags=["Network"])
