"""
NovaGrid — Dispatcher (Core Business Logic)
============================================
Orchestrates the lifecycle of every task:

  ingest_workload  → Slice a B2B workload into micro-tasks, persist to
                     PostgreSQL, and push task IDs onto the Redis queue.

  assign_task      → Pop a task ID from Redis, mark it EN_COURS, set a
                     Redis "watchdog" key with TTL = timeout_seconds, and
                     return the full task payload to the SDK.

  receive_result   → Validate a submitted result, mark the DB record
                     COMPLETED, delete the watchdog key, and (if a
                     callback URL was registered) fire the webhook.

Redis key conventions
─────────────────────
  novagrid:queue            — LIST  (RPUSH to add, BLPOP to consume)
  novagrid:watchdog:<uuid>  — STRING with TTL = timeout_seconds
                              Value = device_id that was assigned the task.
                              Expiry detected by the TimeoutRequeueLoop.
"""

import json
import logging
from datetime import datetime, timezone
from uuid import UUID, uuid4

import httpx
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.schemas import (
    TaskResponse,
    TaskSubmitPayload,
    WorkloadDispatchPayload,
    WorkloadDispatchResponse,
    TaskType,
    TaskStatus,
)
from core.timeout_calculator import calculate_timeout
from infrastructure.models import TaskModel, BatchModel

logger = logging.getLogger("novagrid.dispatcher")

QUEUE_KEY = "novagrid:queue"
WATCHDOG_PREFIX = "novagrid:watchdog:"


class Dispatcher:
    def __init__(self, redis: Redis):
        self.redis = redis

    # ------------------------------------------------------------------
    # B2B Workload Ingestion
    # ------------------------------------------------------------------

    async def ingest_workload(
        self,
        payload: WorkloadDispatchPayload,
        db: AsyncSession,
    ) -> WorkloadDispatchResponse:
        """
        1. Create a BatchModel record in PostgreSQL.
        2. For each WorkloadItem, create a TaskModel and push its UUID to Redis.
        3. Return the batch summary.
        """
        batch_id = uuid4()
        total_estimated = sum(item.estimated_seconds for item in payload.items)

        # Persist batch metadata
        batch = BatchModel(
            batch_id=batch_id,
            client_id=payload.client_id,
            workload_name=payload.workload_name,
            total_tasks=len(payload.items),
            callback_url=str(payload.callback_url) if payload.callback_url else None,
        )
        db.add(batch)

        # Create individual tasks
        task_ids: list[str] = []
        for item in payload.items:
            task_id = uuid4()
            timeout = calculate_timeout(item.task_type, item.estimated_seconds)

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

        # Enqueue all task IDs into Redis (RPUSH for FIFO order)
        if task_ids:
            await self.redis.rpush(QUEUE_KEY, *task_ids)

        logger.info(
            "Batch %s ingested: %d tasks enqueued for client '%s'.",
            batch_id,
            len(task_ids),
            payload.client_id,
        )

        return WorkloadDispatchResponse(
            batch_id=batch_id,
            task_count=len(task_ids),
            estimated_completion_seconds=total_estimated * 2,  # rough fleet estimate
        )

    # ------------------------------------------------------------------
    # Task Assignment (SDK pull)
    # ------------------------------------------------------------------

    async def assign_task(
        self,
        device_id: str,
        db: AsyncSession,
    ) -> TaskResponse | None:
        """
        Pop the next task from the Redis queue.
        Mark it EN_COURS in PostgreSQL.
        Set a watchdog key in Redis with TTL = timeout_seconds.
        Return the TaskResponse to the SDK.
        """
        # Non-blocking pop from left of list (priority: lowest number = highest priority)
        raw = await self.redis.lpop(QUEUE_KEY)
        if raw is None:
            return None

        task_id = UUID(raw.decode() if isinstance(raw, bytes) else raw)

        # Load from DB
        result = await db.execute(
            select(TaskModel).where(TaskModel.task_id == task_id)
        )
        task: TaskModel | None = result.scalar_one_or_none()

        if task is None or task.status == TaskStatus.COMPLETED.value:
            logger.warning("Popped stale/missing task %s — skipping.", task_id)
            return None

        # Mark as in-progress
        task.status = TaskStatus.EN_COURS.value
        task.assigned_device_id = device_id
        task.assigned_at = datetime.now(timezone.utc)
        await db.commit()

        # Set Redis watchdog with TTL
        watchdog_key = f"{WATCHDOG_PREFIX}{task_id}"
        watchdog_value = json.dumps({"device_id": device_id, "task_type": task.task_type})
        await self.redis.set(watchdog_key, watchdog_value, ex=task.timeout_seconds)

        logger.info(
            "Task %s (%s) assigned to device %s | timeout=%ds",
            task_id,
            task.task_type,
            device_id,
            task.timeout_seconds,
        )

        from core.schemas import TaskPayload
        return TaskResponse(
            task_id=task.task_id,
            task_type=TaskType(task.task_type),
            payload=TaskPayload.model_validate_json(task.payload_json),
            timeout_seconds=task.timeout_seconds,
            estimated_seconds=task.estimated_seconds,
        )

    # ------------------------------------------------------------------
    # Result Reception (SDK push)
    # ------------------------------------------------------------------

    async def receive_result(
        self,
        payload: TaskSubmitPayload,
        db: AsyncSession,
    ) -> bool:
        """
        Validate and persist the result submitted by the SDK.
        Returns True on success, False if the task is invalid/timed out.
        """
        result = await db.execute(
            select(TaskModel).where(TaskModel.task_id == payload.task_id)
        )
        task: TaskModel | None = result.scalar_one_or_none()

        if task is None:
            logger.warning("Received result for unknown task %s.", payload.task_id)
            return False

        if task.status not in (TaskStatus.EN_COURS.value,):
            logger.warning(
                "Task %s is in status '%s'; ignoring late submission.",
                payload.task_id,
                task.status,
            )
            return False

        # Verify device ownership
        if task.assigned_device_id != payload.device_id:
            logger.warning(
                "Device mismatch on task %s: expected %s, got %s.",
                payload.task_id,
                task.assigned_device_id,
                payload.device_id,
            )
            return False

        # Persist result
        task.status = (
            TaskStatus.COMPLETED.value if payload.success else TaskStatus.ECHEC_ERREUR.value
        )
        task.result_payload = payload.result
        task.completed_at = datetime.now(timezone.utc)
        task.execution_time_ms = payload.execution_time_ms
        await db.commit()

        # Delete the watchdog key (task resolved before timeout)
        watchdog_key = f"{WATCHDOG_PREFIX}{payload.task_id}"
        await self.redis.delete(watchdog_key)

        # Fire webhook if this was the last task in the batch
        await self._maybe_fire_callback(task.batch_id, db)

        return True

    # ------------------------------------------------------------------
    # Batch completion webhook
    # ------------------------------------------------------------------

    async def _maybe_fire_callback(self, batch_id: UUID, db: AsyncSession):
        """If all tasks in the batch are complete, POST to the callback URL."""
        from infrastructure.models import BatchModel
        result = await db.execute(
            select(BatchModel).where(BatchModel.batch_id == batch_id)
        )
        batch: BatchModel | None = result.scalar_one_or_none()
        if batch is None or not batch.callback_url:
            return

        # Count pending/in-progress tasks
        from sqlalchemy import func
        count_result = await db.execute(
            select(func.count(TaskModel.task_id)).where(
                TaskModel.batch_id == batch_id,
                TaskModel.status.in_([TaskStatus.PENDING.value, TaskStatus.EN_COURS.value]),
            )
        )
        remaining = count_result.scalar_one()
        if remaining > 0:
            return

        logger.info("Batch %s complete — firing callback to %s", batch_id, batch.callback_url)
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                await client.post(
                    batch.callback_url,
                    json={"batch_id": str(batch_id), "status": "COMPLETED"},
                )
        except Exception as exc:
            logger.error("Callback to %s failed: %s", batch.callback_url, exc)
