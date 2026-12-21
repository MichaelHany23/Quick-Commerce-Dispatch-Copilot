"""Typed asynchronous job routing for the DispatchIQ worker."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from dispatchiq_core.errors import DispatchIQError
from dispatchiq_core.models import PlanStatus
from dispatchiq_core.ports import JobRecord


class UnsupportedJobType(DispatchIQError):
    """Raised when a claimed job has no registered handler."""

    code = "unsupported_job_type"


@dataclass(frozen=True)
class JobOutcome:
    """Terminal outcome reported by a successfully executed job handler."""

    job_id: UUID
    status: PlanStatus
    result_plan_id: UUID | None = None


class JobHandler(Protocol):
    """Executes one claimed job and records its terminal state atomically."""

    def handle(self, job: JobRecord, *, worker_id: str) -> JobOutcome: ...


class RoutingJobHandler:
    """Route a claimed job to the handler registered for its job type."""

    def __init__(self, handlers: Mapping[str, JobHandler]) -> None:
        self._handlers = dict(handlers)

    def handle(self, job: JobRecord, *, worker_id: str) -> JobOutcome:
        handler = self._handlers.get(job.job_type)
        if handler is None:
            raise UnsupportedJobType(
                f"No handler is registered for job type '{job.job_type}'",
                details={"job_id": str(job.id), "job_type": job.job_type},
            )
        return handler.handle(job, worker_id=worker_id)


__all__ = [
    "JobHandler",
    "JobOutcome",
    "RoutingJobHandler",
    "UnsupportedJobType",
]
