"""
NovaGrid — Redis Client
========================
Manages the async Redis connection pool used by the Dispatcher and
the TimeoutRequeueLoop.
"""

import os
from functools import lru_cache

from redis.asyncio import Redis, ConnectionPool

REDIS_URL: str = os.environ.get("REDIS_URL", "redis://localhost:6379/0")

_pool: Redis | None = None


async def get_redis_pool() -> Redis:
    """
    Returns a singleton Redis connection pool.
    Called once at startup; all components share the same pool.
    """
    global _pool
    if _pool is None:
        _pool = Redis.from_url(
            REDIS_URL,
            decode_responses=False,   # Keep bytes for key parsing
            max_connections=50,
        )
    return _pool
