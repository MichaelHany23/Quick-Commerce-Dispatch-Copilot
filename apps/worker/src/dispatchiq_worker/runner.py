"""Worker claim/lease/heartbeat execution loop."""

from __future__ import annotations

import hashlib
import logging
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from types import TracebackType
from typing import Protocol
from uuid import UUID

from dispatchiq_core.errors import DispatchIQError, InvalidTransition, UnknownEntity
from dispatchiq_core.models import PlanStatus
from dispatchiq_core.ports import JobRecord, JobRepository
from sqlalchemy.exc import SQLAlchemyError

from dispatchiq_worker.handlers import JobHandler, JobOutcome

logger = logging.getLogger(__name__)

_MAX_WORKER_ID_LENGTH = 128
_TERMINAL_STATUSES = frozenset({PlanStatus.SUCCEEDED, PlanStatus.DEGRADED, PlanStatus.FAILED})


class WorkerUnitOfWork(Protocol):
    """Transactional boundary required by the worker runner."""

    @property
    def jobs(self) -> JobRepository: ...

    def __enter__(self) -> WorkerUnitOfWork: ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None: ...

    def commit(self) -> None: ...

    def rollback(self) -> None: ...


WorkerUnitOfWorkFactory = Callable[[], WorkerUnitOfWork]


def _bounded_worker_id(worker_id: str, slot: int) -> str:
    candidate = f"{worker_id}:{slot}"
    if len(candidate) <= _MAX_WORKER_ID_LENGTH:
        return candidate
    digest = hashlib.sha256(candidate.encode("utf-8")).hexdigest()
    return f"worker:{slot}:{digest}"


class _LeaseHeartbeat:
    """Extend a running job's lease in an independent transaction."""

    def __init__(
        self,
        *,
        unit_of_work_factory: WorkerUnitOfWorkFactory,
        job_id: UUID,
        worker_id: str,
        lease_seconds: int,
    ) -> None:
        self._unit_of_work_factory = unit_of_work_factory
        self._job_id = job_id
        self._worker_id = worker_id
        self._lease_seconds = lease_seconds
        self._interval_s = max(1.0, lease_seconds / 3.0)
        self._stop = threading.Event()
        self._lost = threading.Event()
        self._thread = threading.Thread(
            target=self._run,
            name=f"dispatchiq-heartbeat-{job_id}",
            daemon=True,
        )

    @property
    def lost(self) -> bool:
        return self._lost.is_set()

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=self._interval_s + 1.0)

    def _run(self) -> None:
        while not self._stop.wait(self._interval_s):
            try:
                with self._unit_of_work_factory() as uow:
                    alive = uow.jobs.heartbeat(
                        job_id=self._job_id,
                        worker_id=self._worker_id,
                        lease_seconds=self._lease_seconds,
                    )
            except SQLAlchemyError:
                logger.warning("job heartbeat failed for job_id=%s", self._job_id)
                continue
            except Exception:
                logger.exception("unexpected job heartbeat error for job_id=%s", self._job_id)
                continue
            if not alive:
                self._lost.set()
                return


class WorkerRunner:
    """Claim jobs atomically and execute them with a renewable lease."""

    def __init__(
        self,
        *,
        unit_of_work_factory: WorkerUnitOfWorkFactory,
        handler: JobHandler,
        worker_id: str,
        lease_seconds: int,
        poll_interval_s: int,
        max_concurrent_jobs: int = 1,
    ) -> None:
        if not worker_id or len(worker_id) > _MAX_WORKER_ID_LENGTH:
            raise ValueError("worker_id must contain 1 to 128 characters")
        if lease_seconds <= 0:
            raise ValueError("lease_seconds must be positive")
        if poll_interval_s <= 0:
            raise ValueError("poll_interval_s must be positive")
        if max_concurrent_jobs <= 0:
            raise ValueError("max_concurrent_jobs must be positive")
        self._unit_of_work_factory = unit_of_work_factory
        self._handler = handler
        self._worker_id = worker_id
        self._lease_seconds = lease_seconds
        self._poll_interval_s = poll_interval_s
        self._max_concurrent_jobs = max_concurrent_jobs
        self._stop_event = threading.Event()

    def run_once(self) -> bool:
        """Claim and execute at most one job; return True when work was found."""
        return self._run_once(self._worker_id)

    def run_forever(self, stop_event: threading.Event | None = None) -> None:
        """Poll until stopped, honoring the configured concurrency limit."""
        stop = stop_event if stop_event is not None else self._stop_event
        slots = self._max_concurrent_jobs
        if slots == 1:
            self._loop(self._worker_id, stop)
            return
        with ThreadPoolExecutor(max_workers=slots) as pool:
            futures = [
                pool.submit(self._loop, _bounded_worker_id(self._worker_id, slot), stop)
                for slot in range(slots)
            ]
            for future in futures:
                future.result()

    def stop(self) -> None:
        """Request a graceful shutdown after the current job finishes."""
        self._stop_event.set()

    def _loop(self, worker_id: str, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                processed = self._run_once(worker_id)
            except SQLAlchemyError:
                logger.exception("worker claim failed")
                stop.wait(self._poll_interval_s)
                continue
            if not processed:
                stop.wait(self._poll_interval_s)

    def _run_once(self, worker_id: str) -> bool:
        with self._unit_of_work_factory() as uow:
            job = uow.jobs.claim_next(
                worker_id=worker_id,
                lease_seconds=self._lease_seconds,
            )
        if job is None:
            return False
        self._execute(job, worker_id=worker_id)
        return True

    def _execute(self, job: JobRecord, *, worker_id: str) -> None:
        heartbeat = _LeaseHeartbeat(
            unit_of_work_factory=self._unit_of_work_factory,
            job_id=job.id,
            worker_id=worker_id,
            lease_seconds=self._lease_seconds,
        )
        heartbeat.start()
        try:
            outcome = self._handler.handle(job, worker_id=worker_id)
        except Exception as exc:
            heartbeat.stop()
            self._record_failure(job, worker_id=worker_id, exc=exc)
            return
        heartbeat.stop()
        self._verify_terminal(outcome, worker_id=worker_id)

    def _verify_terminal(self, outcome: JobOutcome, *, worker_id: str) -> None:
        with self._unit_of_work_factory() as uow:
            job = uow.jobs.get(outcome.job_id)
        if job is None:
            logger.error("completed job disappeared job_id=%s", outcome.job_id)
            return
        if job.status not in _TERMINAL_STATUSES:
            self._record_failure(
                job,
                worker_id=worker_id,
                exc=DispatchIQError(
                    "Job handler returned without completing the job",
                    code="job_handler_incomplete",
                    details={"job_id": str(job.id)},
                ),
            )
            return
        logger.info(
            "job finished job_id=%s status=%s result_plan_id=%s",
            job.id,
            job.status.value,
            job.result_plan_id,
        )

    def _record_failure(self, job: JobRecord, *, worker_id: str, exc: Exception) -> None:
        error_code, error_detail = _safe_failure(exc)
        logger.warning(
            "job failed job_id=%s error_code=%s",
            job.id,
            error_code,
        )
        try:
            with self._unit_of_work_factory() as uow:
                current = uow.jobs.get(job.id)
                if current is None or current.status in _TERMINAL_STATUSES:
                    return
                uow.jobs.complete(
                    job_id=job.id,
                    worker_id=worker_id,
                    status=PlanStatus.FAILED,
                    error_code=error_code,
                    error_detail=error_detail,
                )
        except (InvalidTransition, UnknownEntity, SQLAlchemyError):
            logger.warning("could not record job failure job_id=%s", job.id)


def _safe_failure(exc: Exception) -> tuple[str, str]:
    if isinstance(exc, DispatchIQError):
        code = exc.code if 1 <= len(exc.code) <= 64 else "job_error"
        detail = exc.message[:512] if exc.message else "Job execution failed."
        return code, detail
    if isinstance(exc, SQLAlchemyError):
        return "job_database_error", "A database operation failed while executing the job."
    return "job_handler_error", "The job handler failed unexpectedly."


__all__ = ["WorkerRunner", "WorkerUnitOfWork", "WorkerUnitOfWorkFactory"]
