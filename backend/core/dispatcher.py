"""
NovaGrid — Dispatcher (Core Business Logic)
============================================
Orchestrates the full lifecycle of every micro-task:

  ingest_workload  → Slices a B2B WorkloadSubmitPayload into TaskModel rows,
                     persists to PostgreSQL, and pushes UUIDs onto Redis queue.

  assign_task      → Atomically pops (LPOP) the next task UUID from Redis, marks
                     as PROCESSING, sets Redis watchdog key with TTL = timeout_seconds,
                     and returns TaskResponse to the claiming worker node.

  receive_result   → Validates WorkerSubmitResultPayload, marks status as COMPLETED
                     (or FAILED_ERROR), deletes watchdog key, and triggers webhook
                     upon complete batch resolution.

Redis key conventions:
  novagrid:queue            — LIST   (RPUSH enqueue / LPOP dequeue — FIFO)
  novagrid:watchdog:<uuid>  — STRING TTL = timeout_seconds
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
        1. Creates BatchModel in PostgreSQL.
        2. Creates TaskModel instances with dynamic timeouts for each item.
        3. Enqueues (RPUSH) task UUIDs onto the Redis FIFO queue.
        4. Returns WorkloadSubmitResponse with batch metadata.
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
        1. Pops oldest task UUID from Redis (non-blocking).
        2. Retrieves TaskModel record from PostgreSQL.
        3. Updates status to PROCESSING and registers assigned_device_id.
        4. Initializes Redis watchdog with TTL = timeout_seconds.
        5. Returns TaskResponse payload to worker.
        """
        raw = await self.redis.lpop(QUEUE_KEY)
        if raw is None:
            return None  # Queue empty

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
            logger.warning("Popped stale or missing task %s — skipping.", task_id)
            return None

        # Transition state: PENDING -> PROCESSING
        task.status             = TaskStatus.PROCESSING.value
        task.assigned_device_id = claim.device_id
        task.assigned_at        = datetime.now(timezone.utc)
        await db.commit()

        # Arm Redis watchdog key
        watchdog_key = f"{WATCHDOG_PREFIX}{task_id}"
        await self.redis.set(
            watchdog_key,
            json.dumps({"device_id": claim.device_id, "task_type": task.task_type}),
            ex=task.timeout_seconds,
        )

        logger.info(
            "Task %s (%s) assigned to worker %s | timeout=%ds",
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
        1. Validates task exists and remains in PROCESSING state.
        2. Validates worker device ownership.
        3. Commits result, transitions status to COMPLETED or FAILED_ERROR.
        4. Deletes Redis watchdog to prevent false timeout requeue.
        5. Fires batch completion webhook if all batch tasks are done.
        """
        result = await db.execute(
            select(TaskModel).where(TaskModel.task_id == payload.task_id)
        )
        task: TaskModel | None = result.scalar_one_or_none()

        if task is None:
            logger.warning("Received result for unknown task: %s", payload.task_id)
            return False

        if task.status != TaskStatus.PROCESSING.value:
            logger.warning(
                "Task %s has unexpected status '%s' — ignoring submission.",
                payload.task_id, task.status,
            )
            return False

        if task.assigned_device_id != payload.device_id:
            logger.warning(
                "Device assignment mismatch on task %s: expected %s, got %s.",
                payload.task_id, task.assigned_device_id, payload.device_id,
            )
            return False

        # Commit output
        task.status            = TaskStatus.COMPLETED.value if payload.success \
                                 else TaskStatus.FAILED_ERROR.value
        task.result_payload    = payload.result
        task.error_message     = payload.error_message
        task.completed_at      = datetime.now(timezone.utc)
        task.execution_time_ms = payload.execution_time_ms
        await db.commit()

        # Disarm watchdog
        await self.redis.delete(f"{WATCHDOG_PREFIX}{payload.task_id}")

        # Check for batch completion
        await self._maybe_fire_callback(task.batch_id, db)

        return True

    # ------------------------------------------------------------------
    # Internal: Batch completion webhook
    # ------------------------------------------------------------------

    async def _maybe_fire_callback(self, batch_id: UUID, db: AsyncSession):
        """Dispatches HTTP POST to B2B callback URL when all batch tasks are resolved."""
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
                    TaskStatus.PROCESSING.value,
                ]),
            )
        )
        if pending.scalar_one() > 0:
            return

        logger.info(
            "Batch %s completed — dispatching webhook to %s",
            batch_id, batch.callback_url,
        )
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                await client.post(
                    batch.callback_url,
                    json={"batch_id": str(batch_id), "status": "COMPLETED"},
                )
        except Exception as exc:
            logger.error("Webhook invocation failed for %s: %s", batch.callback_url, exc)
