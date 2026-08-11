"""
NovaGrid — Timeout Calculator
==============================
Implements the dynamic timeout strategy defined in the specification:

    Timeout = estimated_seconds × multiplier

where the multiplier scales with task complexity:

  • PING_STRESS          → ×2   (network-bound, predictable)
  • SCRAPE_LIGHT         → ×2   (fast HTTP + DOM parse)
  • SCRAPE_HEAVY         → ×4   (WebView JS execution, unpredictable)
  • MATH_HASH            → ×3   (CPU-bound, variable difficulty)
  • MATH_MONTECARLO      → ×2   (deterministic iteration count)

The calculated timeout is also the Redis key TTL used by the requeue loop
to detect silent failures (device disconnected, killed by OS, etc.).
"""

from core.schemas import TaskType

# ---------------------------------------------------------------------------
# Complexity multipliers per task type
# ---------------------------------------------------------------------------
_TIMEOUT_MULTIPLIERS: dict[str, float] = {
    TaskType.PING_STRESS:     2.0,
    TaskType.SCRAPE_LIGHT:    2.0,
    TaskType.SCRAPE_HEAVY:    4.0,
    TaskType.MATH_HASH:       3.0,
    TaskType.MATH_MONTECARLO: 2.0,
}

# Absolute safety ceiling (seconds) — prevents TTL abuse on huge batches.
MAX_TIMEOUT_SECONDS: int = 600  # 10 minutes

# Minimum sensible timeout regardless of estimated time.
MIN_TIMEOUT_SECONDS: int = 20


def calculate_timeout(task_type: TaskType, estimated_seconds: int) -> int:
    """
    Return the hard timeout (in seconds) for a task.

    Args:
        task_type:          The type of task being assigned.
        estimated_seconds:  Server-side estimate of task duration.

    Returns:
        Integer timeout in seconds, clamped between MIN and MAX.
    """
    multiplier = _TIMEOUT_MULTIPLIERS.get(task_type, 2.0)
    raw_timeout = int(estimated_seconds * multiplier)
    return max(MIN_TIMEOUT_SECONDS, min(raw_timeout, MAX_TIMEOUT_SECONDS))
