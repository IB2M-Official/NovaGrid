"""
NovaGrid — Timeout Requeue Loop
=================================
Background asyncio coroutine continuously monitoring Redis for expired watchdog
keys and safely re-enqueuing abandoned tasks.

Operational Lifecycle:
  1. Watchdog key expiration detected via Redis Keyspace Notifications
     channel (__keyevent@0__:expired).
  2. Fallback polling checks orphaned tasks in PROCESSING state if keyspace
     events are unavailable.
  3. Transitions task to FAILED_TIMEOUT, increments retry count, and re-enqueues
     to novagrid:queue if retries remain under MAX_RETRIES.
"""

import asyncio
import logging
from datetime import datetime, timezone
from uuid import UUID

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from sqlalchemy import select

from core.schemas import TaskStatus
from infrastructure.models import TaskModel

logger = logging.getLogger("novagrid.requeue_loop")

QUEUE_KEY = "novagrid:queue"
WATCHDOG_PREFIX = "novagrid:watchdog:"
MAX_RETRIES = 3
POLL_INTERVAL_SECONDS = 5  # Fallback polling period


class TimeoutRequeueLoop:
    """
    Manages timeout detection and automated task requeuing.
    Instantiated at application startup as an asyncio background task.
    """

    def __init__(self, redis_pool: Redis):
        self.redis = redis_pool
        from infrastructure.db import engine, async_session_factory
        self._engine = engine
        self._session_factory = async_session_factory

    async def run(self):
        """
        Main execution loop. Subscribes to keyspace notifications first;
        falls back to periodic polling if notification flags are absent.
        """
        logger.info("TimeoutRequeueLoop: starting — verifying keyspace notification support…")
        try:
            await self._run_keyspace_listener()
        except Exception as exc:
            logger.warning(
                "Keyspace notifications unavailable (%s). Falling back to active polling.", exc
            )
            await self._run_polling_fallback()

    # ------------------------------------------------------------------
    # Strategy A: Redis keyspace notification listener
    # ------------------------------------------------------------------

    async def _run_keyspace_listener(self):
        """Subscribes to __keyevent@0__:expired and handles watchdog expirations."""
        pubsub = self.redis.pubsub()
        await pubsub.subscribe("__keyevent@0__:expired")

        config = await self.redis.config_get("notify-keyspace-events")
        flags = config.get("notify-keyspace-events", "")
        if "E" not in flags or "x" not in flags.lower():
            await pubsub.unsubscribe()
            raise RuntimeError("Keyspace notifications not configured on Redis (requires 'Ex' flags).")

        logger.info("TimeoutRequeueLoop: successfully listening on keyspace expiry channel.")
        async for message in pubsub.listen():
            if message["type"] != "message":
                continue
            expired_key: str = (
                message["data"].decode()
                if isinstance(message["data"], bytes)
                else message["data"]
            )
            if not expired_key.startswith(WATCHDOG_PREFIX):
                continue
            task_id_str = expired_key[len(WATCHDOG_PREFIX):]
            asyncio.create_task(
                self._handle_expired_task(task_id_str),
                name=f"requeue-{task_id_str}",
            )

    # ------------------------------------------------------------------
    # Strategy B: Active polling fallback
    # ------------------------------------------------------------------

    async def _run_polling_fallback(self):
        """
        Scans tasks in PROCESSING status every POLL_INTERVAL_SECONDS.
        If the corresponding watchdog key has expired, the task is considered abandoned.
        """
        logger.info(
            "TimeoutRequeueLoop: actively polling every %ds for orphaned tasks.",
            POLL_INTERVAL_SECONDS,
        )
        while True:
            try:
                await self._poll_once()
            except asyncio.CancelledError:
                logger.info("TimeoutRequeueLoop: polling task cancelled.")
                return
            except Exception as exc:
                logger.error("Polling iteration error: %s", exc, exc_info=True)
            await asyncio.sleep(POLL_INTERVAL_SECONDS)

    async def _poll_once(self):
        """Single polling cycle: identifies PROCESSING tasks missing their watchdog key."""
        async with self._session_factory() as db:
            result = await db.execute(
                select(TaskModel).where(
                    TaskModel.status == TaskStatus.PROCESSING.value
                )
            )
            in_progress_tasks = result.scalars().all()

        for task in in_progress_tasks:
            watchdog_key = f"{WATCHDOG_PREFIX}{task.task_id}"
            exists = await self.redis.exists(watchdog_key)
            if not exists:
                logger.info(
                    "Watchdog expired for task %s — initiating timeout recovery.", task.task_id
                )
                await self._handle_expired_task(str(task.task_id))

    # ------------------------------------------------------------------
    # Core: Timeout Recovery & Requeue Logic
    # ------------------------------------------------------------------

    async def _handle_expired_task(self, task_id_str: str):
        """Transitions expired task to FAILED_TIMEOUT and re-enqueues if retry budget remains."""
        try:
            task_id = UUID(task_id_str)
        except ValueError:
            logger.warning("Invalid UUID found in expired key: %s", task_id_str)
            return

        async with self._session_factory() as db:
            result = await db.execute(
                select(TaskModel).where(TaskModel.task_id == task_id)
            )
            task: TaskModel | None = result.scalar_one_or_none()

            if task is None:
                return

            if task.status != TaskStatus.PROCESSING.value:
                return

            task.retry_count = (task.retry_count or 0) + 1
            task.last_timeout_at = datetime.now(timezone.utc)

            if task.retry_count < MAX_RETRIES:
                task.status = TaskStatus.PENDING.value
                task.assigned_device_id = None
                task.assigned_at = None
                await db.commit()

                await self.redis.rpush(QUEUE_KEY, str(task_id))
                logger.warning(
                    "Task %s timed out (attempt %d/%d) — successfully re-enqueued.",
                    task_id,
                    task.retry_count,
                    MAX_RETRIES,
                )
            else:
                task.status = TaskStatus.FAILED_TIMEOUT.value
                await db.commit()
                logger.error(
                    "Task %s permanently failed after %d timeout recovery attempts.",
                    task_id,
                    task.retry_count,
                )
