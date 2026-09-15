"""
NovaGrid — Pydantic Schemas (Enterprise Specification)
======================================================
Data contracts between the Android SDK, B2B enterprise clients, and the API gateway.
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
    PENDING        = "PENDING"
    PROCESSING     = "PROCESSING"
    COMPLETED      = "COMPLETED"
    FAILED_TIMEOUT = "FAILED_TIMEOUT"
    FAILED_ERROR   = "FAILED_ERROR"


# ---------------------------------------------------------------------------
# Task Payload Polymorphic Model
# ---------------------------------------------------------------------------

class TaskPayload(BaseModel):
    # ── TYPE_PING / TYPE_SCRAPING
    target_url: Optional[str] = Field(None, description="Target endpoint URL to ping or scrape.")
    repeat_count: Optional[int] = Field(None, ge=1, le=500, description="Repetition count for HTTP ping requests.")

    # ── TYPE_MATH
    algorithm: Optional[str] = Field(None, description="Cryptographic hashing or mathematical algorithm (e.g., SHA-256).")
    input_data: Optional[str] = Field(None, description="Seed input string for computation.")
    target_prefix: Optional[str] = Field(None, description="Target leading character pattern for proof-of-work.")
    iterations: Optional[int] = Field(None, ge=1, description="Upper bound for computation iterations.")

    # ── TYPE_ML_INFERENCE
    vector_a: Optional[List[float]] = Field(None, description="Embedding vector A for cosine similarity or inference.")
    vector_b: Optional[List[float]] = Field(None, description="Embedding vector B for cosine similarity or inference.")

    # ── TYPE_IMAGE_PROCESS
    image_base64: Optional[str] = Field(None, description="Base64-encoded raw image input bytes.")

    # ── TYPE_NETWORK_MAP
    target_hosts: Optional[List[str]] = Field(None, description="List of target domains or IP addresses for network diagnostics.")


# ---------------------------------------------------------------------------
# Task Response  (server → SDK)
# ---------------------------------------------------------------------------

class TaskResponse(BaseModel):
    task_id: UUID = Field(..., description="Unique task identifier.")
    task_type: TaskType = Field(..., description="Classification type of computational workload.")
    payload: TaskPayload = Field(..., description="Parameter payload tailored to task_type.")
    timeout_seconds: int = Field(..., description="Dynamic hard execution deadline.")
    estimated_seconds: int = Field(..., description="Nominal estimated execution time.")


# ---------------------------------------------------------------------------
# B2B: Workload Submission  (POST /tasks/submit)
# ---------------------------------------------------------------------------

class WorkloadItem(BaseModel):
    task_type: TaskType = Field(..., description="Task classification category.")
    payload: TaskPayload = Field(..., description="Execution payload.")
    estimated_seconds: int = Field(30, ge=1, description="Estimated nominal compute duration.")
    priority: int = Field(5, ge=1, le=10, description="Queue scheduling priority (1=highest, 10=lowest).")


class WorkloadSubmitPayload(BaseModel):
    client_id: str = Field(..., description="Authenticated B2B client identifier.")
    workload_name: str = Field(..., description="Descriptive identifier for this batch workload.")
    items: List[WorkloadItem] = Field(..., min_length=1, description="Collection of tasks to enqueue.")
    callback_url: Optional[str] = Field(None, description="Webhook endpoint triggered upon batch completion.")


class WorkloadSubmitResponse(BaseModel):
    batch_id: UUID = Field(..., description="Unique batch workload identifier.")
    task_count: int = Field(..., description="Total micro-tasks successfully enqueued.")
    task_ids: List[str] = Field(..., description="Array of generated task UUIDs.")
    estimated_completion_seconds: int = Field(..., description="Aggregated fleet completion estimate.")
    message: str = "Workload accepted and enqueued."


# ---------------------------------------------------------------------------
# SDK: Worker Claim & Submission
# ---------------------------------------------------------------------------

class WorkerClaimPayload(BaseModel):
    device_id: str = Field(..., description="Hardware-derived worker node identifier.")
    sdk_version: str = Field("1.5.0", description="Installed NovaGrid SDK version.")
    battery_level: int = Field(..., ge=0, le=100, description="Current battery percentage.")
    is_charging: bool = Field(..., description="Whether device is currently connected to external power.")


class WorkerSubmitResultPayload(BaseModel):
    task_id: UUID = Field(..., description="Task UUID corresponding to submitted result.")
    device_id: str = Field(..., description="Hardware-derived worker node identifier.")
    success: bool = Field(..., description="True if computation completed without runtime error.")
    result: Optional[Dict[str, Any]] = Field(None, description="Output dictionary payload.")
    error_message: Optional[str] = Field(None, description="Descriptive error code or message if execution failed.")
    execution_time_ms: int = Field(..., ge=0, description="Wall-clock execution time measured on device in milliseconds.")
