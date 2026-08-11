"""
NovaGrid — Timeout Requeue Loop
=================================
Background asyncio coroutine that continuously scans Redis for expired
watchdog keys and re-enqueues the corresponding tasks.

How it works
─────────────
The dispatcher sets a Redis key `novagrid:watchdog:<task_id>` with a TTL
equal to the task's timeout.  When the TTL expires (device disconnected,
process killed, etc.) the key disappears from Redis.

This loop uses the Redis keyspace-notification channel  __keyevent@0__:expired
to be notified the instant a key expires.  On each notification:

  1. Parse the task_id from the key name.
  2. Load the task from PostgreSQL.
  3. If still EN_COURS, mark it ECHEC_TIMEOUT and increment retry_count.
  4. If retry_count < MAX_RETRIES, push the task_id back onto the queue.
     Otherwise mark it permanently failed.

Redis configuration required
─────────────────────────────
  Add to redis.conf (or set via CONFIG SET):
      notify-keyspace-events "Ex"   (Expired events for key-space)

If keyspace notifications are unavailable, the loop falls back to an
active polling strategy that scans the `novagrid:watchdog:*` namespace
every POLL_INTERVAL_SECONDS and cross-references them with the DB.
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
POLL_INTERVAL_SECONDS = 5  # Fallback polling interval


class TimeoutRequeueLoop:
    """
    Manages the full lifecycle of timeout detection and task requeuing.
    Instantiated once at application startup and runs as a background task.
    """

    def __init__(self, redis_pool: Redis):
        self.redis = redis_pool
        # Lazy-import to avoid circular deps — engine created separately
        from infrastructure.db import engine, async_session_factory
        self._engine = engine
        self._session_factory = async_session_factory

    async def run(self):
        """
        Entry point.  Attempts to use Redis keyspace notifications first;
        falls back to polling if they are not enabled.
        """
        logger.info("TimeoutRequeueLoop: starting — testing keyspace notifications…")
        try:
            await self._run_keyspace_listener()
        except Exception as exc:
            logger.warning(
                "Keyspace notifications unavailable (%s). Falling back to polling.", exc
            )
            await self._run_polling_fallback()

    # ------------------------------------------------------------------
    # Strategy A: Redis keyspace notification listener (preferred)
    # ------------------------------------------------------------------

    async def _run_keyspace_listener(self):
        """Subscribe to __keyevent@0__:expired and react to watchdog key expiry."""
        pubsub = self.redis.pubsub()
        await pubsub.subscribe("__keyevent@0__:expired")

        # Verify notifications are configured
        config = await self.redis.config_get("notify-keyspace-events")
        flags = config.get("notify-keyspace-events", "")
        if "E" not in flags or "x" not in flags.lower():
            await pubsub.unsubscribe()
            raise RuntimeError("Keyspace notifications not configured (need 'Ex' flags).")

        logger.info("TimeoutRequeueLoop: listening on keyspace expiry channel.")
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
        Poll Redis every POLL_INTERVAL_SECONDS.
        Because watchdog keys disappear on expiry, we track the EN_COURS
        tasks in PostgreSQL and check whether their watchdog keys still exist.
        """
        logger.info(
            "TimeoutRequeueLoop: polling every %ds for timed-out tasks.",
            POLL_INTERVAL_SECONDS,
        )
        while True:
            try:
                await self._poll_once()
            except asyncio.CancelledError:
                logger.info("TimeoutRequeueLoop: polling cancelled.")
                return
            except Exception as exc:
                logger.error("Polling error: %s", exc, exc_info=True)
            await asyncio.sleep(POLL_INTERVAL_SECONDS)

    async def _poll_once(self):
        """Single polling iteration: find all EN_COURS tasks missing their watchdog."""
        async with self._session_factory() as db:
            result = await db.execute(
                select(TaskModel).where(
                    TaskModel.status == TaskStatus.EN_COURS.value
                )
            )
            in_progress_tasks = result.scalars().all()

        for task in in_progress_tasks:
            watchdog_key = f"{WATCHDOG_PREFIX}{task.task_id}"
            exists = await self.redis.exists(watchdog_key)
            if not exists:
                logger.info(
                    "Watchdog missing for task %s — presumed timed out.", task.task_id
                )
                await self._handle_expired_task(str(task.task_id))

    # ------------------------------------------------------------------
    # Core: Handle an expired/missing watchdog
    # ------------------------------------------------------------------

    async def _handle_expired_task(self, task_id_str: str):
        """
        Mark the task as ECHEC_TIMEOUT and re-enqueue if retries remain.
        """
        try:
            task_id = UUID(task_id_str)
        except ValueError:
            logger.warning("Invalid UUID in expired key: %s", task_id_str)
            return

        async with self._session_factory() as db:
            result = await db.execute(
                select(TaskModel).where(TaskModel.task_id == task_id)
            )
            task: TaskModel | None = result.scalar_one_or_none()

            if task is None:
                return

            # Guard: only act on tasks that are still in-progress
            if task.status != TaskStatus.EN_COURS.value:
                return

            task.retry_count = (task.retry_count or 0) + 1
            task.last_timeout_at = datetime.now(timezone.utc)

            if task.retry_count < MAX_RETRIES:
                task.status = TaskStatus.PENDING.value
                task.assigned_device_id = None
                task.assigned_at = None
                await db.commit()

                # Push back to queue
                await self.redis.rpush(QUEUE_KEY, str(task_id))
                logger.warning(
                    "Task %s timed out (attempt %d/%d) — re-enqueued.",
                    task_id,
                    task.retry_count,
                    MAX_RETRIES,
                )
            else:
                task.status = TaskStatus.ECHEC_TIMEOUT.value
                await db.commit()
                logger.error(
                    "Task %s permanently failed after %d timeout(s).",
                    task_id,
                    task.retry_count,
                )
