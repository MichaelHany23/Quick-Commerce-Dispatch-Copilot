"""Focused hand-calculated tests for deterministic baseline dispatch algorithms."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from uuid import NAMESPACE_URL, UUID, uuid5

from dispatchiq_core.geo import H3_RESOLUTION, point_to_h3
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
    PlanStatus,
    Rider,
    RiderCapacity,
    RiderRoute,
    RiderStatus,
    RouteStop,
    SolverConfig,
    StopAction,
    Store,
    VehicleType,
)
from dispatchiq_optimizer.baseline import fixed_zone_fcfs, nearest_available_rider

T0 = datetime(2026, 12, 13, 10, 0, tzinfo=UTC)

STORE_ID = UUID("00000000-0000-4000-8000-000000000000")
RIDER_A_ID = UUID("00000000-0000-4000-8000-000000000001")
RIDER_B_ID = UUID("00000000-0000-4000-8000-000000000002")
ORDER_1_ID = UUID("00000000-0000-4000-8000-000000000101")
ORDER_2_ID = UUID("00000000-0000-4000-8000-000000000102")
FROZEN_ORDER_ID = UUID("00000000-0000-4000-8000-000000000201")
MISSING_ORDER_ID = UUID("00000000-0000-4000-8000-000000000202")
FROZEN_PLAN_ID = UUID("00000000-0000-4000-8000-000000009001")

# These main-zone points all resolve to the same H3 resolution-8 cell.
STORE_LOC = GeoPoint(latitude=30.0444, longitude=31.2357)
RIDER_A_LOC = GeoPoint(latitude=30.0445, longitude=31.2358)
RIDER_B_LOC = GeoPoint(latitude=30.0446, longitude=31.2359)
ORDER_1_LOC = GeoPoint(latitude=30.0447, longitude=31.2360)
ORDER_2_LOC = GeoPoint(latitude=30.0448, longitude=31.2361)
FROZEN_ORDER_LOC = GeoPoint(latitude=30.0449, longitude=31.2362)
FAR_RIDER_LOC = GeoPoint(latitude=30.1000, longitude=31.3000)


def _store() -> Store:
    return Store(
        id=STORE_ID,
        name="Test Dark Store",
        location=STORE_LOC,
        opens_at=time(0, 0),
        closes_at=time(23, 59),
        prep_time_s=0,
    )


def _rider(
    rider_id: UUID,
    location: GeoPoint,
    *,
    capacity: RiderCapacity | None = None,
    status: RiderStatus = RiderStatus.AVAILABLE,
    shift_start: datetime = T0 - timedelta(hours=1),
    shift_end: datetime = T0 + timedelta(hours=4),
    store_id: UUID = STORE_ID,
) -> Rider:
    if capacity is None:
        capacity = RiderCapacity(max_orders=5, max_weight_g=10_000)
    return Rider(
        id=rider_id,
        store_id=store_id,
        vehicle_type=VehicleType.SCOOTER,
        capacity=capacity,
        shift_start=shift_start,
        shift_end=shift_end,
        status=status,
        current_location=location,
    )


def _order(
    order_id: UUID,
    location: GeoPoint,
    *,
    weight_g: int = 1000,
    created_at: datetime | None = None,
    promised_by: datetime | None = None,
) -> Order:
    created = created_at if created_at is not None else T0 - timedelta(minutes=5)
    promised = promised_by if promised_by is not None else created + timedelta(minutes=30)
    return Order(
        id=order_id,
        store_id=STORE_ID,
        customer_location=location,
        created_at=created,
        ready_at=created + timedelta(minutes=1),
        promised_by=promised,
        items=(
            OrderItem(
                sku="sku-1",
                name="Test item",
                quantity=1,
                unit_weight_g=weight_g,
            ),
        ),
        weight_g=weight_g,
    )


def _matrix(
    size: int,
    entries: list[tuple[int, int, int | None]],
) -> tuple[tuple[int | None, ...], ...]:
    rows: list[list[int | None]] = [[None] * size for _ in range(size)]
    for row, col, value in entries:
        rows[row][col] = value
    return tuple(tuple(row) for row in rows)


def _problem(
    *,
    locations: tuple[GeoPoint, ...],
    matrix: tuple[tuple[int | None, ...], ...],
    riders: tuple[Rider, ...],
    orders: tuple[Order, ...],
    frozen_assignments: tuple[Assignment, ...] = (),
    current_plan_version: int = 0,
    decision_time: datetime = T0,
    solver_config: SolverConfig | None = None,
) -> DispatchProblem:
    return DispatchProblem(
        decision_time=decision_time,
        store=_store(),
        riders=riders,
        orders=orders,
        frozen_assignments=frozen_assignments,
        matrix_locations=locations,
        travel_time_matrix_s=matrix,
        current_plan_version=current_plan_version,
        solver_config=solver_config if solver_config is not None else SolverConfig(),
    )


def _assert_unassigned(
    plan: DispatchPlan,
    order_id: UUID,
    reason_code: str,
) -> None:
    assert len(plan.unassigned_orders) == 1
    reason = plan.unassigned_orders[0]
    assert reason.order_id == order_id
    assert reason.reason_code == reason_code
    assert str(order_id) in reason.detail
    assert reason_code in reason.detail
    assert len(reason.detail) <= 256
    assert plan.assignments == ()
    assert plan.routes == ()


def test_nearest_assigns_closer_available_rider() -> None:
    # Locations: 0=store, 1=rider A, 2=rider B, 3=order 1.
    problem = _problem(
        locations=(STORE_LOC, RIDER_A_LOC, RIDER_B_LOC, ORDER_1_LOC),
        matrix=_matrix(4, [(1, 3, 300), (2, 3, 120)]),
        riders=(
            _rider(RIDER_A_ID, RIDER_A_LOC),
            _rider(RIDER_B_ID, RIDER_B_LOC),
        ),
        orders=(_order(ORDER_1_ID, ORDER_1_LOC),),
    )

    plan = nearest_available_rider(problem)
    promised_by = problem.orders[0].promised_by
    expected_delivery = T0 + timedelta(seconds=240)

    assert plan.status is PlanStatus.SUCCEEDED
    assert plan.degraded_reason is None
    assert plan.solver_name == "nearest_available_rider"
    assert plan.solver_time_ms == 0
    assert len(plan.assignments) == 1
    assignment = plan.assignments[0]
    assert assignment.order_id == ORDER_1_ID
    assert assignment.rider_id == RIDER_B_ID
    assert assignment.sequence == 1
    assert assignment.planned_pickup_at == T0 + timedelta(seconds=120)
    assert assignment.planned_delivery_at == expected_delivery
    assert assignment.explanation.marginal_cost_s == 120
    assert assignment.explanation.next_best_rider_id == RIDER_A_ID
    assert assignment.explanation.slack_s == int((promised_by - expected_delivery).total_seconds())
    assert assignment.explanation.binding_constraints == ()
    assert plan.routes == (
        RiderRoute(
            rider_id=RIDER_B_ID,
            stops=(
                RouteStop(
                    order_id=ORDER_1_ID,
                    action=StopAction.PICKUP,
                    matrix_index=2,
                    planned_at=T0 + timedelta(seconds=120),
                    frozen=False,
                ),
                RouteStop(
                    order_id=ORDER_1_ID,
                    action=StopAction.DELIVERY,
                    matrix_index=3,
                    planned_at=expected_delivery,
                    frozen=False,
                ),
            ),
        ),
    )
    assert plan.unassigned_orders == ()
    assert plan.objective == ObjectiveBreakdown(
        lateness_s=0,
        travel_time_s=240,
        unassigned_count=0,
        workload_imbalance_s=0,
        total_cost=240,
    )


def test_nearest_tie_breaks_riders_by_uuid() -> None:
    # Locations: 0=store, 1=rider B, 2=rider A, 3=order 1.
    problem = _problem(
        locations=(STORE_LOC, RIDER_B_LOC, RIDER_A_LOC, ORDER_1_LOC),
        matrix=_matrix(4, [(1, 3, 200), (2, 3, 200)]),
        riders=(
            _rider(RIDER_B_ID, RIDER_B_LOC),
            _rider(RIDER_A_ID, RIDER_A_LOC),
        ),
        orders=(_order(ORDER_1_ID, ORDER_1_LOC),),
    )

    plan = nearest_available_rider(problem)
    assert len(plan.assignments) == 1
    assignment = plan.assignments[0]
    assert assignment.rider_id == RIDER_A_ID
    assert assignment.explanation.marginal_cost_s == 200
    assert assignment.explanation.next_best_rider_id == RIDER_B_ID


def test_capacity_max_orders_blocks_assignment() -> None:
    rider_a = _rider(
        RIDER_A_ID,
        RIDER_A_LOC,
        capacity=RiderCapacity(max_orders=1, max_weight_g=10_000),
    )
    # Locations: 0=store, 1=rider A, 2=order 1, 3=order 2.
    problem = _problem(
        locations=(STORE_LOC, RIDER_A_LOC, ORDER_1_LOC, ORDER_2_LOC),
        matrix=_matrix(4, [(1, 2, 100), (1, 3, 100)]),
        riders=(rider_a,),
        orders=(
            _order(ORDER_1_ID, ORDER_1_LOC, created_at=T0 - timedelta(minutes=10)),
            _order(ORDER_2_ID, ORDER_2_LOC),
        ),
    )

    plan = nearest_available_rider(problem)
    assert len(plan.assignments) == 1
    assert plan.assignments[0].order_id == ORDER_1_ID
    assert len(plan.unassigned_orders) == 1
    reason = plan.unassigned_orders[0]
    assert reason.order_id == ORDER_2_ID
    assert reason.reason_code == "rider_at_max_orders"
    assert str(ORDER_2_ID) in reason.detail
    assert len(reason.detail) <= 256
    assert plan.status is PlanStatus.DEGRADED
    assert plan.degraded_reason is DegradedReason.HEURISTIC_FALLBACK
    assert plan.objective.unassigned_count == 1
    assert plan.objective.travel_time_s == 200


def test_capacity_max_weight_g_blocks_assignment() -> None:
    rider_a = _rider(
        RIDER_A_ID,
        RIDER_A_LOC,
        capacity=RiderCapacity(max_orders=5, max_weight_g=1500),
    )
    problem = _problem(
        locations=(STORE_LOC, RIDER_A_LOC, ORDER_1_LOC, ORDER_2_LOC),
        matrix=_matrix(4, [(1, 2, 100), (1, 3, 100)]),
        riders=(rider_a,),
        orders=(
            _order(
                ORDER_1_ID,
                ORDER_1_LOC,
                weight_g=1000,
                created_at=T0 - timedelta(minutes=10),
            ),
            _order(ORDER_2_ID, ORDER_2_LOC, weight_g=600),
        ),
    )

    plan = nearest_available_rider(problem)
    assert len(plan.assignments) == 1
    assert plan.assignments[0].order_id == ORDER_1_ID
    assert len(plan.unassigned_orders) == 1
    reason = plan.unassigned_orders[0]
    assert reason.order_id == ORDER_2_ID
    assert reason.reason_code == "rider_at_max_weight_g"
    assert plan.status is PlanStatus.DEGRADED
    assert plan.degraded_reason is DegradedReason.HEURISTIC_FALLBACK


def test_unavailable_rider_is_ignored() -> None:
    rider_a = _rider(
        RIDER_A_ID,
        RIDER_A_LOC,
        status=RiderStatus.UNAVAILABLE,
    )
    # Locations: 0=store, 1=rider A, 2=order 1.
    problem = _problem(
        locations=(STORE_LOC, RIDER_A_LOC, ORDER_1_LOC),
        matrix=_matrix(3, [(1, 2, 100)]),
        riders=(rider_a,),
        orders=(_order(ORDER_1_ID, ORDER_1_LOC),),
    )

    plan = nearest_available_rider(problem)
    _assert_unassigned(plan, ORDER_1_ID, "rider_not_available")
    assert plan.status is PlanStatus.DEGRADED
    assert plan.degraded_reason is DegradedReason.HEURISTIC_FALLBACK


def test_rider_outside_decision_time_shift_is_ignored() -> None:
    rider_a = _rider(
        RIDER_A_ID,
        RIDER_A_LOC,
        shift_start=T0 + timedelta(seconds=1),
        shift_end=T0 + timedelta(hours=4),
    )
    problem = _problem(
        locations=(STORE_LOC, RIDER_A_LOC, ORDER_1_LOC),
        matrix=_matrix(3, [(1, 2, 100)]),
        riders=(rider_a,),
        orders=(_order(ORDER_1_ID, ORDER_1_LOC),),
    )

    plan = nearest_available_rider(problem)
    _assert_unassigned(plan, ORDER_1_ID, "rider_outside_shift")


def test_rider_whose_delivery_exceeds_shift_end_is_ignored() -> None:
    rider_a = _rider(
        RIDER_A_ID,
        RIDER_A_LOC,
        shift_end=T0 + timedelta(seconds=180),
    )
    problem = _problem(
        locations=(STORE_LOC, RIDER_A_LOC, ORDER_1_LOC),
        matrix=_matrix(3, [(1, 2, 120)]),
        riders=(rider_a,),
        orders=(_order(ORDER_1_ID, ORDER_1_LOC),),
    )

    plan = nearest_available_rider(problem)
    _assert_unassigned(plan, ORDER_1_ID, "rider_outside_shift")


def test_unreachable_none_pair_produces_explicit_reason() -> None:
    problem = _problem(
        locations=(STORE_LOC, RIDER_A_LOC, ORDER_1_LOC),
        matrix=_matrix(3, [(1, 2, None)]),
        riders=(_rider(RIDER_A_ID, RIDER_A_LOC),),
        orders=(_order(ORDER_1_ID, ORDER_1_LOC),),
    )

    plan = nearest_available_rider(problem)
    _assert_unassigned(plan, ORDER_1_ID, "unreachable_pair")


def test_missing_order_matrix_location_produces_documented_reason() -> None:
    # Order customer location is not present in matrix_locations.
    problem = _problem(
        locations=(STORE_LOC, RIDER_A_LOC),
        matrix=_matrix(2, []),
        riders=(_rider(RIDER_A_ID, RIDER_A_LOC),),
        orders=(_order(ORDER_1_ID, ORDER_1_LOC),),
    )

    plan = nearest_available_rider(problem)
    _assert_unassigned(plan, ORDER_1_ID, "order_location_missing_from_matrix")


def test_missing_rider_matrix_location_produces_documented_reason() -> None:
    # Rider current location is not present in matrix_locations.
    problem = _problem(
        locations=(STORE_LOC, ORDER_1_LOC),
        matrix=_matrix(2, []),
        riders=(_rider(RIDER_A_ID, RIDER_A_LOC),),
        orders=(_order(ORDER_1_ID, ORDER_1_LOC),),
    )

    plan = nearest_available_rider(problem)
    _assert_unassigned(plan, ORDER_1_ID, "rider_location_missing_from_matrix")


def test_frozen_assignment_preserved_and_counted_against_capacity() -> None:
    frozen = Assignment(
        plan_id=FROZEN_PLAN_ID,
        plan_version=3,
        order_id=FROZEN_ORDER_ID,
        rider_id=RIDER_A_ID,
        sequence=2,
        planned_pickup_at=T0 - timedelta(minutes=5),
        planned_delivery_at=T0 + timedelta(minutes=30),
        explanation=AssignmentExplanation(
            marginal_cost_s=50,
            next_best_rider_id=None,
            slack_s=0,
            binding_constraints=("promised_by",),
        ),
    )
    rider_a = _rider(
        RIDER_A_ID,
        RIDER_A_LOC,
        capacity=RiderCapacity(max_orders=1, max_weight_g=10_000),
    )
    rider_b = _rider(
        RIDER_B_ID,
        RIDER_B_LOC,
        capacity=RiderCapacity(max_orders=5, max_weight_g=10_000),
    )
    # Locations: 0=store, 1=rider A, 2=rider B, 3=frozen order, 4=new order.
    problem = _problem(
        locations=(STORE_LOC, RIDER_A_LOC, RIDER_B_LOC, FROZEN_ORDER_LOC, ORDER_2_LOC),
        matrix=_matrix(5, [(1, 4, 100), (2, 4, 300), (1, 3, 50)]),
        riders=(rider_a, rider_b),
        orders=(
            _order(FROZEN_ORDER_ID, FROZEN_ORDER_LOC, created_at=T0 - timedelta(minutes=8)),
            _order(ORDER_2_ID, ORDER_2_LOC),
        ),
        frozen_assignments=(frozen,),
        current_plan_version=4,
    )

    plan = nearest_available_rider(problem)
    assert plan.assignments[0] == frozen
    assert plan.assignments[0].plan_id == FROZEN_PLAN_ID
    assert plan.assignments[0].plan_version == 3
    assert len(plan.assignments) == 2
    new_assignment = plan.assignments[1]
    assert new_assignment.order_id == ORDER_2_ID
    assert new_assignment.rider_id == RIDER_B_ID
    assert new_assignment.plan_version == 5
    expected_plan_id = uuid5(
        NAMESPACE_URL,
        f"dispatchiq-baseline:nearest_available_rider:{STORE_ID}:{T0.isoformat()}:5",
    )
    assert new_assignment.plan_id == expected_plan_id
    assert plan.based_on_plan_version == 4
    assert plan.unassigned_orders == ()
    assert [route.rider_id for route in plan.routes] == [RIDER_B_ID]
    assert all(stop.order_id != FROZEN_ORDER_ID for route in plan.routes for stop in route.stops)
    # Frozen lateness and travel time are excluded from newly calculated objective.
    assert plan.objective.lateness_s == 0
    assert plan.objective.travel_time_s == 600
    assert plan.objective.unassigned_count == 0
    assert plan.status is PlanStatus.SUCCEEDED


def test_frozen_order_weight_is_counted_against_residual_weight() -> None:
    frozen = Assignment(
        plan_id=FROZEN_PLAN_ID,
        plan_version=1,
        order_id=FROZEN_ORDER_ID,
        rider_id=RIDER_A_ID,
        sequence=1,
        planned_pickup_at=T0,
        planned_delivery_at=T0 + timedelta(minutes=5),
        explanation=AssignmentExplanation(marginal_cost_s=10, slack_s=100),
    )
    rider_a = _rider(
        RIDER_A_ID,
        RIDER_A_LOC,
        capacity=RiderCapacity(max_orders=5, max_weight_g=1500),
    )
    # Locations: 0=store, 1=rider A, 2=frozen order, 3=new order.
    problem = _problem(
        locations=(STORE_LOC, RIDER_A_LOC, FROZEN_ORDER_LOC, ORDER_2_LOC),
        matrix=_matrix(4, [(1, 3, 100)]),
        riders=(rider_a,),
        orders=(
            _order(FROZEN_ORDER_ID, FROZEN_ORDER_LOC, weight_g=900),
            _order(ORDER_2_ID, ORDER_2_LOC, weight_g=700),
        ),
        frozen_assignments=(frozen,),
    )

    plan = nearest_available_rider(problem)
    assert plan.assignments == (frozen,)
    assert len(plan.unassigned_orders) == 1
    reason = plan.unassigned_orders[0]
    assert reason.order_id == ORDER_2_ID
    assert reason.reason_code == "rider_at_max_weight_g"
    assert plan.routes == ()


def test_frozen_order_absent_from_orders_does_not_invent_weight() -> None:
    frozen = Assignment(
        plan_id=FROZEN_PLAN_ID,
        plan_version=1,
        order_id=FROZEN_ORDER_ID,
        rider_id=RIDER_A_ID,
        sequence=1,
        planned_pickup_at=T0,
        planned_delivery_at=T0 + timedelta(minutes=5),
        explanation=AssignmentExplanation(marginal_cost_s=10, slack_s=100),
    )
    rider_a = _rider(
        RIDER_A_ID,
        RIDER_A_LOC,
        capacity=RiderCapacity(max_orders=5, max_weight_g=1000),
    )
    # Locations: 0=store, 1=rider A, 2=new order.
    problem = _problem(
        locations=(STORE_LOC, RIDER_A_LOC, ORDER_2_LOC),
        matrix=_matrix(3, [(1, 2, 100)]),
        riders=(rider_a,),
        orders=(_order(ORDER_2_ID, ORDER_2_LOC, weight_g=1000),),
        frozen_assignments=(frozen,),
    )

    plan = nearest_available_rider(problem)
    assert plan.assignments[0] == frozen
    assert len(plan.assignments) == 2
    assert plan.assignments[1].order_id == ORDER_2_ID
    assert plan.assignments[1].rider_id == RIDER_A_ID
    assert plan.unassigned_orders == ()


def test_fixed_zone_fcfs_assigns_only_within_same_h3_zone() -> None:
    assert point_to_h3(
        latitude=RIDER_A_LOC.latitude,
        longitude=RIDER_A_LOC.longitude,
        resolution=H3_RESOLUTION,
    ) == point_to_h3(
        latitude=ORDER_1_LOC.latitude,
        longitude=ORDER_1_LOC.longitude,
        resolution=H3_RESOLUTION,
    )
    assert point_to_h3(
        latitude=FAR_RIDER_LOC.latitude,
        longitude=FAR_RIDER_LOC.longitude,
        resolution=H3_RESOLUTION,
    ) != point_to_h3(
        latitude=ORDER_1_LOC.latitude,
        longitude=ORDER_1_LOC.longitude,
        resolution=H3_RESOLUTION,
    )
    # Locations: 0=store, 1=rider A (same zone), 2=rider B (same zone),
    # 3=far rider (other zone), 4=order 1 (same zone as A/B).
    problem = _problem(
        locations=(STORE_LOC, RIDER_A_LOC, RIDER_B_LOC, FAR_RIDER_LOC, ORDER_1_LOC),
        matrix=_matrix(5, [(1, 4, 200), (2, 4, 150), (3, 4, 10)]),
        riders=(
            _rider(RIDER_A_ID, RIDER_A_LOC),
            _rider(RIDER_B_ID, RIDER_B_LOC),
            _rider(UUID("00000000-0000-4000-8000-000000000003"), FAR_RIDER_LOC),
        ),
        orders=(_order(ORDER_1_ID, ORDER_1_LOC),),
    )

    plan = fixed_zone_fcfs(problem)
    assert plan.status is PlanStatus.SUCCEEDED
    assert plan.degraded_reason is None
    assert len(plan.assignments) == 1
    assignment = plan.assignments[0]
    assert assignment.rider_id == RIDER_B_ID
    assert assignment.explanation.marginal_cost_s == 150
    assert assignment.explanation.next_best_rider_id == RIDER_A_ID
    assert plan.routes[0].rider_id == RIDER_B_ID
    assert plan.routes[0].stops[0].matrix_index == 2
    assert plan.routes[0].stops[1].matrix_index == 4


def test_fixed_zone_fcfs_does_not_cross_zones() -> None:
    # Only rider is in another H3 zone; order must stay unassigned.
    # Locations: 0=store, 1=far rider, 2=order 1.
    problem = _problem(
        locations=(STORE_LOC, FAR_RIDER_LOC, ORDER_1_LOC),
        matrix=_matrix(3, [(1, 2, 10)]),
        riders=(_rider(RIDER_A_ID, FAR_RIDER_LOC),),
        orders=(_order(ORDER_1_ID, ORDER_1_LOC),),
    )

    plan = fixed_zone_fcfs(problem)
    _assert_unassigned(plan, ORDER_1_ID, "no_rider_in_order_zone")
    assert plan.status is PlanStatus.DEGRADED
    assert plan.degraded_reason is DegradedReason.HEURISTIC_FALLBACK

    # Same-zone rider is unavailable; available rider in another zone is not used.
    # Locations: 0=store, 1=same-zone rider, 2=far rider, 3=order 1.
    problem_with_unavailable = _problem(
        locations=(STORE_LOC, RIDER_A_LOC, FAR_RIDER_LOC, ORDER_1_LOC),
        matrix=_matrix(4, [(1, 3, 100), (2, 3, 10)]),
        riders=(
            _rider(RIDER_A_ID, RIDER_A_LOC, status=RiderStatus.UNAVAILABLE),
            _rider(RIDER_B_ID, FAR_RIDER_LOC),
        ),
        orders=(_order(ORDER_1_ID, ORDER_1_LOC),),
    )

    plan_with_unavailable = fixed_zone_fcfs(problem_with_unavailable)
    _assert_unassigned(plan_with_unavailable, ORDER_1_ID, "rider_not_available")


def test_fcfs_processes_earlier_created_at_first() -> None:
    rider_a = _rider(
        RIDER_A_ID,
        RIDER_A_LOC,
        capacity=RiderCapacity(max_orders=1, max_weight_g=10_000),
    )
    # Locations: 0=store, 1=rider A, 2=order 1, 3=order 2.
    problem = _problem(
        locations=(STORE_LOC, RIDER_A_LOC, ORDER_1_LOC, ORDER_2_LOC),
        matrix=_matrix(4, [(1, 2, 100), (1, 3, 100)]),
        riders=(rider_a,),
        orders=(
            _order(ORDER_1_ID, ORDER_1_LOC, created_at=T0 - timedelta(minutes=5)),
            _order(ORDER_2_ID, ORDER_2_LOC, created_at=T0 - timedelta(minutes=10)),
        ),
    )

    plan = nearest_available_rider(problem)
    assert len(plan.assignments) == 1
    assert plan.assignments[0].order_id == ORDER_2_ID
    assert len(plan.unassigned_orders) == 1
    assert plan.unassigned_orders[0].order_id == ORDER_1_ID
    assert plan.unassigned_orders[0].reason_code == "rider_at_max_orders"


def test_fcfs_ties_break_by_order_id() -> None:
    rider_a = _rider(
        RIDER_A_ID,
        RIDER_A_LOC,
        capacity=RiderCapacity(max_orders=1, max_weight_g=10_000),
    )
    same_created_at = T0 - timedelta(minutes=5)
    problem = _problem(
        locations=(STORE_LOC, RIDER_A_LOC, ORDER_1_LOC, ORDER_2_LOC),
        matrix=_matrix(4, [(1, 2, 100), (1, 3, 100)]),
        riders=(rider_a,),
        orders=(
            _order(ORDER_2_ID, ORDER_2_LOC, created_at=same_created_at),
            _order(ORDER_1_ID, ORDER_1_LOC, created_at=same_created_at),
        ),
    )

    plan = nearest_available_rider(problem)
    assert len(plan.assignments) == 1
    assert plan.assignments[0].order_id == ORDER_1_ID
    assert len(plan.unassigned_orders) == 1
    assert plan.unassigned_orders[0].order_id == ORDER_2_ID


def test_repeated_runs_are_identical_and_use_deterministic_uuidv5() -> None:
    rider_a = _rider(
        RIDER_A_ID,
        RIDER_A_LOC,
        capacity=RiderCapacity(max_orders=1, max_weight_g=10_000),
    )
    problem = _problem(
        locations=(STORE_LOC, RIDER_A_LOC, ORDER_1_LOC, ORDER_2_LOC),
        matrix=_matrix(4, [(1, 2, 100), (1, 3, 100)]),
        riders=(rider_a,),
        orders=(
            _order(ORDER_1_ID, ORDER_1_LOC, created_at=T0 - timedelta(minutes=10)),
            _order(ORDER_2_ID, ORDER_2_LOC),
        ),
        current_plan_version=2,
    )
    snapshot_before = problem.model_dump()

    nearest_first = nearest_available_rider(problem)
    nearest_second = nearest_available_rider(problem)
    fixed_first = fixed_zone_fcfs(problem)
    fixed_second = fixed_zone_fcfs(problem)

    assert problem.model_dump() == snapshot_before
    assert nearest_first == nearest_second
    assert fixed_first == fixed_second
    assert nearest_first.objective == nearest_second.objective
    assert nearest_first.assignments == nearest_second.assignments
    assert nearest_first.routes == nearest_second.routes

    expected_nearest_plan_id = uuid5(
        NAMESPACE_URL,
        f"dispatchiq-baseline:nearest_available_rider:{STORE_ID}:{T0.isoformat()}:3",
    )
    expected_fixed_plan_id = uuid5(
        NAMESPACE_URL,
        f"dispatchiq-baseline:fixed_zone_fcfs:{STORE_ID}:{T0.isoformat()}:3",
    )
    assert nearest_first.assignments[0].plan_id == expected_nearest_plan_id
    assert nearest_first.assignments[0].plan_version == 3
    assert fixed_first.assignments[0].plan_id == expected_fixed_plan_id
    assert fixed_first.assignments[0].plan_version == 3
    assert nearest_first.based_on_plan_version == 2


def test_objective_uses_solver_config_weights() -> None:
    config = SolverConfig(
        lateness_weight=7,
        travel_time_weight=3,
        unassigned_penalty=1000,
    )
    rider_a = _rider(
        RIDER_A_ID,
        RIDER_A_LOC,
        capacity=RiderCapacity(max_orders=1, max_weight_g=10_000),
    )
    # Order 1 is late by 540s at delivery; order 2 is unassigned.
    late_order = _order(
        ORDER_1_ID,
        ORDER_1_LOC,
        created_at=T0 - timedelta(minutes=20),
        promised_by=T0 - timedelta(minutes=5),
    )
    # Locations: 0=store, 1=rider A, 2=order 1, 3=order 2.
    problem = _problem(
        locations=(STORE_LOC, RIDER_A_LOC, ORDER_1_LOC, ORDER_2_LOC),
        matrix=_matrix(4, [(1, 2, 120), (1, 3, 120)]),
        riders=(rider_a,),
        orders=(late_order, _order(ORDER_2_ID, ORDER_2_LOC)),
        solver_config=config,
    )

    plan = nearest_available_rider(problem)
    assert len(plan.assignments) == 1
    assert plan.assignments[0].order_id == ORDER_1_ID
    assert plan.unassigned_orders[0].reason_code == "rider_at_max_orders"
    assert plan.objective == ObjectiveBreakdown(
        lateness_s=540,
        travel_time_s=240,
        unassigned_count=1,
        workload_imbalance_s=0,
        total_cost=540 * 7 + 240 * 3 + 1 * 1000,
    )
    default_weight_cost = 540 * 100 + 240 * 1 + 1 * 100_000
    assert plan.objective.total_cost != default_weight_cost


def test_all_succeeded_plan_status_and_degraded_reason() -> None:
    # Locations: 0=store, 1=rider A, 2=order 1.
    problem = _problem(
        locations=(STORE_LOC, RIDER_A_LOC, ORDER_1_LOC),
        matrix=_matrix(3, [(1, 2, 100)]),
        riders=(_rider(RIDER_A_ID, RIDER_A_LOC),),
        orders=(_order(ORDER_1_ID, ORDER_1_LOC),),
    )
    for algorithm in (nearest_available_rider, fixed_zone_fcfs):
        plan = algorithm(problem)
        assert len(plan.assignments) == 1
        assert plan.unassigned_orders == ()
        assert plan.status is PlanStatus.SUCCEEDED
        assert plan.degraded_reason is None


def test_partially_unassigned_plan_is_degraded_heuristic_fallback() -> None:
    rider_a = _rider(
        RIDER_A_ID,
        RIDER_A_LOC,
        capacity=RiderCapacity(max_orders=1, max_weight_g=10_000),
    )
    # Locations: 0=store, 1=rider A, 2=order 1, 3=order 2.
    problem = _problem(
        locations=(STORE_LOC, RIDER_A_LOC, ORDER_1_LOC, ORDER_2_LOC),
        matrix=_matrix(4, [(1, 2, 100), (1, 3, 100)]),
        riders=(rider_a,),
        orders=(
            _order(ORDER_1_ID, ORDER_1_LOC, created_at=T0 - timedelta(minutes=10)),
            _order(ORDER_2_ID, ORDER_2_LOC),
        ),
    )
    plan = nearest_available_rider(problem)
    assert len(plan.assignments) == 1
    assert len(plan.unassigned_orders) == 1
    assert plan.status is PlanStatus.DEGRADED
    assert plan.degraded_reason is DegradedReason.HEURISTIC_FALLBACK


def test_zero_slack_marks_promised_by_as_binding() -> None:
    promised_by = T0 + timedelta(seconds=240)
    order = _order(
        ORDER_1_ID,
        ORDER_1_LOC,
        created_at=T0 - timedelta(minutes=15),
        promised_by=promised_by,
    )
    # Locations: 0=store, 1=rider A, 2=order 1.
    problem = _problem(
        locations=(STORE_LOC, RIDER_A_LOC, ORDER_1_LOC),
        matrix=_matrix(3, [(1, 2, 120)]),
        riders=(_rider(RIDER_A_ID, RIDER_A_LOC),),
        orders=(order,),
    )

    plan = nearest_available_rider(problem)
    assert len(plan.assignments) == 1
    assignment = plan.assignments[0]
    assert assignment.planned_delivery_at == promised_by
    assert assignment.explanation.slack_s == 0
    assert assignment.explanation.binding_constraints == ("promised_by",)
    assert plan.objective.lateness_s == 0
