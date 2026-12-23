"""Unit tests for O03 fallback ladder execution inside worker PlanHandler."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, time, timedelta
from types import TracebackType
from uuid import UUID, uuid4

import pytest
from dispatchiq_core.errors import DispatchIQError
from dispatchiq_core.events import EventEnvelope, EventType
from dispatchiq_core.geo import Bounds
from dispatchiq_core.models import (
    Assignment,
    AssignmentExplanation,
    DegradedReason,
    DispatchPlan,
    DispatchProblem,
    GeoPoint,
    ObjectiveBreakdown,
    Order,
    OrderItem,
    OrderStatus,
    Plan,
    PlanStatus,
    Rider,
    RiderCapacity,
    RiderStatus,
    Store,
    TriggerType,
    VehicleType,
)
from dispatchiq_core.ports import JobRecord
from dispatchiq_optimizer.fallback import FallbackLadderConfig, FallbackMode
from dispatchiq_worker.plan_handler import PlanHandler
from dispatchiq_worker.travel_time import InMemoryTravelTimeProvider

T0 = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)
STORE_ID = UUID("00000000-0000-4000-8000-000000000010")
RIDER_ID = UUID("00000000-0000-4000-8000-000000000011")
ORDER_1_ID = UUID("00000000-0000-4000-8000-000000000111")
ORDER_2_ID = UUID("00000000-0000-4000-8000-000000000112")
STORE_LOC = GeoPoint(latitude=30.0444, longitude=31.2357)
RIDER_LOC = GeoPoint(latitude=30.0500, longitude=31.2400)
ORDER_1_LOC = GeoPoint(latitude=30.0550, longitude=31.2450)
ORDER_2_LOC = GeoPoint(latitude=30.0580, longitude=31.2480)
BOUNDS = Bounds(min_latitude=29.9, min_longitude=31.1, max_latitude=30.2, max_longitude=31.4)


class _FixedClock:
    def now_utc(self) -> datetime:
        return T0


class _InMemoryState:
    def __init__(self, *, orders: list[Order], prior_plan: Plan | None = None) -> None:
        self.store = Store(
            id=STORE_ID,
            name="Worker Test Store",
            location=STORE_LOC,
            opens_at=time(8, 0),
            closes_at=time(23, 0),
            prep_time_s=0,
        )
        self.riders = [
            Rider(
                id=RIDER_ID,
                store_id=STORE_ID,
                vehicle_type=VehicleType.SCOOTER,
                capacity=RiderCapacity(max_orders=4, max_weight_g=10_000),
                shift_start=T0 - timedelta(hours=1),
                shift_end=T0 + timedelta(hours=4),
                status=RiderStatus.AVAILABLE,
                current_location=RIDER_LOC,
            )
        ]
        self.orders: dict[UUID, Order] = {o.id: o for o in orders}
        self.plans: list[Plan] = [prior_plan] if prior_plan is not None else []
        self.events: list[EventEnvelope] = []
        self.jobs: dict[UUID, JobRecord] = {}
        self.job_triggers: dict[UUID, TriggerType] = {}

    def add_running_job(self, *, expected_plan_version: int | None) -> JobRecord:
        job = JobRecord(
            id=uuid4(),
            store_id=STORE_ID,
            job_type="replan",
            status=PlanStatus.RUNNING,
            idempotency_key=f"replan-{uuid4().hex}",
            expected_plan_version=expected_plan_version,
            created_at=T0,
            updated_at=T0,
            attempts=1,
        )
        self.jobs[job.id] = job
        self.job_triggers[job.id] = TriggerType.MANUAL_REPLAN
        return job


class _InMemoryOrders:
    def __init__(self, state: _InMemoryState) -> None:
        self._state = state

    def get(self, order_id: UUID) -> Order | None:
        return self._state.orders.get(order_id)

    def list_orders(
        self,
        *,
        store_id: UUID | None = None,
        status: OrderStatus | None = None,
        limit: int = 200,
        cursor: str | None = None,
    ) -> tuple[list[Order], str | None]:
        del limit, cursor
        items = [
            o
            for o in self._state.orders.values()
            if (store_id is None or o.store_id == store_id)
            and (status is None or o.status == status)
        ]
        return items, None


class _InMemoryRiders:
    def __init__(self, state: _InMemoryState) -> None:
        self._state = state

    def get_store(self, store_id: UUID) -> Store | None:
        return self._state.store if self._state.store.id == store_id else None

    def list_riders(
        self,
        *,
        store_id: UUID | None = None,
        limit: int = 200,
        cursor: str | None = None,
    ) -> tuple[list[Rider], str | None]:
        del limit, cursor
        items = [r for r in self._state.riders if store_id is None or r.store_id == store_id]
        return items, None


class _InMemoryPlans:
    def __init__(self, state: _InMemoryState) -> None:
        self._state = state

    def get_current(self, store_id: UUID) -> Plan | None:
        matching = [p for p in self._state.plans if p.store_id == store_id]
        return matching[-1] if matching else None

    def publish_next(self, plan: Plan, *, expected_version: int) -> None:
        current = self.get_current(plan.store_id)
        current_version = current.version if current is not None else 0
        assert current_version == expected_version
        assert plan.version == expected_version + 1
        self._state.plans.append(plan)


class _InMemoryJobs:
    def __init__(self, state: _InMemoryState) -> None:
        self._state = state

    def get(self, job_id: UUID) -> JobRecord | None:
        return self._state.jobs.get(job_id)

    def get_trigger(self, job_id: UUID) -> TriggerType:
        return self._state.job_triggers[job_id]

    def complete(
        self,
        *,
        job_id: UUID,
        worker_id: str,
        status: PlanStatus,
        result_plan_id: UUID | None = None,
        error_code: str | None = None,
        error_detail: str | None = None,
    ) -> None:
        del worker_id
        current = self._state.jobs[job_id]
        self._state.jobs[job_id] = JobRecord(
            id=current.id,
            store_id=current.store_id,
            job_type=current.job_type,
            status=status,
            idempotency_key=current.idempotency_key,
            expected_plan_version=current.expected_plan_version,
            created_at=current.created_at,
            updated_at=T0,
            attempts=current.attempts,
            result_plan_id=result_plan_id,
            error_code=error_code,
            error_detail=error_detail,
        )


class _InMemoryEvents:
    def __init__(self, state: _InMemoryState) -> None:
        self._state = state

    def append(self, event: EventEnvelope) -> int:
        self._state.events.append(event)
        return len(self._state.events)

    def latest_seq(self, *, store_id: UUID | None = None) -> int:
        del store_id
        return len(self._state.events)


class _InMemoryUoW:
    def __init__(self, state: _InMemoryState) -> None:
        self.orders = _InMemoryOrders(state)
        self.riders = _InMemoryRiders(state)
        self.plans = _InMemoryPlans(state)
        self.jobs = _InMemoryJobs(state)
        self.events = _InMemoryEvents(state)

    def __enter__(self) -> _InMemoryUoW:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        del exc_type, exc_value, traceback

    def commit(self) -> None:
        pass

    def rollback(self) -> None:
        pass


def _make_order(order_id: UUID, location: GeoPoint) -> Order:
    created = T0 - timedelta(minutes=2)
    return Order(
        id=order_id,
        store_id=STORE_ID,
        customer_location=location,
        created_at=created,
        ready_at=created + timedelta(minutes=1),
        promised_by=created + timedelta(minutes=30),
        items=(OrderItem(sku="SKU-1", name="Item", quantity=1, unit_weight_g=1000),),
        weight_g=1000,
    )


def test_plan_handler_publishes_heuristic_fallback_with_degraded_alert_and_event(
    caplog: pytest.LogCaptureFixture,
) -> None:
    state = _InMemoryState(orders=[_make_order(ORDER_1_ID, ORDER_1_LOC)])
    job = state.add_running_job(expected_plan_version=None)

    def failing_primary(_problem: DispatchProblem) -> DispatchPlan:
        raise TimeoutError("simulated solver timeout")

    handler = PlanHandler(
        unit_of_work_factory=lambda: _InMemoryUoW(state),  # type: ignore[arg-type,return-value]
        clock=_FixedClock(),
        travel_time_provider=InMemoryTravelTimeProvider(bounds=BOUNDS),
        fallback_config=FallbackLadderConfig(mode=FallbackMode.ORTOOLS_WITH_FALLBACK),
        primary_solver=failing_primary,
    )

    plan_logger = logging.getLogger("dispatchiq_worker.plan_handler")
    plan_logger.disabled = False
    with caplog.at_level(logging.WARNING, logger="dispatchiq_worker.plan_handler"):
        outcome = handler.handle(job, worker_id="worker-1")

    assert outcome.status is PlanStatus.DEGRADED
    assert len(state.plans) == 1
    published = state.plans[0]
    assert published.version == 1
    assert published.status is PlanStatus.DEGRADED
    assert published.degraded_reason is DegradedReason.HEURISTIC_FALLBACK
    assert published.solver_name == "nearest_available_rider"
    assert len(published.assignments) == 1
    assert len(state.events) == 1
    assert state.events[0].event_type is EventType.PLAN_PUBLISHED
    assert state.events[0].payload["status"] == PlanStatus.DEGRADED.value
    assert "dispatch_plan_degraded" in caplog.text


def test_plan_handler_retains_prior_plan_and_surfaces_dropped_order_when_all_solvers_fail(
    caplog: pytest.LogCaptureFixture,
) -> None:
    prior_id = uuid4()
    prior_plan = Plan(
        id=prior_id,
        store_id=STORE_ID,
        version=1,
        created_at=T0 - timedelta(minutes=3),
        trigger=TriggerType.SCHEDULED,
        status=PlanStatus.SUCCEEDED,
        solver_name="ortools_vrptw",
        solver_time_ms=12,
        objective=ObjectiveBreakdown(
            lateness_s=0,
            travel_time_s=90,
            unassigned_count=0,
            workload_imbalance_s=0,
            total_cost=90,
        ),
        input_event_watermark=0,
        assignments=(
            Assignment(
                plan_id=prior_id,
                plan_version=1,
                order_id=ORDER_1_ID,
                rider_id=RIDER_ID,
                sequence=1,
                planned_pickup_at=T0 + timedelta(seconds=30),
                planned_delivery_at=T0 + timedelta(seconds=90),
                explanation=AssignmentExplanation(marginal_cost_s=90, slack_s=1200),
            ),
        ),
    )
    state = _InMemoryState(
        orders=[_make_order(ORDER_1_ID, ORDER_1_LOC), _make_order(ORDER_2_ID, ORDER_2_LOC)],
        prior_plan=prior_plan,
    )
    job = state.add_running_job(expected_plan_version=1)

    def broken(_problem: DispatchProblem) -> DispatchPlan:
        raise RuntimeError("injected solver crash")

    handler = PlanHandler(
        unit_of_work_factory=lambda: _InMemoryUoW(state),  # type: ignore[arg-type,return-value]
        clock=_FixedClock(),
        travel_time_provider=InMemoryTravelTimeProvider(bounds=BOUNDS),
        fallback_config=FallbackLadderConfig(mode=FallbackMode.ORTOOLS_WITH_FALLBACK),
        primary_solver=broken,
        heuristic_solver=broken,
    )

    plan_logger = logging.getLogger("dispatchiq_worker.plan_handler")
    plan_logger.disabled = False
    with caplog.at_level(logging.WARNING, logger="dispatchiq_worker.plan_handler"):
        outcome = handler.handle(job, worker_id="worker-1")

    assert outcome.status is PlanStatus.DEGRADED
    # Prior v1 plan remains untouched in history; v2 surfaces retained assignments + dropped order.
    assert len(state.plans) == 2
    assert state.plans[0] == prior_plan
    retained = state.plans[1]
    assert retained.version == 2
    assert retained.status is PlanStatus.DEGRADED
    assert retained.degraded_reason is DegradedReason.PRIOR_PLAN_RETAINED
    assert [a.order_id for a in retained.assignments] == [ORDER_1_ID]
    assert [u.order_id for u in retained.unassigned_orders] == [ORDER_2_ID]
    assert retained.unassigned_orders[0].reason_code == "prior_plan_retained"
    assert len(state.events) == 1
    assert state.events[0].payload["version"] == 2
    assert state.events[0].payload["status"] == PlanStatus.DEGRADED.value
    assert "prior_plan_retained" in caplog.text


def test_plan_handler_raises_typed_error_without_publishing_when_no_prior_plan_exists() -> None:
    state = _InMemoryState(orders=[_make_order(ORDER_1_ID, ORDER_1_LOC)], prior_plan=None)
    job = state.add_running_job(expected_plan_version=None)

    def broken(_problem: DispatchProblem) -> DispatchPlan:
        raise RuntimeError("injected solver crash")

    handler = PlanHandler(
        unit_of_work_factory=lambda: _InMemoryUoW(state),  # type: ignore[arg-type,return-value]
        clock=_FixedClock(),
        travel_time_provider=InMemoryTravelTimeProvider(bounds=BOUNDS),
        fallback_config=FallbackLadderConfig(mode=FallbackMode.ORTOOLS_WITH_FALLBACK),
        primary_solver=broken,
        heuristic_solver=broken,
    )

    with pytest.raises(DispatchIQError) as exc_info:
        handler.handle(job, worker_id="worker-1")

    assert exc_info.value.code == "solver_fallback_exhausted"
    assert state.plans == []
    assert state.events == []
