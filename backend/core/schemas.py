"""
NovaGrid — Pydantic Schemas (Request / Response models)
========================================================
All data contracts between the SDK, the B2B clients, and the API layer.
"""

from __future__ import annotations

import enum
from typing import Any, Dict, List, Optional
from uuid import UUID

from pydantic import BaseModel, Field, HttpUrl


# ---------------------------------------------------------------------------
# Enumerations
# ---------------------------------------------------------------------------

class TaskType(str, enum.Enum):
    PING_STRESS     = "PING_STRESS"
    SCRAPE_LIGHT    = "SCRAPE_LIGHT"
    SCRAPE_HEAVY    = "SCRAPE_HEAVY"
    MATH_HASH       = "MATH_HASH"
    MATH_MONTECARLO = "MATH_MONTECARLO"


class TaskStatus(str, enum.Enum):
    PENDING          = "PENDING"
    EN_COURS         = "EN_COURS"
    COMPLETED        = "COMPLETED"
    ECHEC_TIMEOUT    = "ECHEC_TIMEOUT"
    ECHEC_ERREUR     = "ECHEC_ERREUR"


# ---------------------------------------------------------------------------
# SDK ↔ Server
# ---------------------------------------------------------------------------

class TaskRequestPayload(BaseModel):
    """Sent by the Android SDK to request a new task."""
    device_id: str = Field(..., description="Unique hardware-derived device identifier.")
    sdk_version: str = Field("1.0.0", description="SDK version string.")
    battery_level: int = Field(..., ge=0, le=100, description="Current battery % (0–100).")
    is_charging: bool = Field(..., description="True if the device is currently charging.")
    network_type: str = Field("WIFI", description="Active network type (must be WIFI).")


class TaskPayload(BaseModel):
    """Task definition sent from the server to the SDK."""
    # --- Ping / Stress Test ---
    target_url: Optional[HttpUrl] = None
    repeat_count: Optional[int] = Field(None, ge=1, le=1000)

    # --- Scraping ---
    css_selector: Optional[str] = None
    capture_screenshot: Optional[bool] = False

    # --- Math / Hash ---
    algorithm: Optional[str] = None          # e.g. "SHA-256"
    input_data: Optional[str] = None
    target_prefix: Optional[str] = None      # For brute-force: find hash starting with X
    iterations: Optional[int] = None         # Monte-Carlo iterations


class TaskResponse(BaseModel):
    """Task assignment returned to the Android SDK."""
    task_id: UUID
    task_type: TaskType
    payload: TaskPayload
    timeout_seconds: int = Field(..., description="Hard deadline the SDK must respect.")
    estimated_seconds: int = Field(..., description="Server-estimated execution time.")


class TaskSubmitPayload(BaseModel):
    """Result submitted by the Android SDK after task completion."""
    task_id: UUID
    device_id: str
    success: bool
    result: Optional[Dict[str, Any]] = None
    error_message: Optional[str] = None
    execution_time_ms: int = Field(..., ge=0, description="Wall-clock time on device (ms).")


# ---------------------------------------------------------------------------
# B2B Workload Ingestion
# ---------------------------------------------------------------------------

class WorkloadItem(BaseModel):
    """A single unit of work within a B2B workload submission."""
    task_type: TaskType
    payload: TaskPayload
    estimated_seconds: int = Field(30, ge=1)
    priority: int = Field(5, ge=1, le=10, description="1 = highest, 10 = lowest.")


class WorkloadDispatchPayload(BaseModel):
    """Submitted by a B2B client to queue a batch workload."""
    client_id: str
    workload_name: str
    items: List[WorkloadItem] = Field(..., min_length=1)
    callback_url: Optional[HttpUrl] = Field(
        None,
        description="Webhook URL called when all tasks in this batch are completed.",
    )


class WorkloadDispatchResponse(BaseModel):
    """Returned to the B2B client after workload ingestion."""
    batch_id: UUID
    task_count: int
    estimated_completion_seconds: int
    message: str = "Workload accepted and enqueued."
