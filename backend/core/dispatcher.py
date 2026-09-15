"""
NovaGrid — Dispatcher (Core Business Logic)
============================================
Orchestrates the full lifecycle of every micro-task:

  ingest_workload  → Slice a B2B WorkloadSubmitPayload into TaskModel rows,
                     persist to PostgreSQL, push UUIDs onto the Redis queue.

  assign_task      → Atomically LPOP a task UUID from Redis, mark EN_COURS,
                     set a Redis watchdog key with TTL = timeout_seconds,
                     return TaskResponse to the Android SDK.

  receive_result   → Validate the WorkerSubmitResultPayload, mark COMPLETED
                     (or ECHEC_ERREUR), delete the watchdog, fire webhook if
                     the entire batch is now done.

Redis key conventions
─────────────────────
  novagrid:queue            — LIST  (RPUSH enqueue / LPOP dequeue — FIFO)
  novagrid:watchdog:<uuid>  — STRING  TTL = timeout_seconds
                              Expiry detected by TimeoutRequeueLoop.
"""

import json
import logging
from datetime import datetime, timezone
from uuid import UUID, uuid4

import httpx
from redis.asyncio import Redis
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from core.schemas import (
    TaskResponse,
    TaskType,
    TaskStatus,
    TaskPayload,
    WorkerClaimPayload,
    WorkerSubmitResultPayload,
    WorkloadSubmitPayload,
    WorkloadSubmitResponse,
)
from core.timeout_calculator import calculate_timeout
from infrastructure.models import TaskModel, BatchModel

logger = logging.getLogger("novagrid.dispatcher")

QUEUE_KEY       = "novagrid:queue"
WATCHDOG_PREFIX = "novagrid:watchdog:"


class Dispatcher:
    def __init__(self, redis: Redis):
        self.redis = redis

    # ------------------------------------------------------------------
    # B2B: Workload Ingestion  (POST /tasks/submit)
    # ------------------------------------------------------------------

    async def ingest_workload(
        self,
        payload: WorkloadSubmitPayload,
        db: AsyncSession,
    ) -> WorkloadSubmitResponse:
        """
        1. Create a BatchModel in PostgreSQL.
        2. For each WorkloadItem create a TaskModel with computed timeout.
        3. RPUSH all task UUIDs onto the Redis FIFO queue.
        4. Return a WorkloadSubmitResponse with the batch summary.
        """
        batch_id = uuid4()

        batch = BatchModel(
            batch_id=batch_id,
            client_id=payload.client_id,
            workload_name=payload.workload_name,
            total_tasks=len(payload.items),
            callback_url=payload.callback_url,
        )
        db.add(batch)

        task_ids: list[str] = []
        total_estimated = 0

        for item in payload.items:
            task_id = uuid4()
            # Core business rule: timeout = estimated × multiplier (min ×2)
            timeout = calculate_timeout(item.task_type, item.estimated_seconds)
            total_estimated += item.estimated_seconds

            task = TaskModel(
                task_id=task_id,
                batch_id=batch_id,
                task_type=item.task_type.value,
                payload_json=item.payload.model_dump_json(),
                estimated_seconds=item.estimated_seconds,
                timeout_seconds=timeout,
                priority=item.priority,
                status=TaskStatus.PENDING.value,
            )
            db.add(task)
            task_ids.append(str(task_id))

        await db.commit()

        # Enqueue all task UUIDs (RPUSH = FIFO tail insertion)
        if task_ids:
            await self.redis.rpush(QUEUE_KEY, *task_ids)

        logger.info(
            "Batch %s: %d tasks enqueued for client '%s'.",
            batch_id, len(task_ids), payload.client_id,
        )

        return WorkloadSubmitResponse(
            batch_id=batch_id,
            task_count=len(task_ids),
            task_ids=task_ids,
            estimated_completion_seconds=total_estimated * 2,
        )

    # ------------------------------------------------------------------
    # SDK: Task Assignment  (GET /workers/get-task)
    # ------------------------------------------------------------------

    async def assign_task(
        self,
        claim: WorkerClaimPayload,
        db: AsyncSession,
    ) -> TaskResponse | None:
        """
        1. LPOP the oldest task UUID from Redis (non-blocking).
        2. Load the TaskModel from PostgreSQL.
        3. Mark EN_COURS + record assigned_device_id.
        4. Set Redis watchdog key with TTL = timeout_seconds.
        5. Return TaskResponse to the SDK.
        Returns None if the queue is empty.
        """
        raw = await self.redis.lpop(QUEUE_KEY)
        if raw is None:
            return None  # Queue empty → SDK receives HTTP 204

        task_id_str = raw.decode() if isinstance(raw, bytes) else raw

        try:
            task_id = UUID(task_id_str)
        except ValueError:
            logger.error("Invalid UUID popped from queue: %s", task_id_str)
            return None

        result = await db.execute(
            select(TaskModel).where(TaskModel.task_id == task_id)
        )
        task: TaskModel | None = result.scalar_one_or_none()

        if task is None or task.status == TaskStatus.COMPLETED.value:
            logger.warning("Popped stale/missing task %s — skipping.", task_id)
            return None

        # Transition: PENDING → EN_COURS
        task.status            = TaskStatus.EN_COURS.value
        task.assigned_device_id = claim.device_id
        task.assigned_at       = datetime.now(timezone.utc)
        await db.commit()

        # Arm the Redis watchdog (expires when timeout is reached)
        watchdog_key = f"{WATCHDOG_PREFIX}{task_id}"
        await self.redis.set(
            watchdog_key,
            json.dumps({"device_id": claim.device_id, "task_type": task.task_type}),
            ex=task.timeout_seconds,
        )

        logger.info(
            "Task %s (%s) → device %s | timeout=%ds",
            task_id, task.task_type, claim.device_id, task.timeout_seconds,
        )

        return TaskResponse(
            task_id=task.task_id,
            task_type=TaskType(task.task_type),
            payload=TaskPayload.model_validate_json(task.payload_json),
            timeout_seconds=task.timeout_seconds,
            estimated_seconds=task.estimated_seconds,
        )

    # ------------------------------------------------------------------
    # SDK: Result Reception  (POST /workers/submit-result)
    # ------------------------------------------------------------------

    async def receive_result(
        self,
        payload: WorkerSubmitResultPayload,
        db: AsyncSession,
    ) -> bool:
        """
        1. Validate task exists and is still EN_COURS.
        2. Verify device ownership.
        3. Persist result.  Mark COMPLETED or ECHEC_ERREUR.
        4. Delete the Redis watchdog (prevents false timeout requeue).
        5. Fire batch completion webhook if all tasks are done.
        Returns True on success, False on any validation failure.
        """
        result = await db.execute(
            select(TaskModel).where(TaskModel.task_id == payload.task_id)
        )
        task: TaskModel | None = result.scalar_one_or_none()

        if task is None:
            logger.warning("Result for unknown task %s.", payload.task_id)
            return False

        if task.status != TaskStatus.EN_COURS.value:
            logger.warning(
                "Task %s in status '%s' — ignoring late submission.",
                payload.task_id, task.status,
            )
            return False

        if task.assigned_device_id != payload.device_id:
            logger.warning(
                "Device mismatch on task %s: expected %s, got %s.",
                payload.task_id, task.assigned_device_id, payload.device_id,
            )
            return False

        # Persist result
        task.status          = TaskStatus.COMPLETED.value if payload.success \
                               else TaskStatus.ECHEC_ERREUR.value
        task.result_payload  = payload.result
        task.error_message   = payload.error_message
        task.completed_at    = datetime.now(timezone.utc)
        task.execution_time_ms = payload.execution_time_ms
        await db.commit()

        # Disarm the Redis watchdog (task resolved before TTL expired)
        await self.redis.delete(f"{WATCHDOG_PREFIX}{payload.task_id}")

        # Check for batch completion → fire webhook
        await self._maybe_fire_callback(task.batch_id, db)

        return True

    # ------------------------------------------------------------------
    # Internal: Batch completion webhook
    # ------------------------------------------------------------------

    async def _maybe_fire_callback(self, batch_id: UUID, db: AsyncSession):
        """POST to the B2B callback URL when all tasks in a batch are resolved."""
        result = await db.execute(
            select(BatchModel).where(BatchModel.batch_id == batch_id)
        )
        batch: BatchModel | None = result.scalar_one_or_none()
        if batch is None or not batch.callback_url:
            return

        pending = await db.execute(
            select(func.count(TaskModel.task_id)).where(
                TaskModel.batch_id == batch_id,
                TaskModel.status.in_([
                    TaskStatus.PENDING.value,
                    TaskStatus.EN_COURS.value,
                ]),
            )
        )
        if pending.scalar_one() > 0:
            return  # Batch not yet complete

        logger.info(
            "Batch %s fully complete — firing webhook to %s",
            batch_id, batch.callback_url,
        )
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                await client.post(
                    batch.callback_url,
                    json={"batch_id": str(batch_id), "status": "COMPLETED"},
                )
        except Exception as exc:
            logger.error("Webhook to %s failed: %s", batch.callback_url, exc)
