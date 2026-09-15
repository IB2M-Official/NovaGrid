"""
NovaGrid — Tasks Endpoints (B2B Engine)
=======================================
Enforces B2B authentication via X-API-Key, dynamic timeout calculations:
  T_timeout = alpha * T_est + beta * (S_payload / BW_min) + Delta_clock
and real-time task tracking under /tasks/status/{task_id}.
"""

import json
import logging
from uuid import UUID, uuid4
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from api.auth import verify_b2b_api_key
from core.dispatcher import Dispatcher
from core.schemas import (
    WorkloadSubmitPayload,
    WorkloadSubmitResponse,
    TaskType,
    TaskStatus,
)
from infrastructure.db import get_db
from infrastructure.models import TaskModel, BatchModel
from infrastructure.redis_client import get_redis_pool

logger = logging.getLogger("novagrid.api.tasks")
router = APIRouter(dependencies=[Depends(verify_b2b_api_key)])

BW_MIN_BYTES_PER_SEC = 250 * 1024  # 250 KB/s
DELTA_CLOCK_SEC = 5.0              # Clock skew margin

def calculate_formal_timeout(task_type: TaskType, estimated_seconds: float, payload_bytes: int) -> int:
    """
    Computes dynamic timeout via:
    T_timeout = alpha * T_est + beta * (S_payload / BW_min) + Delta_clock
    """
    alpha = 4.0 if task_type in [TaskType.TYPE_SCRAPING, TaskType.TYPE_ML_INFERENCE, TaskType.TYPE_IMAGE_PROCESS] else 2.0
    beta = 1.5  # Transport safety factor
    transfer_latency = beta * (payload_bytes / BW_MIN_BYTES_PER_SEC)
    raw_timeout = (alpha * estimated_seconds) + transfer_latency + DELTA_CLOCK_SEC
    return max(20, min(int(raw_timeout), 600))

@router.post(
    "/submit",
    response_model=WorkloadSubmitResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Submit B2B Workload (Requires X-API-Key)"
)
async def submit_workload(
    payload: WorkloadSubmitPayload,
    db: AsyncSession = Depends(get_db),
):
    redis = await get_redis_pool()
    dispatcher = Dispatcher(redis=redis)
    
    batch_id = uuid4()
    batch = BatchModel(
        batch_id=batch_id,
        client_id=payload.client_id,
        workload_name=payload.workload_name,
        total_tasks=len(payload.items),
        callback_url=payload.callback_url,
    )
    db.add(batch)

    task_ids = []
    total_est = 0

    for item in payload.items:
        t_id = uuid4()
        payload_serialized = item.payload.model_dump_json()
        payload_size = len(payload_serialized.encode("utf-8"))

        timeout_sec = calculate_formal_timeout(
            task_type=item.task_type,
            estimated_seconds=item.estimated_seconds,
            payload_bytes=payload_size
        )
        total_est += item.estimated_seconds

        task = TaskModel(
            task_id=t_id,
            batch_id=batch_id,
            task_type=item.task_type.value,
            payload_json=payload_serialized,
            estimated_seconds=item.estimated_seconds,
            timeout_seconds=timeout_sec,
            priority=item.priority,
            status=TaskStatus.PENDING.value,
        )
        db.add(task)
        task_ids.append(str(t_id))

    await db.commit()

    if task_ids:
        await redis.rpush("novagrid:queue", *task_ids)

    return WorkloadSubmitResponse(
        batch_id=batch_id,
        task_count=len(task_ids),
        task_ids=task_ids,
        estimated_completion_seconds=total_est * 2,
    )

@router.get(
    "/status/{task_id}",
    summary="Query Real-Time Task Execution State"
)
async def get_task_status(
    task_id: UUID,
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(TaskModel).where(TaskModel.task_id == task_id))
    task = result.scalar_one_or_none()

    if not task:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="TASK_NOT_FOUND"
        )

    return {
        "task_id": str(task.task_id),
        "status": task.status,
        "task_type": task.task_type,
        "submitted_at": task.created_at.isoformat(),
        "assigned_at": task.assigned_at.isoformat() if task.assigned_at else None,
        "completed_at": task.completed_at.isoformat() if task.completed_at else None,
        "execution_time_ms": task.execution_time_ms,
        "assigned_worker": task.assigned_device_id,
        "result": task.result_payload,
        "error": task.error_message,
    }
