"""Re-plan job handler: snapshot, solve, publish, and complete atomically."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime
from types import TracebackType
from typing import Protocol
from uuid import UUID, uuid4

from dispatchiq_core.errors import (
    DispatchIQError,
    DomainValidationError,
    InvalidTransition,
    StaleVersion,
    UnknownEntity,
)
from dispatchiq_core.events import (
    AggregateType,
    EventEnvelope,
    EventType,
    PlanPublishedPayload,
)
from dispatchiq_core.models import (
    ActorRef,
    ActorType,
    Assignment,
    DispatchProblem,
    GeoPoint,
    Order,
    OrderStatus,
    Plan,
    PlanStatus,
    Rider,
    SolverConfig,
    Store,
    TriggerType,
)
from dispatchiq_core.ports import (
    Clock,
    EventRepository,
    JobRecord,
    JobRepository,
    OrderRepository,
    PlanRepository,
    RiderRepository,
    TravelTimeProvider,
)
from dispatchiq_optimizer.fallback import (
    FallbackBranch,
    FallbackLadderConfig,
    FallbackMode,
    SolverCallable,
    solve_with_fallback,
)

from dispatchiq_worker.handlers import JobOutcome

logger = logging.getLogger(__name__)

_PAGE_LIMIT = 200
_ELIGIBLE_ORDER_STATUSES = (OrderStatus.CREATED, OrderStatus.ACCEPTED)


class ReplanJobRepository(JobRepository, Protocol):
    """Job queue extension exposing the persisted re-plan trigger."""

    def get_trigger(self, job_id: UUID) -> TriggerType: ...


class PlanUnitOfWork(Protocol):
    """Transactional boundary required by the re-plan handler."""

    @property
    def orders(self) -> OrderRepository: ...

    @property
    def riders(self) -> RiderRepository: ...

    @property
    def plans(self) -> PlanRepository: ...

    @property
    def jobs(self) -> ReplanJobRepository: ...

    @property
    def events(self) -> EventRepository: ...

    def __enter__(self) -> PlanUnitOfWork: ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None: ...

    def commit(self) -> None: ...

    def rollback(self) -> None: ...


PlanUnitOfWorkFactory = Callable[[], PlanUnitOfWork]


def _point_key(point: GeoPoint) -> tuple[float, float]:
    return (point.latitude, point.longitude)


def _normalize_assignments(
    assignments: tuple[Assignment, ...],
    *,
    plan_id: UUID,
    plan_version: int,
) -> tuple[Assignment, ...]:
    """Rebind assignments to the new plan and order each rider's sequence by time."""
    ordered = sorted(
        assignments,
        key=lambda assignment: (
            str(assignment.rider_id),
            assignment.planned_pickup_at,
            str(assignment.order_id),
        ),
    )
    sequence_by_rider: dict[UUID, int] = {}
    normalized: list[Assignment] = []
    for assignment in ordered:
        sequence = sequence_by_rider.get(assignment.rider_id, 0) + 1
        sequence_by_rider[assignment.rider_id] = sequence
        normalized.append(
            Assignment(
                plan_id=plan_id,
                plan_version=plan_version,
                order_id=assignment.order_id,
                rider_id=assignment.rider_id,
                sequence=sequence,
                planned_pickup_at=assignment.planned_pickup_at,
                planned_delivery_at=assignment.planned_delivery_at,
                explanation=assignment.explanation,
            )
        )
    return tuple(normalized)


class PlanHandler:
    """Execute one re-plan job against a consistent persisted snapshot."""

    def __init__(
        self,
        *,
        unit_of_work_factory: PlanUnitOfWorkFactory,
        clock: Clock,
        travel_time_provider: TravelTimeProvider,
        solver_timeout_ms: int = 6000,
        fallback_config: FallbackLadderConfig | None = None,
        primary_solver: SolverCallable | None = None,
        heuristic_solver: SolverCallable | None = None,
    ) -> None:
        if isinstance(solver_timeout_ms, bool) or solver_timeout_ms <= 0:
            raise DomainValidationError("solver_timeout_ms must be a positive integer")
        self._unit_of_work_factory = unit_of_work_factory
        self._clock = clock
        self._travel_time_provider = travel_time_provider
        self._solver_timeout_ms = solver_timeout_ms
        self._fallback_config = (
            fallback_config
            if fallback_config is not None
            else FallbackLadderConfig(mode=FallbackMode.GREEDY_ONLY)
        )
        self._primary_solver = primary_solver
        self._heuristic_solver = heuristic_solver

    def handle(self, job: JobRecord, *, worker_id: str) -> JobOutcome:
        """Publish the next immutable plan and complete the job in one transaction."""
        decision_time = self._now()
        with self._unit_of_work_factory() as uow:
            current_job = uow.jobs.get(job.id)
            if current_job is None:
                raise UnknownEntity(
                    f"Job {job.id} was not found",
                    code="job_not_found",
                    details={"job_id": str(job.id)},
                )
            if current_job.status != PlanStatus.RUNNING:
                raise InvalidTransition(
                    "Only running jobs can be executed",
                    details={"job_id": str(job.id), "status": current_job.status.value},
                )

            store = uow.riders.get_store(job.store_id)
            if store is None:
                raise UnknownEntity(
                    f"Store {job.store_id} does not exist",
                    code="unknown_store",
                    details={"store_id": str(job.store_id)},
                )

            current_plan = uow.plans.get_current(job.store_id)
            current_version = current_plan.version if current_plan is not None else 0
            expected_version = self._resolve_expected_version(job, current_version)

            riders = self._load_riders(uow, job.store_id)
            eligible_orders = self._load_eligible_orders(uow, job.store_id)
            frozen, frozen_orders = self._load_frozen_assignments(uow, current_plan)
            matrix_orders = self._merge_orders(eligible_orders, frozen_orders)
            matrix_locations = self._matrix_locations(store, riders, matrix_orders)
            matrix = self._travel_time_provider.compute_matrix(matrix_locations)

            problem = DispatchProblem(
                decision_time=decision_time,
                store=store,
                riders=tuple(riders),
                orders=tuple(matrix_orders),
                frozen_assignments=tuple(frozen),
                matrix_locations=tuple(matrix_locations),
                travel_time_matrix_s=matrix.matrix_s,
                current_plan_version=current_version,
                solver_config=SolverConfig(time_limit_ms=self._solver_timeout_ms),
            )

            started = time.perf_counter()
            outcome = solve_with_fallback(
                problem,
                primary_solver=self._primary_solver,
                heuristic_solver=self._heuristic_solver,
                prior_plan=current_plan,
                config=self._fallback_config,
            )
            solver_time_ms = max(0, int(round((time.perf_counter() - started) * 1000)))
            if outcome.branch is FallbackBranch.ALL_PATHS_FAILED or outcome.plan is None:
                logger.warning(
                    "dispatch_plan_failed store_id=%s job_id=%s branch=%s alert=%s",
                    job.store_id,
                    job.id,
                    outcome.branch.value,
                    outcome.alert_message,
                )
                raise DispatchIQError(
                    outcome.alert_message or "All solver paths failed",
                    code="solver_fallback_exhausted",
                    details={
                        "store_id": str(job.store_id),
                        "job_id": str(job.id),
                        "branch": outcome.branch.value,
                        "failures": list(outcome.failure_details),
                    },
                )

            candidate = outcome.plan
            if outcome.branch is not FallbackBranch.PRIMARY_SUCCEEDED:
                logger.warning(
                    "dispatch_plan_degraded store_id=%s job_id=%s branch=%s "
                    "degraded_reason=%s retained_prior_version=%s dropped_orders=%d alert=%s",
                    job.store_id,
                    job.id,
                    outcome.branch.value,
                    candidate.degraded_reason.value if candidate.degraded_reason else "none",
                    outcome.retained_prior_plan_version,
                    len(candidate.unassigned_orders),
                    outcome.alert_message,
                )

            plan_version = expected_version + 1
            plan_id = uuid4()
            assignments = _normalize_assignments(
                candidate.assignments,
                plan_id=plan_id,
                plan_version=plan_version,
            )
            plan = Plan(
                id=plan_id,
                store_id=job.store_id,
                version=plan_version,
                created_at=decision_time,
                trigger=uow.jobs.get_trigger(job.id),
                status=candidate.status,
                solver_name=candidate.solver_name,
                solver_time_ms=solver_time_ms,
                objective=candidate.objective,
                degraded_reason=candidate.degraded_reason,
                input_event_watermark=uow.events.latest_seq(store_id=job.store_id),
                assignments=assignments,
                unassigned_orders=candidate.unassigned_orders,
            )
            uow.plans.publish_next(plan, expected_version=expected_version)
            uow.events.append(
                self._published_event(
                    plan=plan,
                    worker_id=worker_id,
                    received_at=self._now(),
                )
            )
            uow.jobs.complete(
                job_id=job.id,
                worker_id=worker_id,
                status=candidate.status,
                result_plan_id=plan.id,
            )
        return JobOutcome(
            job_id=job.id,
            status=candidate.status,
            result_plan_id=plan.id,
        )

    def _now(self) -> datetime:
        now = self._clock.now_utc()
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("Clock must return a timezone-aware datetime")
        return now.astimezone(UTC)

    @staticmethod
    def _resolve_expected_version(job: JobRecord, current_version: int) -> int:
        if job.expected_plan_version is None:
            # A null expected version is only accepted when no plan existed at enqueue time.
            if current_version != 0:
                raise StaleVersion(
                    "A plan was published before the re-plan job executed",
                    details={
                        "job_id": str(job.id),
                        "store_id": str(job.store_id),
                        "expected_plan_version": None,
                        "current_plan_version": current_version,
                    },
                )
            return 0
        if job.expected_plan_version != current_version:
            raise StaleVersion(
                "Plan version changed before the re-plan job executed",
                details={
                    "job_id": str(job.id),
                    "store_id": str(job.store_id),
                    "expected_plan_version": job.expected_plan_version,
                    "current_plan_version": current_version,
                },
            )
        return job.expected_plan_version

    @staticmethod
    def _load_riders(uow: PlanUnitOfWork, store_id: UUID) -> list[Rider]:
        riders: list[Rider] = []
        cursor: str | None = None
        while True:
            page, cursor = uow.riders.list_riders(
                store_id=store_id,
                limit=_PAGE_LIMIT,
                cursor=cursor,
            )
            riders.extend(page)
            if cursor is None:
                return riders

    @staticmethod
    def _load_eligible_orders(uow: PlanUnitOfWork, store_id: UUID) -> list[Order]:
        orders: list[Order] = []
        for status in _ELIGIBLE_ORDER_STATUSES:
            cursor: str | None = None
            while True:
                page, cursor = uow.orders.list_orders(
                    store_id=store_id,
                    status=status,
                    limit=_PAGE_LIMIT,
                    cursor=cursor,
                )
                orders.extend(page)
                if cursor is None:
                    break
        return orders

    @staticmethod
    def _load_frozen_assignments(
        uow: PlanUnitOfWork,
        current_plan: Plan | None,
    ) -> tuple[list[Assignment], list[Order]]:
        if current_plan is None:
            return [], []
        frozen: list[Assignment] = []
        orders: dict[UUID, Order] = {}
        for assignment in current_plan.assignments:
            order = uow.orders.get(assignment.order_id)
            if order is None:
                raise RuntimeError(
                    f"Current plan assignment references missing order {assignment.order_id}"
                )
            if order.status == OrderStatus.PICKED_UP:
                frozen.append(assignment)
                orders[order.id] = order
        return frozen, [orders[order_id] for order_id in sorted(orders, key=str)]

    @staticmethod
    def _merge_orders(eligible: list[Order], frozen: list[Order]) -> list[Order]:
        merged = {order.id: order for order in eligible}
        for order in frozen:
            merged.setdefault(order.id, order)
        return [merged[order_id] for order_id in sorted(merged, key=str)]

    @staticmethod
    def _matrix_locations(
        store: Store,
        riders: list[Rider],
        orders: list[Order],
    ) -> list[GeoPoint]:
        locations: list[GeoPoint] = [store.location]
        seen = {_point_key(store.location)}
        for rider in riders:
            key = _point_key(rider.current_location)
            if key not in seen:
                seen.add(key)
                locations.append(rider.current_location)
        for order in orders:
            key = _point_key(order.customer_location)
            if key not in seen:
                seen.add(key)
                locations.append(order.customer_location)
        return locations

    @staticmethod
    def _published_event(
        *,
        plan: Plan,
        worker_id: str,
        received_at: datetime,
    ) -> EventEnvelope:
        payload = PlanPublishedPayload(
            plan_id=plan.id,
            store_id=plan.store_id,
            version=plan.version,
            status=plan.status,
            solver_name=plan.solver_name,
            solver_time_ms=plan.solver_time_ms,
        ).model_dump(mode="json")
        return EventEnvelope(
            event_id=uuid4(),
            schema_version=1,
            event_type=EventType.PLAN_PUBLISHED,
            aggregate_type=AggregateType.PLAN,
            aggregate_id=plan.id,
            aggregate_version=plan.version,
            occurred_at=plan.created_at,
            received_at=received_at,
            idempotency_key=f"worker:plan.published:{plan.id}",
            actor=ActorRef(type=ActorType.WORKER, id=worker_id),
            payload=payload,
        )


__all__ = ["PlanHandler", "PlanUnitOfWork", "PlanUnitOfWorkFactory"]
