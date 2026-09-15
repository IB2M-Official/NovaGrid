"""
NovaGrid — Pydantic Schemas (Enterprise Specification)
======================================================
Updated with new task types:
  • TYPE_PING
  • TYPE_SCRAPING
  • TYPE_MATH
  • TYPE_ML_INFERENCE
  • TYPE_IMAGE_PROCESS
  • TYPE_NETWORK_MAP
"""

from __future__ import annotations

import enum
from typing import Any, Dict, List, Optional
from uuid import UUID

from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Enumerations
# ---------------------------------------------------------------------------

class TaskType(str, enum.Enum):
    TYPE_PING          = "TYPE_PING"
    TYPE_SCRAPING      = "TYPE_SCRAPING"
    TYPE_MATH          = "TYPE_MATH"
    TYPE_ML_INFERENCE  = "TYPE_ML_INFERENCE"
    TYPE_IMAGE_PROCESS = "TYPE_IMAGE_PROCESS"
    TYPE_NETWORK_MAP   = "TYPE_NETWORK_MAP"


class TaskStatus(str, enum.Enum):
    PENDING          = "PENDING"
    EN_COURS         = "EN_COURS"
    COMPLETED        = "COMPLETED"
    ECHEC_TIMEOUT    = "ECHEC_TIMEOUT"
    ECHEC_ERREUR     = "ECHEC_ERREUR"


# ---------------------------------------------------------------------------
# Task Payload Polymorphic Model
# ---------------------------------------------------------------------------

class TaskPayload(BaseModel):
    # ── TYPE_PING / TYPE_SCRAPING
    target_url: Optional[str] = Field(None, description="URL to ping or scrape.")
    repeat_count: Optional[int] = Field(None, ge=1, le=500, description="Repetitions for ping.")

    # ── TYPE_MATH
    algorithm: Optional[str] = Field(None, description="Hash or math algorithm (e.g. SHA-256).")
    input_data: Optional[str] = Field(None, description="Input seed string.")
    target_prefix: Optional[str] = Field(None, description="Prefix to match for hash PoW.")
    iterations: Optional[int] = Field(None, ge=1, description="Iteration ceiling.")

    # ── TYPE_ML_INFERENCE
    vector_a: Optional[List[float]] = Field(None, description="Embedding vector A.")
    vector_b: Optional[List[float]] = Field(None, description="Embedding vector B.")

    # ── TYPE_IMAGE_PROCESS
    image_base64: Optional[str] = Field(None, description="Base64-encoded image input.")

    # ── TYPE_NETWORK_MAP
    target_hosts: Optional[List[str]] = Field(None, description="List of domain names or IPs.")


# ---------------------------------------------------------------------------
# Task Response  (server → SDK)
# ---------------------------------------------------------------------------

class TaskResponse(BaseModel):
    task_id: UUID
    task_type: TaskType
    payload: TaskPayload
    timeout_seconds: int = Field(..., description="Hard execution deadline calculated dynamically.")
    estimated_seconds: int = Field(..., description="Server nominal execution time estimate.")


# ---------------------------------------------------------------------------
# B2B: Workload Submission  (POST /tasks/submit)
# ---------------------------------------------------------------------------

class WorkloadItem(BaseModel):
    task_type: TaskType
    payload: TaskPayload
    estimated_seconds: int = Field(30, ge=1)
    priority: int = Field(5, ge=1, le=10)


class WorkloadSubmitPayload(BaseModel):
    client_id: str = Field(..., description="Authenticated B2B client identifier.")
    workload_name: str = Field(..., description="Workload batch descriptor.")
    items: List[WorkloadItem] = Field(..., min_length=1)
    callback_url: Optional[str] = Field(None, description="Webhook URL triggered upon batch completion.")


class WorkloadSubmitResponse(BaseModel):
    batch_id: UUID
    task_count: int
    task_ids: List[str]
    estimated_completion_seconds: int
    message: str = "Workload accepted and enqueued."


# ---------------------------------------------------------------------------
# SDK: Worker Claim & Submission
# ---------------------------------------------------------------------------

class WorkerClaimPayload(BaseModel):
    device_id: str
    sdk_version: str = "1.5.0"
    battery_level: int = Field(..., ge=0, le=100)
    is_charging: bool


class WorkerSubmitResultPayload(BaseModel):
    task_id: UUID
    device_id: str
    success: bool
    result: Optional[Dict[str, Any]] = None
    error_message: Optional[str] = None
    execution_time_ms: int = Field(..., ge=0)
