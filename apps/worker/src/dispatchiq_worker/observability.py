"""Structured correlation logging and low-cardinality worker/solver metrics (R01)."""

from __future__ import annotations

import json
import logging
import threading
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any


class WorkerMetrics:
    """Thread-safe low-cardinality counters for worker job and solver execution."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[tuple[str, str], int] = defaultdict(int)
        self._solver_duration_ms_sum: dict[str, int] = defaultdict(int)
        self._solver_runs: dict[str, int] = defaultdict(int)

    def record_job(self, *, job_type: str, status: str) -> None:
        with self._lock:
            self._jobs[(job_type, status)] += 1

    def record_solver_run(self, *, solver_name: str, duration_ms: int) -> None:
        with self._lock:
            self._solver_runs[solver_name] += 1
            self._solver_duration_ms_sum[solver_name] += max(0, duration_ms)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "jobs": {f"{jt}:{st}": count for (jt, st), count in sorted(self._jobs.items())},
                "solver_runs": dict(sorted(self._solver_runs.items())),
                "solver_duration_ms_sum": dict(sorted(self._solver_duration_ms_sum.items())),
            }


def log_worker_event(
    logger: logging.Logger,
    *,
    event: str,
    job_id: str | None = None,
    correlation_id: str | None = None,
    status: str | None = None,
    duration_ms: int | None = None,
) -> str:
    """Emit a structured, low-cardinality JSON log line for worker/solver tracing."""
    payload: dict[str, Any] = {
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "component": "dispatchiq_worker",
        "event": event,
    }
    if job_id is not None:
        payload["job_id"] = job_id
    if correlation_id is not None:
        payload["correlation_id"] = correlation_id
    if status is not None:
        payload["status"] = status
    if duration_ms is not None:
        payload["duration_ms"] = duration_ms
    serialized = json.dumps(payload, sort_keys=True)
    logger.info(serialized)
    return serialized


WORKER_METRICS = WorkerMetrics()

__all__ = ["WORKER_METRICS", "WorkerMetrics", "log_worker_event"]
