"""
NovaGrid — SQLAlchemy Models (PostgreSQL)
==========================================
Defines the ORM layer for tasks, batches, and persistence.
"""

from __future__ import annotations

import enum
from datetime import datetime
from typing import Any, Dict, Optional
from uuid import UUID

from sqlalchemy import (
    JSON,
    BigInteger,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from infrastructure.db import Base


class TaskStatus(str, enum.Enum):
    PENDING       = "PENDING"
    PROCESSING    = "PROCESSING"
    COMPLETED     = "COMPLETED"
    FAILED_TIMEOUT = "FAILED_TIMEOUT"
    FAILED_ERROR  = "FAILED_ERROR"


class BatchModel(Base):
    """Represents a B2B client's workload batch."""
    __tablename__ = "batches"

    batch_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True
    )
    client_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    workload_name: Mapped[str] = mapped_column(String(256), nullable=False)
    total_tasks: Mapped[int] = mapped_column(Integer, default=0)
    callback_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    tasks: Mapped[list["TaskModel"]] = relationship("TaskModel", back_populates="batch")


class TaskModel(Base):
    """Represents a single micro-task within a batch."""
    __tablename__ = "tasks"

    task_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), primary_key=True
    )
    batch_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("batches.batch_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    # Task definition
    task_type: Mapped[str] = mapped_column(String(32), nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    estimated_seconds: Mapped[int] = mapped_column(Integer, default=30)
    timeout_seconds: Mapped[int] = mapped_column(Integer, default=60)
    priority: Mapped[int] = mapped_column(Integer, default=5)

    # Execution state
    status: Mapped[str] = mapped_column(
        String(32),
        default=TaskStatus.PENDING.value,
        nullable=False,
        index=True,
    )
    assigned_device_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    assigned_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_timeout_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    # Result
    result_payload: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    execution_time_ms: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)

    # Reliability & consensus
    retry_count: Mapped[int] = mapped_column(Integer, default=0)

    # Timestamps
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    batch: Mapped["BatchModel"] = relationship("BatchModel", back_populates="tasks")
