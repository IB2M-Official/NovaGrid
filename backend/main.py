"""
NovaGrid Compute — Backend Entry Point
=======================================
FastAPI application with:
  • Async task dispatching via Redis queue
  • PostgreSQL persistence via SQLAlchemy async
  • Dynamic timeout calculation (estimated × 2)
  • Self-healing background requeue loop for timed-out tasks

Endpoints
─────────
  POST /api/v1/tasks/submit        — B2B: submit a workload, enqueue in Redis
  GET  /api/v1/workers/get-task    — SDK: claim the next available task
  POST /api/v1/workers/submit-result — SDK: deliver a completed result

Architecture
────────────
  B2B Client ──► /tasks/submit ──► PostgreSQL + Redis queue
  Android SDK ─► /workers/get-task ◄── Redis (LPOP)
  Android SDK ──► /workers/submit-result ──► PostgreSQL  
  Background ─── Requeue loop (timeout watchdog via Redis TTL)
"""

import asyncio
import logging
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from api.router import api_router
from core.requeue_loop import TimeoutRequeueLoop
from infrastructure.db import engine, Base
from infrastructure.redis_client import get_redis_pool

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
)
logger = logging.getLogger("novagrid.main")


# ---------------------------------------------------------------------------
# Lifespan: startup / shutdown
# ---------------------------------------------------------------------------
@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Startup sequence:
      1. Create all PostgreSQL tables (idempotent).
      2. Verify Redis connectivity with a PING.
      3. Launch the background timeout-requeue loop as an asyncio Task.

    Shutdown sequence:
      1. Cancel the requeue loop gracefully.
      2. Close the Redis pool and SQLAlchemy engine.
    """
    logger.info("🚀  NovaGrid backend starting up…")

    # ── 1. PostgreSQL schema
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    logger.info("✅  PostgreSQL schema ready.")

    # ── 2. Redis
    redis = await get_redis_pool()
    await redis.ping()
    logger.info("✅  Redis connection verified.")

    # ── 3. Background requeue loop
    requeue_loop = TimeoutRequeueLoop(redis_pool=redis)
    loop_task = asyncio.create_task(
        requeue_loop.run(), name="timeout-requeue-loop"
    )
    logger.info("✅  Timeout-requeue loop started.")

    # Store shared state on app for dependency injection
    app.state.redis = redis
    app.state.requeue_task = loop_task

    yield  # ◄─ Application is live and serving requests

    # ── Shutdown
    logger.info("🛑  NovaGrid backend shutting down…")
    loop_task.cancel()
    try:
        await loop_task
    except asyncio.CancelledError:
        logger.info("Requeue loop cancelled cleanly.")

    await redis.aclose()
    await engine.dispose()
    logger.info("✅  All resources released.")


# ---------------------------------------------------------------------------
# Application factory
# ---------------------------------------------------------------------------
def create_app() -> FastAPI:
    app = FastAPI(
        title="NovaGrid Compute API",
        description=(
            "Distributed compute infrastructure powered by opt-in Android devices. "
            "Supports web scraping, stress testing, and mathematical computation workloads.\n\n"
            "**B2B endpoint:** `POST /api/v1/tasks/submit`\n"
            "**SDK endpoints:** `GET /api/v1/workers/get-task` · "
            "`POST /api/v1/workers/submit-result`"
        ),
        version="1.0.0",
        docs_url="/docs",
        redoc_url="/redoc",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],          # Tighten in production
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(api_router, prefix="/api/v1")

    @app.get("/health", tags=["Health"])
    async def health_check():
        """Liveness probe for load balancers and Docker health checks."""
        return JSONResponse({"status": "ok", "service": "novagrid-backend"})

    return app


app = create_app()


# ---------------------------------------------------------------------------
# Development entry point
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=8000,
        reload=True,
        log_level="info",
    )
