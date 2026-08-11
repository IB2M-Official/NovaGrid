"""
NovaGrid — Task Endpoints
=========================
Handles the two core SDK↔Server interactions:

  POST /tasks/request  — An Android device asks for a task to execute.
  POST /tasks/submit   — An Android device returns a completed result.

Also exposes B2B endpoints:

  POST /tasks/dispatch — A B2B client submits a large workload.
  GET  /tasks/{task_id} — Query task status.
"""

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status

from core.dispatcher import Dispatcher
from core.schemas import (
    TaskRequestPayload,
    TaskSubmitPayload,
    WorkloadDispatchPayload,
    TaskResponse,
    WorkloadDispatchResponse,
)
from infrastructure.db import get_db
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger("novagrid.api.tasks")
router = APIRouter()


def get_dispatcher(request: Request) -> Dispatcher:
    """Inject a Dispatcher bound to the shared Redis pool."""
    return Dispatcher(redis=request.app.state.redis)


# ---------------------------------------------------------------------------
# SDK-facing endpoints
# ---------------------------------------------------------------------------

@router.post(
    "/request",
    response_model=TaskResponse,
    summary="SDK: Request a task to execute",
    description=(
        "Called by the Android SDK when the device passes all hardware checks "
        "(Wi-Fi, battery). Returns the next available task from the Redis queue "
        "or 204 if the queue is empty."
    ),
)
async def request_task(
    payload: TaskRequestPayload,
    dispatcher: Dispatcher = Depends(get_dispatcher),
    db: AsyncSession = Depends(get_db),
):
    task = await dispatcher.assign_task(device_id=payload.device_id, db=db)
    if task is None:
        raise HTTPException(
            status_code=status.HTTP_204_NO_CONTENT,
            detail="No tasks available at this time.",
        )
    logger.info("Task %s assigned to device %s", task.task_id, payload.device_id)
    return task


@router.post(
    "/submit",
    status_code=status.HTTP_200_OK,
    summary="SDK: Submit a completed task result",
    description=(
        "Called by the Android SDK after a task finishes. Validates the submission "
        "against the task record, persists the result, and marks the task COMPLETED."
    ),
)
async def submit_task(
    payload: TaskSubmitPayload,
    dispatcher: Dispatcher = Depends(get_dispatcher),
    db: AsyncSession = Depends(get_db),
):
    success = await dispatcher.receive_result(payload=payload, db=db)
    if not success:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Task not found, already completed, or timed out.",
        )
    logger.info("Result received for task %s", payload.task_id)
    return {"status": "accepted", "task_id": str(payload.task_id)}


# ---------------------------------------------------------------------------
# B2B-facing endpoints
# ---------------------------------------------------------------------------

@router.post(
    "/dispatch",
    response_model=WorkloadDispatchResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="B2B: Dispatch a large workload",
    description=(
        "Accepts a B2B workload, slices it into micro-tasks, and enqueues "
        "them in Redis for distribution to the device fleet."
    ),
)
async def dispatch_workload(
    payload: WorkloadDispatchPayload,
    dispatcher: Dispatcher = Depends(get_dispatcher),
    db: AsyncSession = Depends(get_db),
):
    batch = await dispatcher.ingest_workload(payload=payload, db=db)
    logger.info(
        "Workload ingested: %d tasks created for client %s",
        batch.task_count,
        payload.client_id,
    )
    return batch


@router.get(
    "/{task_id}",
    summary="Query task status",
    description="Returns current status and result (if available) for a given task ID.",
)
async def get_task_status(
    task_id: UUID,
    db: AsyncSession = Depends(get_db),
):
    from infrastructure.models import TaskModel
    from sqlalchemy import select

    result = await db.execute(select(TaskModel).where(TaskModel.task_id == task_id))
    task = result.scalar_one_or_none()
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found.")

    return {
        "task_id": str(task.task_id),
        "status": task.status,
        "task_type": task.task_type,
        "created_at": task.created_at.isoformat(),
        "completed_at": task.completed_at.isoformat() if task.completed_at else None,
        "result_payload": task.result_payload,
        "assigned_device": task.assigned_device_id,
        "retry_count": task.retry_count,
    }
