"""Unit tests for worker job routing, claim/lease execution, and failure visibility."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from types import TracebackType
from uuid import UUID, uuid4

import pytest
from dispatchiq_core.errors import DispatchIQError, DomainValidationError
from dispatchiq_core.models import PlanStatus, TriggerType
from dispatchiq_core.ports import JobRecord
from dispatchiq_worker.handlers import (
    JobHandler,
    JobOutcome,
    RoutingJobHandler,
    UnsupportedJobType,
)
from dispatchiq_worker.runner import WorkerRunner

BASE_TIME = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
STORE_ID = UUID("00000000-0000-4000-8000-000000000101")


def _job(
    *,
    job_id: UUID | None = None,
    job_type: str = "replan",
    status: PlanStatus = PlanStatus.QUEUED,
    attempts: int = 0,
) -> JobRecord:
    return JobRecord(
        id=job_id or uuid4(),
        job_type=job_type,
        store_id=STORE_ID,
        status=status,
        idempotency_key=f"key-{uuid4().hex}",
        expected_plan_version=0,
        attempts=attempts,
        created_at=BASE_TIME,
        updated_at=BASE_TIME,
    )


class FakeWorkerJobRepository:
    def __init__(
        self,
        *,
        jobs: list[JobRecord] | None = None,
        clock: datetime = BASE_TIME,
    ) -> None:
        self.jobs: dict[UUID, JobRecord] = {job.id: job for job in (jobs or [])}
        self.lease_owner: dict[UUID, str] = {}
        self.clock = clock
        self.claim_calls: list[dict[str, object]] = []
        self.heartbeat_calls: list[dict[str, object]] = []
        self.complete_calls: list[dict[str, object]] = []

    def enqueue_replan(
        self,
        *,
        store_id: UUID,
        trigger: TriggerType,
        idempotency_key: str,
        expected_plan_version: int | None,
    ) -> tuple[JobRecord, bool]:
        raise NotImplementedError

    def claim_next(self, *, worker_id: str, lease_seconds: int) -> JobRecord | None:
        self.claim_calls.append({"worker_id": worker_id, "lease_seconds": lease_seconds})
        for job_id, job in self.jobs.items():
            if job.status == PlanStatus.QUEUED:
                claimed = job.model_copy(
                    update={
                        "status": PlanStatus.RUNNING,
                        "attempts": job.attempts + 1,
                        "updated_at": self.clock,
                    }
                )
                self.jobs[job_id] = claimed
                self.lease_owner[job_id] = worker_id
                return claimed
        return None

    def heartbeat(self, *, job_id: UUID, worker_id: str, lease_seconds: int) -> bool:
        self.heartbeat_calls.append(
            {"job_id": job_id, "worker_id": worker_id, "lease_seconds": lease_seconds}
        )
        job = self.jobs.get(job_id)
        return (
            job is not None
            and job.status == PlanStatus.RUNNING
            and self.lease_owner.get(job_id) == worker_id
        )

    def complete(
        self,
        *,
        job_id: UUID,
        worker_id: str,
        status: PlanStatus,
        result_plan_id: UUID | None = None,
        error_code: str | None = None,
        error_detail: str | None = None,
    ) -> JobRecord:
        self.complete_calls.append(
            {
                "job_id": job_id,
                "worker_id": worker_id,
                "status": status,
                "result_plan_id": result_plan_id,
                "error_code": error_code,
                "error_detail": error_detail,
            }
        )
        job = self.jobs[job_id]
        if job.status != PlanStatus.RUNNING or self.lease_owner.get(job_id) != worker_id:
            raise RuntimeError("invalid completion")
        completed = job.model_copy(
            update={
                "status": status,
                "result_plan_id": result_plan_id,
                "error_code": error_code,
                "error_detail": error_detail,
                "updated_at": self.clock,
            }
        )
        self.jobs[job_id] = completed
        self.lease_owner.pop(job_id, None)
        return completed

    def get(self, job_id: UUID) -> JobRecord | None:
        return self.jobs.get(job_id)


class FakeWorkerUnitOfWork:
    def __init__(self, jobs: FakeWorkerJobRepository) -> None:
        self._jobs = jobs

    @property
    def jobs(self) -> FakeWorkerJobRepository:
        return self._jobs

    def __enter__(self) -> FakeWorkerUnitOfWork:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        del exc_type, exc_value, traceback

    def commit(self) -> None:
        return None

    def rollback(self) -> None:
        return None


class CompletingHandler:
    def __init__(self, jobs: FakeWorkerJobRepository) -> None:
        self._jobs = jobs
        self.calls: list[tuple[UUID, str]] = []

    def handle(self, job: JobRecord, *, worker_id: str) -> JobOutcome:
        self.calls.append((job.id, worker_id))
        result_plan_id = uuid4()
        self._jobs.complete(
            job_id=job.id,
            worker_id=worker_id,
            status=PlanStatus.SUCCEEDED,
            result_plan_id=result_plan_id,
        )
        return JobOutcome(
            job_id=job.id,
            status=PlanStatus.SUCCEEDED,
            result_plan_id=result_plan_id,
        )


class RaisingHandler:
    def __init__(self, exc: Exception) -> None:
        self._exc = exc

    def handle(self, job: JobRecord, *, worker_id: str) -> JobOutcome:
        del job, worker_id
        raise self._exc


class IncompleteHandler:
    def handle(self, job: JobRecord, *, worker_id: str) -> JobOutcome:
        del worker_id
        return JobOutcome(job_id=job.id, status=PlanStatus.SUCCEEDED, result_plan_id=uuid4())


def _new_runner(
    jobs: FakeWorkerJobRepository,
    handler: JobHandler,
    *,
    lease_seconds: int = 30,
    poll_interval_s: int = 1,
) -> WorkerRunner:
    return WorkerRunner(
        unit_of_work_factory=lambda: FakeWorkerUnitOfWork(jobs),
        handler=handler,
        worker_id="worker-test",
        lease_seconds=lease_seconds,
        poll_interval_s=poll_interval_s,
    )


def test_run_once_returns_false_when_queue_is_empty() -> None:
    jobs = FakeWorkerJobRepository()
    handler = CompletingHandler(jobs)
    runner = _new_runner(jobs, handler)
    assert runner.run_once() is False
    assert handler.calls == []
    assert jobs.claim_calls == [{"worker_id": "worker-test", "lease_seconds": 30}]


def test_run_once_claims_executes_and_records_success() -> None:
    job = _job()
    jobs = FakeWorkerJobRepository(jobs=[job])
    handler = CompletingHandler(jobs)
    runner = _new_runner(jobs, handler)

    assert runner.run_once() is True
    assert handler.calls == [(job.id, "worker-test")]
    stored = jobs.get(job.id)
    assert stored is not None
    assert stored.status == PlanStatus.SUCCEEDED
    assert stored.result_plan_id is not None
    assert stored.attempts == 1
    assert jobs.complete_calls[0]["worker_id"] == "worker-test"
    assert runner.run_once() is False


def test_handler_domain_error_is_recorded_with_safe_code_and_detail() -> None:
    job = _job()
    jobs = FakeWorkerJobRepository(jobs=[job])
    handler = RaisingHandler(
        DomainValidationError(
            "Rider location outside configured bounds",
            code="out_of_bounds_location",
        )
    )
    runner = _new_runner(jobs, handler)

    assert runner.run_once() is True
    stored = jobs.get(job.id)
    assert stored is not None
    assert stored.status == PlanStatus.FAILED
    assert stored.error_code == "out_of_bounds_location"
    assert stored.error_detail == "Rider location outside configured bounds"
    assert stored.result_plan_id is None


def test_unexpected_handler_error_does_not_leak_exception_text() -> None:
    job = _job()
    jobs = FakeWorkerJobRepository(jobs=[job])
    handler = RaisingHandler(RuntimeError("database-password=super-secret"))
    runner = _new_runner(jobs, handler)

    assert runner.run_once() is True
    stored = jobs.get(job.id)
    assert stored is not None
    assert stored.status == PlanStatus.FAILED
    assert stored.error_code == "job_handler_error"
    assert stored.error_detail == "The job handler failed unexpectedly."
    assert "super-secret" not in (stored.error_detail or "")


def test_sqlalchemy_error_is_mapped_to_safe_job_database_error() -> None:
    from sqlalchemy.exc import OperationalError

    job = _job()
    jobs = FakeWorkerJobRepository(jobs=[job])
    handler = RaisingHandler(OperationalError("SELECT", {}, RuntimeError("connection refused")))
    runner = _new_runner(jobs, handler)

    assert runner.run_once() is True
    stored = jobs.get(job.id)
    assert stored is not None
    assert stored.error_code == "job_database_error"
    assert "connection refused" not in (stored.error_detail or "")


def test_incomplete_handler_is_reported_as_failed_job() -> None:
    job = _job()
    jobs = FakeWorkerJobRepository(jobs=[job])
    runner = _new_runner(jobs, IncompleteHandler())

    assert runner.run_once() is True
    stored = jobs.get(job.id)
    assert stored is not None
    assert stored.status == PlanStatus.FAILED
    assert stored.error_code == "job_handler_incomplete"


def test_routing_handler_reports_unsupported_job_type() -> None:
    job = _job(job_type="unknown_kind")
    jobs = FakeWorkerJobRepository(jobs=[job])
    runner = _new_runner(jobs, RoutingJobHandler({}))

    assert runner.run_once() is True
    stored = jobs.get(job.id)
    assert stored is not None
    assert stored.status == PlanStatus.FAILED
    assert stored.error_code == "unsupported_job_type"
    assert "unknown_kind" in (stored.error_detail or "")

    with pytest.raises(UnsupportedJobType) as exc_info:
        RoutingJobHandler({}).handle(job, worker_id="worker-test")
    assert exc_info.value.code == "unsupported_job_type"


def test_routing_handler_dispatches_by_job_type() -> None:
    job = _job(job_type="replan")

    class DirectHandler:
        def __init__(self) -> None:
            self.calls: list[tuple[UUID, str]] = []

        def handle(self, job: JobRecord, *, worker_id: str) -> JobOutcome:
            self.calls.append((job.id, worker_id))
            return JobOutcome(
                job_id=job.id,
                status=PlanStatus.SUCCEEDED,
                result_plan_id=uuid4(),
            )

    delegate = DirectHandler()
    routing = RoutingJobHandler({"replan": delegate})
    outcome = routing.handle(job, worker_id="worker-test")
    assert outcome.job_id == job.id
    assert outcome.status == PlanStatus.SUCCEEDED
    assert delegate.calls == [(job.id, "worker-test")]


def test_run_forever_stops_immediately_when_stop_event_is_set() -> None:
    jobs = FakeWorkerJobRepository()
    handler = CompletingHandler(jobs)
    runner = _new_runner(jobs, handler)
    stop = threading.Event()
    stop.set()
    runner.run_forever(stop)
    assert jobs.claim_calls == []


def test_constructor_validates_worker_configuration() -> None:
    jobs = FakeWorkerJobRepository()
    handler = CompletingHandler(jobs)

    def factory() -> FakeWorkerUnitOfWork:
        return FakeWorkerUnitOfWork(jobs)

    with pytest.raises(ValueError):
        WorkerRunner(
            unit_of_work_factory=factory,
            handler=handler,
            worker_id="",
            lease_seconds=30,
            poll_interval_s=1,
        )
    with pytest.raises(ValueError):
        WorkerRunner(
            unit_of_work_factory=factory,
            handler=handler,
            worker_id="x" * 129,
            lease_seconds=30,
            poll_interval_s=1,
        )
    with pytest.raises(ValueError):
        WorkerRunner(
            unit_of_work_factory=factory,
            handler=handler,
            worker_id="worker",
            lease_seconds=0,
            poll_interval_s=1,
        )
    with pytest.raises(ValueError):
        WorkerRunner(
            unit_of_work_factory=factory,
            handler=handler,
            worker_id="worker",
            lease_seconds=30,
            poll_interval_s=0,
        )
    with pytest.raises(ValueError):
        WorkerRunner(
            unit_of_work_factory=factory,
            handler=handler,
            worker_id="worker",
            lease_seconds=30,
            poll_interval_s=1,
            max_concurrent_jobs=0,
        )


def test_dispatch_iq_error_detail_is_bounded() -> None:
    job = _job()
    jobs = FakeWorkerJobRepository(jobs=[job])
    handler = RaisingHandler(DispatchIQError("x" * 1000, code="y" * 100))
    runner = _new_runner(jobs, handler)
    runner.run_once()
    stored = jobs.get(job.id)
    assert stored is not None
    assert stored.error_code == "job_error"
    assert len(stored.error_detail or "") <= 512
    assert stored.updated_at >= BASE_TIME - timedelta(seconds=1)
