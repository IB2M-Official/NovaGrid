"""
NovaGrid — Network / Fleet Endpoints
======================================
Provides operational visibility into the device fleet and global network stats.
"""

import logging

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func

from infrastructure.db import get_db
from infrastructure.models import TaskModel, TaskStatus

logger = logging.getLogger("novagrid.api.network")
router = APIRouter()


@router.get(
    "/stats",
    summary="Get global network statistics",
    description=(
        "Returns aggregate counts of tasks by status — useful for the B2B dashboard "
        "and internal monitoring."
    ),
)
async def network_stats(db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(TaskModel.status, func.count(TaskModel.task_id).label("count"))
        .group_by(TaskModel.status)
    )
    rows = result.all()
    stats = {row.status: row.count for row in rows}
    return {
        "total": sum(stats.values()),
        "by_status": stats,
    }


@router.get(
    "/queue-depth",
    summary="Get current Redis queue depth",
    description="Returns the number of tasks currently waiting in the Redis queue.",
)
async def queue_depth():
    # Handled by the dispatcher / redis directly in the router dependency
    # This is a lightweight placeholder — full implementation uses Redis LLEN.
    return {"message": "Inject redis from request.app.state.redis for live data."}
