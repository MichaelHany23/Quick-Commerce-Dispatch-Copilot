"""Replay tests for O04 rolling-horizon event handling, freeze, stability, and fallback."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, time, timedelta
from uuid import UUID, uuid4

import pytest
from dispatchiq_core.errors import InvalidTransition, StaleVersion
from dispatchiq_core.events import (
    AggregateType,
    EventEnvelope,
    EventType,
    OrderAcceptedPayload,
    OrderCancelledPayload,
    OrderCreatedPayload,
    OrderPickedUpPayload,
    PlanApplyConfirmedPayload,
    PlanReplanRequestedPayload,
    RiderStatusChangedPayload,
)
from dispatchiq_core.models import (
    ActorRef,
    ActorType,
    Assignment,
    AssignmentExplanation,
    DegradedReason,
    DispatchPlan,
    DispatchProblem,
    GeoPoint,
    ObjectiveBreakdown,
    OrderItem,
    OrderStatus,
    PlanStatus,
    Rider,
    RiderCapacity,
    RiderStatus,
    Store,
    TriggerType,
    VehicleType,
)
from dispatchiq_core.ports import TravelTimeMatrixResult
from dispatchiq_optimizer.fallback import FallbackBranch, FallbackLadderConfig, FallbackMode
from dispatchiq_optimizer.rolling_horizon import (
    RollingHorizonConfig,
    RollingHorizonState,
    coalesce_and_apply_events,
    run_rolling_horizon_cycle,
)

T0 = datetime(2026, 12, 13, 10, 0, tzinfo=UTC)
STORE_ID = UUID("00000000-0000-4000-8000-000000000020")
RIDER_A_ID = UUID("00000000-0000-4000-8000-000000000021")
RIDER_B_ID = UUID("00000000-0000-4000-8000-000000000022")
ORDER_1_ID = UUID("00000000-0000-4000-8000-000000000121")
ORDER_2_ID = UUID("00000000-0000-4000-8000-000000000122")
ORDER_3_ID = UUID("00000000-0000-4000-8000-000000000123")

STORE_LOC = GeoPoint(latitude=30.0444, longitude=31.2357)
RIDER_A_LOC = GeoPoint(latitude=30.0450, longitude=31.2360)
RIDER_B_LOC = GeoPoint(latitude=30.0600, longitude=31.2500)
RIDER_B_CLOSE_LOC = GeoPoint(latitude=30.0445, longitude=31.2358)
ORDER_1_LOC = GeoPoint(latitude=30.0480, longitude=31.2390)
ORDER_2_LOC = GeoPoint(latitude=30.0520, longitude=31.2420)
ORDER_3_LOC = GeoPoint(latitude=30.0550, longitude=31.2450)


class _DeterministicTravelProvider:
    """Simple Manhattan-scaled deterministic travel-time provider for replay tests."""

    def compute_matrix(self, locations: Sequence[GeoPoint]) -> TravelTimeMatrixResult:
        rows: list[tuple[int | None, ...]] = []
        for origin in locations:
            row: list[int | None] = []
            for dest in locations:
                if origin == dest:
                    row.append(0)
                else:
                    dist_deg = abs(origin.latitude - dest.latitude) + abs(
                        origin.longitude - dest.longitude
                    )
                    row.append(max(10, int(round(dist_deg * 20_000))))
            rows.append(tuple(row))
        return TravelTimeMatrixResult(
            matrix_s=tuple(rows),
            source_name="test_manhattan",
            source_version="1",
        )


def _initial_state() -> RollingHorizonState:
    store = Store(
        id=STORE_ID,
        name="Maadi Store",
        location=STORE_LOC,
        opens_at=time(8, 0),
        closes_at=time(23, 0),
        prep_time_s=0,
    )
    riders = (
        Rider(
            id=RIDER_A_ID,
            store_id=STORE_ID,
            vehicle_type=VehicleType.SCOOTER,
            capacity=RiderCapacity(max_orders=4, max_weight_g=10_000),
            shift_start=T0 - timedelta(hours=1),
            shift_end=T0 + timedelta(hours=5),
            status=RiderStatus.AVAILABLE,
            current_location=RIDER_A_LOC,
        ),
        Rider(
            id=RIDER_B_ID,
            store_id=STORE_ID,
            vehicle_type=VehicleType.SCOOTER,
            capacity=RiderCapacity(max_orders=4, max_weight_g=10_000),
            shift_start=T0 - timedelta(hours=1),
            shift_end=T0 + timedelta(hours=5),
            status=RiderStatus.AVAILABLE,
            current_location=RIDER_B_LOC,
        ),
    )
    return RollingHorizonState(store=store, riders=riders, orders=())


def _order_created_event(
    order_id: UUID,
    location: GeoPoint,
    *,
    occurred_at: datetime,
    idempotency_key: str,
    event_id: UUID | None = None,
) -> EventEnvelope:
    payload = OrderCreatedPayload(
        order_id=order_id,
        store_id=STORE_ID,
        customer_location=location,
        created_at=occurred_at,
        ready_at=occurred_at + timedelta(minutes=1),
        promised_by=occurred_at + timedelta(minutes=30),
        items=(OrderItem(sku="SKU-1", name="Item", quantity=1, unit_weight_g=1000),),
        weight_g=1000,
    )
    return EventEnvelope(
        event_id=event_id if event_id is not None else uuid4(),
        event_type=EventType.ORDER_CREATED,
        aggregate_type=AggregateType.ORDER,
        aggregate_id=order_id,
        occurred_at=occurred_at,
        received_at=occurred_at,
        idempotency_key=idempotency_key,
        actor=ActorRef(type=ActorType.SIMULATOR, id="sim"),
        payload=payload.model_dump(mode="json"),
    )


def _order_accepted_event(order_id: UUID, *, occurred_at: datetime, key: str) -> EventEnvelope:
    payload = OrderAcceptedPayload(order_id=order_id, store_id=STORE_ID, accepted_at=occurred_at)
    return EventEnvelope(
        event_id=uuid4(),
        event_type=EventType.ORDER_ACCEPTED,
        aggregate_type=AggregateType.ORDER,
        aggregate_id=order_id,
        occurred_at=occurred_at,
        received_at=occurred_at,
        idempotency_key=key,
        actor=ActorRef(type=ActorType.WORKER, id="worker-1"),
        payload=payload.model_dump(mode="json"),
    )


def _order_picked_up_event(
    order_id: UUID,
    rider_id: UUID,
    plan_id: UUID,
    *,
    occurred_at: datetime,
    key: str,
) -> EventEnvelope:
    payload = OrderPickedUpPayload(
        order_id=order_id,
        rider_id=rider_id,
        plan_id=plan_id,
        picked_up_at=occurred_at,
    )
    return EventEnvelope(
        event_id=uuid4(),
        event_type=EventType.ORDER_PICKED_UP,
        aggregate_type=AggregateType.ORDER,
        aggregate_id=order_id,
        occurred_at=occurred_at,
        received_at=occurred_at,
        idempotency_key=key,
        actor=ActorRef(type=ActorType.WORKER, id="worker-1"),
        payload=payload.model_dump(mode="json"),
    )


def _order_cancelled_event(
    order_id: UUID,
    *,
    previous_status: OrderStatus,
    occurred_at: datetime,
    key: str,
) -> EventEnvelope:
    payload = OrderCancelledPayload(
        order_id=order_id,
        store_id=STORE_ID,
        previous_status=previous_status,
        reason="Customer requested cancel",
    )
    return EventEnvelope(
        event_id=uuid4(),
        event_type=EventType.ORDER_CANCELLED,
        aggregate_type=AggregateType.ORDER,
        aggregate_id=order_id,
        occurred_at=occurred_at,
        received_at=occurred_at,
        idempotency_key=key,
        actor=ActorRef(type=ActorType.USER, id="dispatcher-1"),
        payload=payload.model_dump(mode="json"),
    )


def test_picked_up_orders_are_frozen_and_never_dropped_or_reassigned() -> None:
    provider = _DeterministicTravelProvider()
    config = RollingHorizonConfig(
        solver_time_limit_ms=100,
        fallback_config=FallbackLadderConfig(mode=FallbackMode.ORTOOLS_WITH_FALLBACK),
    )

    # Cycle 1: ingest ORDER_1; RIDER_A is much closer to store and gets ORDER_1.
    e_create_1 = _order_created_event(
        ORDER_1_ID,
        ORDER_1_LOC,
        occurred_at=T0 - timedelta(minutes=2),
        idempotency_key="order-1-created",
    )
    r1 = run_rolling_horizon_cycle(
        _initial_state(),
        decision_time=T0,
        events=[(10, e_create_1)],
        travel_time_provider=provider,
        config=config,
    )
    assert r1.published_plan is not None
    assert r1.published_plan.version == 1
    assert r1.published_plan.input_event_watermark == 10
    assert r1.published_plan.assignments[0].order_id == ORDER_1_ID
    assert r1.published_plan.assignments[0].rider_id == RIDER_A_ID

    # Cycle 2: ORDER_1 is accepted & picked up (becomes frozen), ORDER_2 arrives,
    # and RIDER_B moves right next to the store. ORDER_1 MUST stay frozen on RIDER_A.
    e_accept_1 = _order_accepted_event(
        ORDER_1_ID,
        occurred_at=T0 + timedelta(seconds=10),
        key="order-1-accepted",
    )
    e_pickup_1 = _order_picked_up_event(
        ORDER_1_ID,
        RIDER_A_ID,
        r1.published_plan.id,
        occurred_at=T0 + timedelta(seconds=30),
        key="order-1-picked-up",
    )
    e_create_2 = _order_created_event(
        ORDER_2_ID,
        ORDER_2_LOC,
        occurred_at=T0 + timedelta(seconds=40),
        idempotency_key="order-2-created",
    )
    r2 = run_rolling_horizon_cycle(
        r1.state,
        decision_time=T0 + timedelta(minutes=1),
        events=[(11, e_accept_1), (12, e_pickup_1), (13, e_create_2)],
        rider_positions={RIDER_B_ID: RIDER_B_CLOSE_LOC},
        travel_time_provider=provider,
        config=config,
    )

    assert r2.published_plan is not None
    assert r2.published_plan.version == 2
    assert r2.published_plan.input_event_watermark == 13
    by_order = {a.order_id: a.rider_id for a in r2.published_plan.assignments}
    assert by_order[ORDER_1_ID] == RIDER_A_ID
    assert ORDER_2_ID in by_order
    assert r2.plan_diff.frozen_order_ids == (ORDER_1_ID,)
    assert r2.plan_diff.added_order_ids == (ORDER_2_ID,)
    assert r2.plan_diff.reassigned_orders == ()

    # Attempting to cancel an already picked-up order is rejected with InvalidTransition.
    e_bad_cancel = _order_cancelled_event(
        ORDER_1_ID,
        previous_status=OrderStatus.PICKED_UP,
        occurred_at=T0 + timedelta(minutes=2),
        key="order-1-bad-cancel",
    )
    with pytest.raises(InvalidTransition):
        coalesce_and_apply_events(r2.state, [(14, e_bad_cancel)])


def test_duplicate_events_are_idempotent_and_burst_coalescing_tracks_watermark() -> None:
    provider = _DeterministicTravelProvider()
    config = RollingHorizonConfig(solver_time_limit_ms=100)

    shared_id = uuid4()
    e1 = _order_created_event(
        ORDER_1_ID,
        ORDER_1_LOC,
        occurred_at=T0 - timedelta(minutes=2),
        idempotency_key="dup-key-1",
        event_id=shared_id,
    )
    e1_same_id = _order_created_event(
        ORDER_1_ID,
        ORDER_1_LOC,
        occurred_at=T0 - timedelta(minutes=2),
        idempotency_key="dup-key-1-other",
        event_id=shared_id,
    )
    e1_same_key = _order_created_event(
        ORDER_1_ID,
        ORDER_1_LOC,
        occurred_at=T0 - timedelta(minutes=2),
        idempotency_key="dup-key-1",
    )
    e2 = _order_created_event(
        ORDER_2_ID,
        ORDER_2_LOC,
        occurred_at=T0 - timedelta(minutes=1),
        idempotency_key="order-2-key",
    )
    e2_cancel = _order_cancelled_event(
        ORDER_2_ID,
        previous_status=OrderStatus.CREATED,
        occurred_at=T0 - timedelta(seconds=30),
        key="order-2-cancel",
    )

    result = run_rolling_horizon_cycle(
        _initial_state(),
        decision_time=T0,
        events=[(1, e1), (2, e1_same_id), (3, e1_same_key), (4, e2), (5, e2_cancel)],
        travel_time_provider=provider,
        config=config,
    )

    assert len(result.batch.applied_events) == 3
    assert len(result.batch.duplicate_event_ids) == 2
    assert result.batch.selected_trigger is TriggerType.ORDER_CANCELLED
    assert result.batch.input_event_watermark == 5
    assert result.published_plan is not None
    assert [a.order_id for a in result.published_plan.assignments] == [ORDER_1_ID]

    # Replaying the exact same event batch again is a no-op with zero duplicate mutations.
    replay = run_rolling_horizon_cycle(
        result.state,
        decision_time=T0 + timedelta(seconds=15),
        events=[(1, e1), (4, e2), (5, e2_cancel)],
        travel_time_provider=provider,
        config=config,
    )
    assert replay.batch.applied_events == ()
    assert len(replay.batch.duplicate_event_ids) == 3
    assert replay.published_plan is None
    assert replay.retained_without_churn is True
    assert replay.state.current_plan == result.published_plan


def test_stale_plan_confirm_and_stale_mutations_raise_stale_version() -> None:
    provider = _DeterministicTravelProvider()
    e1 = _order_created_event(
        ORDER_1_ID,
        ORDER_1_LOC,
        occurred_at=T0 - timedelta(minutes=2),
        idempotency_key="stale-order-1",
    )
    r1 = run_rolling_horizon_cycle(
        _initial_state(),
        decision_time=T0,
        events=[(1, e1)],
        travel_time_provider=provider,
        config=RollingHorizonConfig(solver_time_limit_ms=100),
    )
    assert r1.published_plan is not None
    assert r1.published_plan.version == 1

    # Stale plan.apply_confirmed referencing version 0 when current is 1 -> StaleVersion.
    stale_confirm = EventEnvelope(
        event_id=uuid4(),
        event_type=EventType.PLAN_APPLY_CONFIRMED,
        aggregate_type=AggregateType.PLAN,
        aggregate_id=r1.published_plan.id,
        occurred_at=T0 + timedelta(seconds=5),
        received_at=T0 + timedelta(seconds=5),
        idempotency_key="stale-confirm-1",
        actor=ActorRef(type=ActorType.USER, id="dispatcher-1"),
        payload=PlanApplyConfirmedPayload(
            proposal_id=uuid4(),
            job_id=uuid4(),
            store_id=STORE_ID,
            expected_plan_version=0,
            audit_id=uuid4(),
        ).model_dump(mode="json"),
    )
    with pytest.raises(StaleVersion):
        coalesce_and_apply_events(r1.state, [(2, stale_confirm)])

    # Stale rider.status_changed referencing version 0 when current is 1 -> StaleVersion.
    stale_rider_status = EventEnvelope(
        event_id=uuid4(),
        event_type=EventType.RIDER_STATUS_CHANGED,
        aggregate_type=AggregateType.RIDER,
        aggregate_id=RIDER_A_ID,
        occurred_at=T0 + timedelta(seconds=6),
        received_at=T0 + timedelta(seconds=6),
        idempotency_key="stale-rider-1",
        actor=ActorRef(type=ActorType.USER, id="dispatcher-1"),
        payload=RiderStatusChangedPayload(
            rider_id=RIDER_A_ID,
            store_id=STORE_ID,
            previous_status=RiderStatus.AVAILABLE,
            new_status=RiderStatus.UNAVAILABLE,
            expected_plan_version=0,
        ).model_dump(mode="json"),
    )
    with pytest.raises(StaleVersion):
        coalesce_and_apply_events(r1.state, [(3, stale_rider_status)])

    # Stale plan.replan_requested with expected_plan_version=None when v1 exists -> StaleVersion.
    stale_replan = EventEnvelope(
        event_id=uuid4(),
        event_type=EventType.PLAN_REPLAN_REQUESTED,
        aggregate_type=AggregateType.PLAN,
        aggregate_id=uuid4(),
        occurred_at=T0 + timedelta(seconds=7),
        received_at=T0 + timedelta(seconds=7),
        idempotency_key="stale-replan-null",
        actor=ActorRef(type=ActorType.USER, id="dispatcher-1"),
        payload=PlanReplanRequestedPayload(
            job_id=uuid4(),
            store_id=STORE_ID,
            trigger=TriggerType.MANUAL_REPLAN,
            expected_plan_version=None,
        ).model_dump(mode="json"),
    )
    with pytest.raises(StaleVersion):
        coalesce_and_apply_events(r1.state, [(4, stale_replan)])


def test_near_equal_cycle_does_not_churn_without_clearing_improvement_threshold() -> None:
    provider = _DeterministicTravelProvider()
    e1 = _order_created_event(
        ORDER_1_ID,
        ORDER_1_LOC,
        occurred_at=T0 - timedelta(minutes=2),
        idempotency_key="churn-order-1",
    )

    def assign_to_rider(rider_id: UUID, total_cost: int) -> DispatchPlan:
        plan_id = uuid4()
        return DispatchPlan(
            store_id=STORE_ID,
            based_on_plan_version=0,
            solver_name="ortools_vrptw",
            solver_time_ms=5,
            status=PlanStatus.SUCCEEDED,
            assignments=(
                Assignment(
                    plan_id=plan_id,
                    plan_version=1,
                    order_id=ORDER_1_ID,
                    rider_id=rider_id,
                    sequence=1,
                    planned_pickup_at=T0 + timedelta(seconds=30),
                    planned_delivery_at=T0 + timedelta(seconds=90),
                    explanation=AssignmentExplanation(marginal_cost_s=total_cost, slack_s=1200),
                ),
            ),
            objective=ObjectiveBreakdown(
                lateness_s=0,
                travel_time_s=total_cost,
                unassigned_count=0,
                workload_imbalance_s=0,
                total_cost=total_cost,
            ),
        )

    config = RollingHorizonConfig(
        stability_penalty=100,
        min_improvement_threshold=50,
    )

    # Cycle 1: assign ORDER_1 to RIDER_A at cost 500.
    r1 = run_rolling_horizon_cycle(
        _initial_state(),
        decision_time=T0,
        events=[(1, e1)],
        travel_time_provider=provider,
        config=config,
        primary_solver=lambda _p: assign_to_rider(RIDER_A_ID, 500),
    )
    assert r1.published_plan is not None
    assert r1.published_plan.version == 1

    # Cycle 2: manual replan proposes RIDER_B at cost 420 (raw gain 80, minus 100 stability
    # penalty = -20 < 50 threshold). Must NOT churn!
    replan_v1 = EventEnvelope(
        event_id=uuid4(),
        event_type=EventType.PLAN_REPLAN_REQUESTED,
        aggregate_type=AggregateType.PLAN,
        aggregate_id=uuid4(),
        occurred_at=T0 + timedelta(seconds=30),
        received_at=T0 + timedelta(seconds=30),
        idempotency_key="replan-near-equal",
        actor=ActorRef(type=ActorType.USER, id="dispatcher-1"),
        payload=PlanReplanRequestedPayload(
            job_id=uuid4(),
            store_id=STORE_ID,
            trigger=TriggerType.MANUAL_REPLAN,
            expected_plan_version=1,
        ).model_dump(mode="json"),
    )
    r2 = run_rolling_horizon_cycle(
        r1.state,
        decision_time=T0 + timedelta(seconds=30),
        events=[(2, replan_v1)],
        travel_time_provider=provider,
        config=config,
        primary_solver=lambda _p: assign_to_rider(RIDER_B_ID, 420),
    )
    assert r2.retained_without_churn is True
    assert r2.published_plan is None
    assert r2.stability_penalty_cost == 100
    assert r2.plan_diff.churn_count == 0
    assert r2.state.current_plan == r1.published_plan

    # Cycle 3: RIDER_B now offers cost 300 (raw gain 200, minus 100 stability = 100 >= 50).
    # Reassignment IS justified and published as v2 with explicit PlanDiff!
    replan_better = EventEnvelope(
        event_id=uuid4(),
        event_type=EventType.PLAN_REPLAN_REQUESTED,
        aggregate_type=AggregateType.PLAN,
        aggregate_id=uuid4(),
        occurred_at=T0 + timedelta(seconds=60),
        received_at=T0 + timedelta(seconds=60),
        idempotency_key="replan-big-gain",
        actor=ActorRef(type=ActorType.USER, id="dispatcher-1"),
        payload=PlanReplanRequestedPayload(
            job_id=uuid4(),
            store_id=STORE_ID,
            trigger=TriggerType.MANUAL_REPLAN,
            expected_plan_version=1,
        ).model_dump(mode="json"),
    )
    r3 = run_rolling_horizon_cycle(
        r2.state,
        decision_time=T0 + timedelta(seconds=60),
        events=[(3, replan_better)],
        travel_time_provider=provider,
        config=config,
        primary_solver=lambda _p: assign_to_rider(RIDER_B_ID, 300),
    )
    assert r3.retained_without_churn is False
    assert r3.published_plan is not None
    assert r3.published_plan.version == 2
    assert r3.plan_diff.reassigned_orders == ((ORDER_1_ID, RIDER_A_ID, RIDER_B_ID),)
    assert r3.plan_diff.churn_count == 1
    assert r3.stability_penalty_cost == 100


def test_rolling_horizon_retains_prior_plan_when_all_solvers_fail() -> None:
    provider = _DeterministicTravelProvider()
    e1 = _order_created_event(
        ORDER_1_ID,
        ORDER_1_LOC,
        occurred_at=T0 - timedelta(minutes=2),
        idempotency_key="rf-order-1",
    )
    r1 = run_rolling_horizon_cycle(
        _initial_state(),
        decision_time=T0,
        events=[(1, e1)],
        travel_time_provider=provider,
        config=RollingHorizonConfig(solver_time_limit_ms=100),
    )
    assert r1.published_plan is not None

    # Cycle 2: ORDER_3 arrives, and both primary + heuristic fail -> PRIOR_PLAN_RETAINED.
    e3 = _order_created_event(
        ORDER_3_ID,
        ORDER_3_LOC,
        occurred_at=T0 + timedelta(seconds=20),
        idempotency_key="rf-order-3",
    )

    def broken(_p: DispatchProblem) -> DispatchPlan:
        raise RuntimeError("injected solver failure")

    r2 = run_rolling_horizon_cycle(
        r1.state,
        decision_time=T0 + timedelta(seconds=30),
        events=[(2, e3)],
        travel_time_provider=provider,
        config=RollingHorizonConfig(solver_time_limit_ms=100),
        primary_solver=broken,
        heuristic_solver=broken,
    )
    assert r2.fallback_outcome is not None
    assert r2.fallback_outcome.branch is FallbackBranch.PRIOR_PLAN_RETAINED
    assert r2.published_plan is not None
    assert r2.published_plan.version == 2
    assert r2.published_plan.status is PlanStatus.DEGRADED
    assert r2.published_plan.degraded_reason is DegradedReason.PRIOR_PLAN_RETAINED
    assert r2.published_plan.input_event_watermark == 2
    assert [a.order_id for a in r2.published_plan.assignments] == [ORDER_1_ID]
    assert [u.order_id for u in r2.published_plan.unassigned_orders] == [ORDER_3_ID]
