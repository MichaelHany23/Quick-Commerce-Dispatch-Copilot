"""SQLAlchemy Postgres-backed asynchronous job queue adapter."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from dispatchiq_core.errors import (
    DomainValidationError,
    IdempotencyConflict,
    InvalidTransition,
    UnknownEntity,
)
from dispatchiq_core.events import PlanReplanRequestedPayload
from dispatchiq_core.models import PlanStatus, TriggerType
from dispatchiq_core.ports import Clock, JobRecord
from sqlalchemy import and_, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from dispatchiq_persistence.models import EventRow, JobRow

REPLAN_JOB_TYPE = "replan"
_TERMINAL_STATUSES = frozenset({PlanStatus.SUCCEEDED, PlanStatus.DEGRADED, PlanStatus.FAILED})
_MAX_ERROR_CODE_LENGTH = 64
_MAX_ERROR_DETAIL_LENGTH = 512


def _now_utc(clock: Clock | None) -> datetime:
    now = clock.now_utc() if clock is not None else datetime.now(UTC)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Clock must return a timezone-aware datetime")
    return now.astimezone(UTC)


def _job_record(row: JobRow) -> JobRecord:
    return JobRecord(
        id=row.id,
        job_type=row.job_type,
        store_id=row.store_id,
        status=PlanStatus(row.status),
        idempotency_key=row.idempotency_key,
        expected_plan_version=row.expected_plan_version,
        result_plan_id=row.result_plan_id,
        error_code=row.error_code,
        error_detail=row.error_detail,
        attempts=row.attempts,
        created_at=row.created_at.astimezone(UTC),
        updated_at=row.updated_at.astimezone(UTC),
    )


def _validate_lease_seconds(lease_seconds: int) -> int:
    if isinstance(lease_seconds, bool) or not isinstance(lease_seconds, int) or lease_seconds <= 0:
        raise DomainValidationError(
            "lease_seconds must be a positive integer",
            details={"lease_seconds": lease_seconds},
        )
    return lease_seconds


def _validate_worker_id(worker_id: str) -> str:
    if not isinstance(worker_id, str) or not (1 <= len(worker_id) <= 128):
        raise DomainValidationError(
            "worker_id must contain 1 to 128 characters",
            details={"worker_id": worker_id},
        )
    return worker_id


class SqlAlchemyJobRepository:
    """Atomic claim/lease/heartbeat/completion operations over Postgres jobs."""

    def __init__(self, session: Session, *, clock: Clock | None = None) -> None:
        self._session = session
        self._clock = clock

    def enqueue_replan(
        self,
        *,
        store_id: UUID,
        trigger: TriggerType,
        idempotency_key: str,
        expected_plan_version: int | None,
    ) -> tuple[JobRecord, bool]:
        if not isinstance(trigger, TriggerType):
            raise DomainValidationError(
                "trigger must be a valid TriggerType",
                details={"trigger": str(trigger)},
            )
        del trigger  # Trigger is persisted on the plan.replan_requested event.
        if not isinstance(idempotency_key, str) or not (1 <= len(idempotency_key) <= 256):
            raise DomainValidationError(
                "idempotency_key must contain 1 to 256 characters",
                details={"idempotency_key": idempotency_key},
            )
        if expected_plan_version is not None and (
            isinstance(expected_plan_version, bool)
            or not isinstance(expected_plan_version, int)
            or expected_plan_version < 0
        ):
            raise DomainValidationError(
                "expected_plan_version must be a non-negative integer or null",
                details={"expected_plan_version": expected_plan_version},
            )
        now = _now_utc(self._clock)
        job_id = uuid4()
        statement = (
            pg_insert(JobRow)
            .values(
                id=job_id,
                job_type=REPLAN_JOB_TYPE,
                store_id=store_id,
                status=PlanStatus.QUEUED.value,
                idempotency_key=idempotency_key,
                expected_plan_version=expected_plan_version,
                attempts=0,
                created_at=now,
                updated_at=now,
            )
            .on_conflict_do_nothing(index_elements=["job_type", "idempotency_key"])
            .returning(JobRow.id)
        )
        inserted_id = self._session.execute(statement).scalar_one_or_none()
        if inserted_id is not None:
            row = self._session.get(JobRow, inserted_id)
            if row is None:
                raise RuntimeError("Inserted job row was not found")
            return _job_record(row), True

        existing = self._session.execute(
            select(JobRow).where(
                JobRow.job_type == REPLAN_JOB_TYPE,
                JobRow.idempotency_key == idempotency_key,
            )
        ).scalar_one_or_none()
        if existing is None:
            raise RuntimeError("Conflicting job row could not be loaded")
        if existing.store_id != store_id or existing.expected_plan_version != expected_plan_version:
            raise IdempotencyConflict(
                "Re-plan job idempotency key was reused with different parameters",
                details={
                    "job_id": str(existing.id),
                    "store_id": str(existing.store_id),
                },
            )
        return _job_record(existing), False

    def get(self, job_id: UUID) -> JobRecord | None:
        row = self._session.get(JobRow, job_id)
        return _job_record(row) if row is not None else None

    def get_trigger(self, job_id: UUID) -> TriggerType:
        """Resolve the persisted trigger recorded on the job request event."""
        rows = (
            self._session.execute(
                select(EventRow)
                .where(
                    EventRow.event_type == "plan.replan_requested",
                    EventRow.aggregate_type == "plan",
                    EventRow.aggregate_id == job_id,
                )
                .order_by(EventRow.stream_seq.desc())
                .limit(1)
            )
            .scalars()
            .all()
        )
        if not rows:
            raise UnknownEntity(
                f"Re-plan request event for job {job_id} was not found",
                code="job_request_missing",
                details={"job_id": str(job_id)},
            )
        payload = PlanReplanRequestedPayload.model_validate(rows[0].payload)
        return payload.trigger

    def claim_next(self, *, worker_id: str, lease_seconds: int) -> JobRecord | None:
        _validate_worker_id(worker_id)
        _validate_lease_seconds(lease_seconds)
        now = _now_utc(self._clock)
        expiry = now + timedelta(seconds=lease_seconds)
        statement = (
            select(JobRow)
            .where(
                or_(
                    JobRow.status == PlanStatus.QUEUED.value,
                    and_(
                        JobRow.status == PlanStatus.RUNNING.value,
                        or_(
                            JobRow.lease_expires_at.is_(None),
                            JobRow.lease_expires_at <= now,
                        ),
                    ),
                )
            )
            .order_by(JobRow.created_at.asc(), JobRow.id.asc())
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        row = self._session.execute(statement).scalar_one_or_none()
        if row is None:
            return None
        row.status = PlanStatus.RUNNING.value
        row.lease_owner = worker_id
        row.lease_expires_at = expiry
        row.attempts = row.attempts + 1
        row.error_code = None
        row.error_detail = None
        row.updated_at = now
        self._session.flush()
        return _job_record(row)

    def heartbeat(self, *, job_id: UUID, worker_id: str, lease_seconds: int) -> bool:
        _validate_worker_id(worker_id)
        _validate_lease_seconds(lease_seconds)
        now = _now_utc(self._clock)
        row = self._session.execute(
            select(JobRow).where(JobRow.id == job_id).with_for_update()
        ).scalar_one_or_none()
        if row is None or row.status != PlanStatus.RUNNING.value:
            return False
        if row.lease_owner != worker_id:
            return False
        if row.lease_expires_at is None or row.lease_expires_at <= now:
            return False
        row.lease_expires_at = now + timedelta(seconds=lease_seconds)
        row.updated_at = now
        self._session.flush()
        return True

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
        _validate_worker_id(worker_id)
        if not isinstance(status, PlanStatus) or status not in _TERMINAL_STATUSES:
            raise DomainValidationError(
                "Job completion status must be succeeded, degraded, or failed",
                details={"status": str(status)},
            )
        if error_code is not None and len(error_code) > _MAX_ERROR_CODE_LENGTH:
            raise DomainValidationError(
                f"error_code cannot exceed {_MAX_ERROR_CODE_LENGTH} characters",
            )
        if error_detail is not None and len(error_detail) > _MAX_ERROR_DETAIL_LENGTH:
            raise DomainValidationError(
                f"error_detail cannot exceed {_MAX_ERROR_DETAIL_LENGTH} characters",
            )
        if status in {PlanStatus.SUCCEEDED, PlanStatus.DEGRADED}:
            if result_plan_id is None:
                raise DomainValidationError("Successful jobs require result_plan_id")
        else:
            if result_plan_id is not None:
                raise DomainValidationError("Failed jobs cannot set result_plan_id")
            if not error_code:
                raise DomainValidationError("Failed jobs require a safe error_code")

        now = _now_utc(self._clock)
        row = self._session.execute(
            select(JobRow).where(JobRow.id == job_id).with_for_update()
        ).scalar_one_or_none()
        if row is None:
            raise UnknownEntity(
                f"Job {job_id} was not found",
                code="job_not_found",
                details={"job_id": str(job_id)},
            )
        if row.status != PlanStatus.RUNNING.value:
            raise InvalidTransition(
                "Only running jobs can be completed",
                details={"job_id": str(job_id), "status": row.status},
            )
        if row.lease_owner != worker_id:
            raise InvalidTransition(
                "Job lease is not held by this worker",
                details={"job_id": str(job_id)},
            )
        if row.lease_expires_at is None or row.lease_expires_at <= now:
            raise InvalidTransition(
                "Job lease has expired",
                details={"job_id": str(job_id)},
            )

        row.status = status.value
        row.result_plan_id = result_plan_id
        row.error_code = error_code
        row.error_detail = error_detail
        row.lease_owner = None
        row.lease_expires_at = None
        row.updated_at = now
        self._session.flush()
        return _job_record(row)


__all__ = ["REPLAN_JOB_TYPE", "SqlAlchemyJobRepository"]
