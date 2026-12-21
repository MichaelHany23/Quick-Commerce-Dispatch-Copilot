"""Application service for current plans, async re-plan jobs, and KPIs."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from types import TracebackType
from typing import Protocol
from uuid import NAMESPACE_URL, UUID, uuid5

from dispatchiq_core.errors import (
    AuthorizationError,
    DomainValidationError,
    IdempotencyConflict,
    StaleVersion,
    UnknownEntity,
)
from dispatchiq_core.events import (
    AggregateType,
    EventEnvelope,
    EventType,
    PlanReplanRequestedPayload,
)
from dispatchiq_core.models import (
    ActorRef,
    ActorType,
    FreshnessStatus,
    OrderStatus,
    Plan,
    Principal,
    TriggerType,
    UserRole,
)
from dispatchiq_core.ports import (
    Clock,
    EventRepository,
    JobRepository,
    PlanRepository,
    RiderRepository,
)
from dispatchiq_core.time import parse_utc
from dispatchiq_persistence.repositories.kpis import KPIWindowData
from pydantic import ValidationError

from dispatchiq_api.schemas import (
    JobStatusResponse,
    KPIResponse,
    PlanCurrentResponse,
    PlanSummaryDTO,
    ReplanAcceptedResponse,
    ReplanRequest,
)
from dispatchiq_api.services.orders import (
    IdempotencyRecordView,
    IdempotencyRepository,
    UnknownStore,
)

REPLAN_ENDPOINT = "POST /api/v1/plan/replan"
MAX_IDEMPOTENCY_KEY_LENGTH = 256
_DISPATCH_ROLES = frozenset({UserRole.DISPATCHER, UserRole.ADMIN})


class KPIRepository(Protocol):
    """Read-only KPI input query boundary."""

    def load_window(
        self,
        *,
        from_utc: datetime,
        to_utc: datetime,
        store_id: UUID | None,
        plan_version: int | None,
    ) -> KPIWindowData: ...


class DispatchUnitOfWork(Protocol):
    """Transactional boundary required by the dispatch service."""

    @property
    def riders(self) -> RiderRepository: ...

    @property
    def plans(self) -> PlanRepository: ...

    @property
    def jobs(self) -> JobRepository: ...

    @property
    def events(self) -> EventRepository: ...

    @property
    def idempotency(self) -> IdempotencyRepository: ...

    @property
    def kpis(self) -> KPIRepository: ...

    def __enter__(self) -> DispatchUnitOfWork: ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None: ...

    def commit(self) -> None: ...

    def rollback(self) -> None: ...


DispatchUnitOfWorkFactory = Callable[[], DispatchUnitOfWork]


@dataclass(frozen=True)
class ReplanEnqueueResult:
    """Outcome of a re-plan enqueue or idempotent replay."""

    status_code: int
    response: ReplanAcceptedResponse
    replayed: bool


def _require_dispatch_role(principal: Principal) -> None:
    if not principal.roles.intersection(_DISPATCH_ROLES):
        raise AuthorizationError("Dispatcher or admin role is required to queue a re-plan")


def _require_idempotency_key(value: str | None) -> str:
    if value is None:
        raise DomainValidationError(
            "Idempotency-Key header is required",
            details={
                "errors": [
                    {
                        "field": "Idempotency-Key",
                        "message": "Header is required",
                        "code": "missing",
                    }
                ]
            },
        )
    if not isinstance(value, str) or not (1 <= len(value) <= MAX_IDEMPOTENCY_KEY_LENGTH):
        raise DomainValidationError(
            f"Idempotency-Key must contain 1 to {MAX_IDEMPOTENCY_KEY_LENGTH} characters",
            details={
                "errors": [
                    {
                        "field": "Idempotency-Key",
                        "message": (f"Must contain 1 to {MAX_IDEMPOTENCY_KEY_LENGTH} characters"),
                        "code": "invalid_length",
                    }
                ]
            },
        )
    return value


def _canonical_request_hash(request: ReplanRequest) -> str:
    canonical = json.dumps(
        request.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _bounded_key(prefix: str, *parts: str) -> str:
    raw = ":".join((prefix, *parts))
    if len(raw) <= MAX_IDEMPOTENCY_KEY_LENGTH:
        return raw
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return f"{prefix}:{digest}"


def _event_idempotency_key(principal_id: str, idempotency_key: str) -> str:
    return _bounded_key(
        "api:plan.replan.event",
        principal_id,
        idempotency_key,
        EventType.PLAN_REPLAN_REQUESTED.value,
    )


def _job_idempotency_key(principal_id: str, idempotency_key: str) -> str:
    return _bounded_key("api:plan.replan.job", principal_id, idempotency_key)


def _request_event(
    *,
    job_id: UUID,
    store_id: UUID,
    trigger: TriggerType,
    expected_plan_version: int | None,
    principal: Principal,
    idempotency_key: str,
    occurred_at: datetime,
) -> EventEnvelope:
    event_key = _event_idempotency_key(principal.actor_id, idempotency_key)
    payload = PlanReplanRequestedPayload(
        job_id=job_id,
        store_id=store_id,
        trigger=trigger,
        expected_plan_version=expected_plan_version,
    ).model_dump(mode="json")
    return EventEnvelope(
        event_id=uuid5(NAMESPACE_URL, f"dispatchiq-event:{event_key}"),
        schema_version=1,
        event_type=EventType.PLAN_REPLAN_REQUESTED,
        aggregate_type=AggregateType.PLAN,
        aggregate_id=job_id,
        aggregate_version=1,
        occurred_at=occurred_at,
        received_at=occurred_at,
        idempotency_key=event_key,
        actor=ActorRef(type=ActorType.USER, id=principal.actor_id),
        payload=payload,
    )


def _resolve_expected_version(
    request: ReplanRequest,
    current_plan: Plan | None,
) -> int | None:
    if current_plan is None:
        if request.expected_plan_version not in (None, 0):
            raise StaleVersion(
                "Expected plan version does not match the store state",
                details={
                    "store_id": str(request.store_id),
                    "expected_plan_version": request.expected_plan_version,
                    "current_plan_version": 0,
                },
            )
        return request.expected_plan_version
    if request.expected_plan_version is None:
        raise DomainValidationError(
            "expected_plan_version is required when a current plan exists",
            details={
                "errors": [
                    {
                        "field": "expected_plan_version",
                        "message": "Required when the store already has a current plan",
                        "code": "required",
                    }
                ]
            },
        )
    if request.expected_plan_version != current_plan.version:
        raise StaleVersion(
            "Expected plan version does not match the current plan",
            details={
                "store_id": str(request.store_id),
                "expected_plan_version": request.expected_plan_version,
                "current_plan_version": current_plan.version,
            },
        )
    return request.expected_plan_version


def _kpi_range(from_utc: datetime, to_utc: datetime) -> tuple[datetime, datetime]:
    try:
        start = parse_utc(from_utc)
    except DomainValidationError as exc:
        raise DomainValidationError(
            "from_utc must be a timezone-aware UTC timestamp",
            details={
                "errors": [
                    {
                        "field": "from_utc",
                        "message": "Timezone-aware timestamp required",
                        "code": "invalid_timezone",
                    }
                ]
            },
        ) from exc
    try:
        end = parse_utc(to_utc)
    except DomainValidationError as exc:
        raise DomainValidationError(
            "to_utc must be a timezone-aware UTC timestamp",
            details={
                "errors": [
                    {
                        "field": "to_utc",
                        "message": "Timezone-aware timestamp required",
                        "code": "invalid_timezone",
                    }
                ]
            },
        ) from exc
    if start >= end:
        raise DomainValidationError(
            "to_utc must be strictly after from_utc",
            details={
                "errors": [
                    {
                        "field": "to_utc",
                        "message": "Must be strictly after from_utc",
                        "code": "out_of_range",
                    }
                ]
            },
        )
    return start, end


class DispatchService:
    """Coordinates immutable plan reads, re-plan enqueueing, jobs, and KPIs."""

    def __init__(
        self,
        *,
        unit_of_work_factory: DispatchUnitOfWorkFactory,
        clock: Clock,
    ) -> None:
        self._unit_of_work_factory = unit_of_work_factory
        self._clock = clock

    def _now(self) -> datetime:
        now = self._clock.now_utc()
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("Clock must return a timezone-aware datetime")
        return now.astimezone(UTC)

    def get_current_plan(self, store_id: UUID | None = None) -> PlanCurrentResponse:
        """Return the current immutable plan or an explicit no_plan response."""
        with self._unit_of_work_factory() as uow:
            plan = uow.plans.get_current(store_id)
        server_time = self._now()
        if plan is None:
            return PlanCurrentResponse(status="no_plan", server_time=server_time, plan=None)
        return PlanCurrentResponse(
            status=plan.status.value,
            server_time=server_time,
            plan=PlanSummaryDTO.from_domain(plan),
        )

    def enqueue_replan(
        self,
        *,
        request: ReplanRequest,
        principal: Principal,
        idempotency_key: str | None,
    ) -> ReplanEnqueueResult:
        """Validate and atomically queue a re-plan job and request event."""
        _require_dispatch_role(principal)
        key = _require_idempotency_key(idempotency_key)
        request_hash = _canonical_request_hash(request)
        now = self._now()

        with self._unit_of_work_factory() as uow:
            existing_record = uow.idempotency.get(
                principal_id=principal.actor_id,
                endpoint=REPLAN_ENDPOINT,
                idempotency_key=key,
            )
            if existing_record is not None:
                return self._replay_record(existing_record, request_hash, key)

            if uow.riders.get_store(request.store_id) is None:
                raise UnknownStore(
                    f"Store {request.store_id} does not exist",
                    details={"store_id": str(request.store_id)},
                )
            current_plan = uow.plans.get_current(request.store_id)
            expected_version = _resolve_expected_version(request, current_plan)

            job, _created = uow.jobs.enqueue_replan(
                store_id=request.store_id,
                trigger=request.trigger,
                idempotency_key=_job_idempotency_key(principal.actor_id, key),
                expected_plan_version=expected_version,
            )
            event = _request_event(
                job_id=job.id,
                store_id=job.store_id,
                trigger=request.trigger,
                expected_plan_version=job.expected_plan_version,
                principal=principal,
                idempotency_key=key,
                occurred_at=job.created_at,
            )
            uow.events.append(event)
            response = ReplanAcceptedResponse(
                job_id=job.id,
                status=job.status,
                store_id=job.store_id,
                expected_plan_version=job.expected_plan_version,
            )
            uow.idempotency.add(
                principal_id=principal.actor_id,
                endpoint=REPLAN_ENDPOINT,
                idempotency_key=key,
                request_hash=request_hash,
                status_code=202,
                response_json=response.model_dump(mode="json"),
                created_at=now,
            )
        return ReplanEnqueueResult(status_code=202, response=response, replayed=False)

    def _replay_record(
        self,
        record: IdempotencyRecordView,
        request_hash: str,
        key: str,
    ) -> ReplanEnqueueResult:
        if record.request_hash != request_hash:
            raise IdempotencyConflict(
                "Idempotency-Key was already used with a different request body",
                details={"endpoint": REPLAN_ENDPOINT, "idempotency_key": key},
            )
        try:
            stored_response = ReplanAcceptedResponse.model_validate(record.response_json)
        except ValidationError as exc:
            raise RuntimeError("Persisted idempotency response is invalid") from exc
        return ReplanEnqueueResult(
            status_code=record.status_code,
            response=stored_response,
            replayed=True,
        )

    def get_job(self, job_id: UUID) -> JobStatusResponse:
        """Return one asynchronous job status or an explicit job_not_found error."""
        with self._unit_of_work_factory() as uow:
            job = uow.jobs.get(job_id)
        if job is None:
            raise UnknownEntity(
                f"Job {job_id} was not found",
                code="job_not_found",
                details={"job_id": str(job_id)},
            )
        return JobStatusResponse(
            job_id=job.id,
            job_type=job.job_type,
            store_id=job.store_id,
            status=job.status,
            expected_plan_version=job.expected_plan_version,
            result_plan_id=job.result_plan_id,
            error_code=job.error_code,
            error_detail=job.error_detail,
            attempts=job.attempts,
            created_at=job.created_at,
            updated_at=job.updated_at,
        )

    def get_kpis(
        self,
        *,
        from_utc: datetime,
        to_utc: datetime,
        store_id: UUID | None,
        plan_version: int | None,
    ) -> KPIResponse:
        """Compute KPI values from persisted orders, delivered events, plans, and riders."""
        start, end = _kpi_range(from_utc, to_utc)
        if plan_version is not None and (
            isinstance(plan_version, bool) or not isinstance(plan_version, int) or plan_version < 1
        ):
            raise DomainValidationError(
                "plan_version must be a positive integer",
                details={
                    "errors": [
                        {
                            "field": "plan_version",
                            "message": "Must be a positive integer",
                            "code": "out_of_range",
                        }
                    ]
                },
            )
        with self._unit_of_work_factory() as uow:
            window = uow.kpis.load_window(
                from_utc=start,
                to_utc=end,
                store_id=store_id,
                plan_version=plan_version,
            )
        generated_at = self._now()
        resolved_version = plan_version if plan_version is not None else window.current_plan_version
        if not window.orders:
            return KPIResponse(
                status="no_data",
                store_id=store_id,
                plan_version=resolved_version,
                from_utc=start,
                to_utc=end,
                total_orders=0,
                delivered_orders=0,
                late_orders=0,
                on_time_rate=None,
                avg_lateness_s=None,
                total_distance_m=None,
                distance_per_order_m=None,
                rider_utilization=None,
                freshness_status=FreshnessStatus.MISSING,
                generated_at=generated_at,
            )

        delivered = [order for order in window.orders if order.status == OrderStatus.DELIVERED]
        late_orders = 0
        lateness_total_s = 0.0
        for order in delivered:
            delivered_at = (
                order.delivered_at if order.delivered_at is not None else order.updated_at
            )
            lateness_s = (delivered_at - order.promised_by).total_seconds()
            if lateness_s > 0:
                late_orders += 1
                lateness_total_s += lateness_s
        delivered_count = len(delivered)
        on_time_rate = (
            (delivered_count - late_orders) / delivered_count if delivered_count else None
        )
        avg_lateness_s = lateness_total_s / delivered_count if delivered_count else None
        rider_utilization = (
            min(1.0, window.assigned_rider_count / window.total_rider_count)
            if window.total_rider_count > 0
            else None
        )
        return KPIResponse(
            status="ok",
            store_id=store_id,
            plan_version=resolved_version,
            from_utc=start,
            to_utc=end,
            total_orders=len(window.orders),
            delivered_orders=delivered_count,
            late_orders=late_orders,
            on_time_rate=on_time_rate,
            avg_lateness_s=avg_lateness_s,
            total_distance_m=None,
            distance_per_order_m=None,
            rider_utilization=rider_utilization,
            freshness_status=FreshnessStatus.FRESH,
            generated_at=generated_at,
        )


__all__ = [
    "DispatchService",
    "DispatchUnitOfWork",
    "DispatchUnitOfWorkFactory",
    "KPIRepository",
    "REPLAN_ENDPOINT",
    "ReplanEnqueueResult",
]
