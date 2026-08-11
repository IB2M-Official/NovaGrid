"""
NovaGrid Compute — Backend Entry Point
=======================================
FastAPI application with async task dispatching, Redis-backed task queue,
PostgreSQL persistence, and an automated timeout-requeue background loop.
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
    Startup:
      • Create PostgreSQL tables (idempotent via CREATE IF NOT EXISTS).
      • Verify Redis connectivity.
      • Launch the background timeout-requeue loop.
    Shutdown:
      • Cancel the requeue loop gracefully.
      • Close Redis pool.
    """
    logger.info("🚀 NovaGrid backend starting up…")

    # 1. Initialise PostgreSQL schema
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    logger.info("✅ PostgreSQL schema ready.")

    # 2. Verify Redis
    redis = await get_redis_pool()
    await redis.ping()
    logger.info("✅ Redis connection verified.")

    # 3. Start background requeue loop
    requeue_loop = TimeoutRequeueLoop(redis_pool=redis)
    loop_task = asyncio.create_task(requeue_loop.run(), name="timeout-requeue-loop")
    logger.info("✅ Timeout-requeue loop started.")

    app.state.redis = redis
    app.state.requeue_task = loop_task

    yield  # ← Application is now serving requests

    # Shutdown
    logger.info("🛑 NovaGrid backend shutting down…")
    loop_task.cancel()
    try:
        await loop_task
    except asyncio.CancelledError:
        logger.info("Requeue loop cancelled cleanly.")
    await redis.aclose()
    await engine.dispose()
    logger.info("✅ Resources released.")


# ---------------------------------------------------------------------------
# Application factory
# ---------------------------------------------------------------------------
def create_app() -> FastAPI:
    app = FastAPI(
        title="NovaGrid Compute API",
        description=(
            "Distributed compute infrastructure powered by opt-in Android devices. "
            "Supports web scraping, stress testing, and mathematical computation workloads."
        ),
        version="1.0.0",
        docs_url="/docs",
        redoc_url="/redoc",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],          # Tighten for production
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(api_router, prefix="/api/v1")

    @app.get("/health", tags=["Health"])
    async def health_check():
        """Quick liveness probe."""
        return JSONResponse({"status": "ok", "service": "novagrid-backend"})

    return app


app = create_app()


# ---------------------------------------------------------------------------
# Dev entry point
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=8000,
        reload=True,
        log_level="info",
    )
