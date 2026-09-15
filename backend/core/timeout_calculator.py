"""
NovaGrid — Timeout Calculator
==============================
Implements the dynamic timeout model from the architecture specification:

    timeout_seconds = estimated_seconds × multiplier

Multiplier per task type:
  TYPE_PING          → ×2.0 (network-bound, highly predictable)
  TYPE_SCRAPING      → ×2.0 (light HTTP) or ×4.0 (heavy JS execution)
  TYPE_MATH          → ×3.0 (CPU-bound, variable complexity)
  TYPE_ML_INFERENCE  → ×4.0 (memory and compute intensive)
  TYPE_IMAGE_PROCESS → ×4.0 (bitmap memory and compression intensive)
  TYPE_NETWORK_MAP   → ×2.0 (I/O bound socket operations)

The calculated timeout serves as the Redis watchdog TTL. Upon key expiry,
the TimeoutRequeueLoop automatically flags the task and restores it to the queue.
"""

from core.schemas import TaskType

DEFAULT_MULTIPLIER: float = 2.0

_MULTIPLIERS: dict[str, float] = {
    TaskType.TYPE_PING:          2.0,
    TaskType.TYPE_SCRAPING:      2.0,
    TaskType.TYPE_MATH:          3.0,
    TaskType.TYPE_ML_INFERENCE:  4.0,
    TaskType.TYPE_IMAGE_PROCESS: 4.0,
    TaskType.TYPE_NETWORK_MAP:   2.0,
}

MAX_TIMEOUT_SECONDS: int = 600   # 10 min ceiling
MIN_TIMEOUT_SECONDS: int = 20    # Minimum threshold


def calculate_timeout(task_type: TaskType, estimated_seconds: int) -> int:
    """
    Computes hard timeout in seconds for a designated micro-task.

    Args:
        task_type: Classification of computational workload.
        estimated_seconds: Nominal duration estimated by orchestrator.

    Returns:
        Integer timeout clamped to [MIN_TIMEOUT_SECONDS, MAX_TIMEOUT_SECONDS].
    """
    multiplier = _MULTIPLIERS.get(task_type, DEFAULT_MULTIPLIER)

    # Scale scraping multiplier for heavy render operations
    if task_type == TaskType.TYPE_SCRAPING and estimated_seconds > 30:
        multiplier = 4.0

    raw = int(estimated_seconds * multiplier)
    return max(MIN_TIMEOUT_SECONDS, min(raw, MAX_TIMEOUT_SECONDS))
