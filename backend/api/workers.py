"""
NovaGrid — Worker Fleet API
===========================
Handles worker node registration, hardware telemetry, task assignment, and result submission.
"""

import json
import logging
from datetime import datetime, timezone
from uuid import UUID
from pydantic import BaseModel, Field
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from core.dispatcher import Dispatcher
from core.schemas import TaskResponse, TaskType, TaskStatus, WorkerSubmitResultPayload
from core.trust_engine import TrustEngine, REVOCATION_THRESHOLD
from infrastructure.db import get_db
from infrastructure.models import TaskModel
from infrastructure.redis_client import get_redis_pool

logger = logging.getLogger("novagrid.api.workers")
router = APIRouter()

class WorkerRegisterPayload(BaseModel):
    hardware_uuid_hash: str = Field(..., description="SHA-256 hashed Android hardware ID.")
    android_version: int = Field(..., description="Android API SDK level (e.g., 33, 34).")
    total_ram_mb: int = Field(..., description="Total device physical memory in megabytes.")
    cpu_cores: int = Field(..., description="Number of logical CPU processing cores.")

@router.post(
    "/register",
    status_code=status.HTTP_201_CREATED,
    summary="Register or authenticate an Android worker node"
)
async def register_worker(payload: WorkerRegisterPayload):
    redis = await get_redis_pool()
    worker_key = f"novagrid:worker:{payload.hardware_uuid_hash}"
    
    existing = await redis.hget(worker_key, "trust_score")
    trust_score = float(existing.decode()) if existing else 1.00
    is_revoked = trust_score < REVOCATION_THRESHOLD

    if is_revoked:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="WORKER_REVOKED_TRUST_THRESHOLD_EXCEEDED"
        )

    await redis.hset(
        worker_key,
        mapping={
            "hardware_hash": payload.hardware_uuid_hash,
            "android_version": str(payload.android_version),
            "ram_mb": str(payload.total_ram_mb),
            "cpu_cores": str(payload.cpu_cores),
            "last_seen": datetime.now(timezone.utc).isoformat(),
            "trust_score": str(trust_score),
            "is_revoked": "0"
        }
    )
    return {
        "status": "registered",
        "worker_id": payload.hardware_uuid_hash,
        "trust_score": trust_score,
        "admissible_task_types": [
            "TYPE_PING", "TYPE_SCRAPING", "TYPE_MATH",
            "TYPE_ML_INFERENCE", "TYPE_IMAGE_PROCESS", "TYPE_NETWORK_MAP"
        ]
    }

@router.get(
    "/get-task",
    response_model=TaskResponse,
    summary="Claim the oldest available task from queue"
)
async def get_task(
    worker_id: str = Query(..., description="Hashed hardware worker ID."),
    battery_level: int = Query(..., ge=0, le=100, description="Current battery percentage."),
    is_charging: bool = Query(..., description="Whether device is currently connected to external power."),
    db: AsyncSession = Depends(get_db)
):
    redis = await get_redis_pool()
    trust_engine = TrustEngine(redis)
    
    score = await trust_engine.get_worker_trust(worker_id)
    if score < REVOCATION_THRESHOLD:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="WORKER_REVOKED_TRUST_THRESHOLD_EXCEEDED"
        )

    dispatcher = Dispatcher(redis)
    from core.schemas import WorkerClaimPayload
    claim = WorkerClaimPayload(
        device_id=worker_id,
        battery_level=battery_level,
        is_charging=is_charging
    )

    task = await dispatcher.assign_task(claim=claim, db=db)
    if not task:
        raise HTTPException(status_code=status.HTTP_204_NO_CONTENT)

    # Track worker-task binding in Redis for auditability
    await redis.set(f"novagrid:assignment:{task.task_id}", worker_id, ex=task.timeout_seconds)
    return task

@router.post(
    "/submit-result",
    status_code=status.HTTP_200_OK,
    summary="Submit executed workload result"
)
async def submit_result(
    payload: WorkerSubmitResultPayload,
    db: AsyncSession = Depends(get_db)
):
    redis = await get_redis_pool()
    dispatcher = Dispatcher(redis)
    success = await dispatcher.receive_result(payload=payload, db=db)
    if not success:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="TASK_SUBMISSION_REJECTED_EXPIRED_OR_INVALID"
        )
    return {"status": "accepted", "task_id": str(payload.task_id)}
