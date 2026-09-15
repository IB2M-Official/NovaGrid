"""
NovaGrid — Timeout Calculator
==============================
Implements the dynamic timeout strategy from the specification:

    timeout_seconds = estimated_seconds × multiplier

Multiplier per task type:
  TYPE_PING      → ×2  (network-bound, highly predictable)
  TYPE_SCRAPING  → ×2  (native HTTP) or ×4 (WebView JS, unpredictable)
  TYPE_MATH      → ×3  (CPU-bound, variable difficulty)

The calculated timeout doubles as the Redis watchdog TTL.  When the key
expires, the TimeoutRequeueLoop detects the silent device failure and
re-enqueues the task.

Spec note: The default rule is ×2; ×4 is applied automatically when
TYPE_SCRAPING tasks declare a render requirement (estimated_seconds > 30).
"""

from core.schemas import TaskType

# Default multiplier (specification: Timeout = Temps estimé * 2)
DEFAULT_MULTIPLIER: float = 2.0

# Per-type overrides
_MULTIPLIERS: dict[str, float] = {
    TaskType.TYPE_PING:     2.0,
    TaskType.TYPE_SCRAPING: 2.0,   # Elevated to 4.0 for heavy scrapes (see below)
    TaskType.TYPE_MATH:     3.0,
}

MAX_TIMEOUT_SECONDS: int = 600   # 10 min absolute ceiling
MIN_TIMEOUT_SECONDS: int = 20    # Never less than 20 s


def calculate_timeout(task_type: TaskType, estimated_seconds: int) -> int:
    """
    Return the hard timeout (in seconds) for a given task.

    Heavy scraping tasks (estimated > 30s) automatically receive the ×4
    multiplier described in the specification.

    Args:
        task_type:          The type of task being assigned.
        estimated_seconds:  Server-side estimate of execution time.

    Returns:
        Integer timeout clamped to [MIN_TIMEOUT_SECONDS, MAX_TIMEOUT_SECONDS].
    """
    multiplier = _MULTIPLIERS.get(task_type, DEFAULT_MULTIPLIER)

    # Escalate scraping multiplier for known-heavy tasks (×4 per spec)
    if task_type == TaskType.TYPE_SCRAPING and estimated_seconds > 30:
        multiplier = 4.0

    raw = int(estimated_seconds * multiplier)
    return max(MIN_TIMEOUT_SECONDS, min(raw, MAX_TIMEOUT_SECONDS))
