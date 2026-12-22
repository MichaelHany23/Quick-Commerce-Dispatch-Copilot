"""Focused tests for the bounded OR-Tools static VRPTW solver."""

from __future__ import annotations

import random
from datetime import UTC, datetime, time, timedelta, timezone
from typing import Any, cast
from uuid import NAMESPACE_URL, UUID, uuid5

import pytest
from dispatchiq_core.errors import DomainValidationError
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
    RiderStatus,
    RouteStop,
    SolverConfig,
    StopAction,
    Store,
    VehicleType,
)
from dispatchiq_optimizer import (
    OptimizerSolver,
    OrToolsSolverOptions,
    OrToolsVrptwSolver,
    solve_vrptw,
    validate_problem,
)

T0 = datetime(2026, 12, 13, 10, 0, tzinfo=UTC)

STORE_ID = UUID("00000000-0000-4000-8000-000000000000")
OTHER_STORE_ID = UUID("00000000-0000-4000-8000-000000000099")
RIDER_A_ID = UUID("00000000-0000-4000-8000-000000000001")
RIDER_B_ID = UUID("00000000-0000-4000-8000-000000000002")
ORDER_1_ID = UUID("00000000-0000-4000-8000-000000000101")
ORDER_2_ID = UUID("00000000-0000-4000-8000-000000000102")
FROZEN_ORDER_ID = UUID("00000000-0000-4000-8000-000000000201")
FROZEN_PLAN_ID = UUID("00000000-0000-4000-8000-000000009001")

STORE_LOC = GeoPoint(latitude=30.0444, longitude=31.2357)
RIDER_A_LOC = GeoPoint(latitude=30.0450, longitude=31.2360)
RIDER_B_LOC = GeoPoint(latitude=30.0460, longitude=31.2370)
ORDER_1_LOC = GeoPoint(latitude=30.0470, longitude=31.2380)
ORDER_2_LOC = GeoPoint(latitude=30.0480, longitude=31.2390)
FROZEN_ORDER_LOC = GeoPoint(latitude=30.0490, longitude=31.2400)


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
    ready_at: datetime | None = None,
    promised_by: datetime | None = None,
) -> Order:
    created = created_at if created_at is not None else T0 - timedelta(minutes=5)
    ready = ready_at if ready_at is not None else created + timedelta(minutes=1)
    promised = promised_by if promised_by is not None else created + timedelta(minutes=30)
    return Order(
        id=order_id,
        store_id=STORE_ID,
        customer_location=location,
        created_at=created,
        ready_at=ready,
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
    *,
    diagonal: int | None = 0,
) -> tuple[tuple[int | None, ...], ...]:
    rows: list[list[int | None]] = [[None] * size for _ in range(size)]
    if diagonal is not None:
        for index in range(size):
            rows[index][index] = diagonal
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
        solver_config=(
            solver_config if solver_config is not None else SolverConfig(time_limit_ms=100)
        ),
    )


def _simple_three_node_problem() -> DispatchProblem:
    # Locations: 0=store, 1=rider A, 2=order 1.
    # Rider reaches the store in 20s and the store reaches the customer in 40s.
    return _problem(
        locations=(STORE_LOC, RIDER_A_LOC, ORDER_1_LOC),
        matrix=_matrix(3, [(1, 0, 20), (0, 2, 40)]),
        riders=(_rider(RIDER_A_ID, RIDER_A_LOC),),
        orders=(_order(ORDER_1_ID, ORDER_1_LOC),),
    )


def _assert_route_invariants(problem: DispatchProblem, plan: DispatchPlan) -> None:
    orders_by_id = {order.id: order for order in problem.orders}
    riders_by_id = {rider.id: rider for rider in problem.riders}
    assignments_by_order = {assignment.order_id: assignment for assignment in plan.assignments}
    assert len(assignments_by_order) == len(plan.assignments)
    assigned_orders = set(assignments_by_order)
    unassigned_orders = {reason.order_id for reason in plan.unassigned_orders}
    assert not (assigned_orders & unassigned_orders)
    assert len(unassigned_orders) == len(plan.unassigned_orders)

    for route in plan.routes:
        rider = riders_by_id[route.rider_id]
        previous_time: datetime | None = None
        picked_up: set[UUID] = set()
        delivered: set[UUID] = set()
        for stop in route.stops:
            if previous_time is not None:
                assert stop.planned_at >= previous_time
            previous_time = stop.planned_at
            assert stop.planned_at <= rider.shift_end
            if stop.action is StopAction.PICKUP:
                picked_up.add(stop.order_id)
                assert stop.planned_at >= orders_by_id[stop.order_id].ready_at
            else:
                assert stop.order_id in picked_up
                delivered.add(stop.order_id)
        assert picked_up == delivered
        assigned_to_rider = {
            assignment.order_id
            for assignment in plan.assignments
            if assignment.rider_id == route.rider_id
        }
        assert picked_up == assigned_to_rider
        assert len(picked_up) <= rider.capacity.max_orders
        assert (
            sum(orders_by_id[order_id].weight_g for order_id in picked_up)
            <= rider.capacity.max_weight_g
        )


def test_feasible_assignment_pickup_delivery_times_objective_and_plan_id() -> None:
    problem = _simple_three_node_problem()
    snapshot_before = problem.model_dump()

    plan = solve_vrptw(problem)

    assert problem.model_dump() == snapshot_before
    assert plan.status is PlanStatus.SUCCEEDED
    assert plan.degraded_reason is None
    assert plan.solver_name == "ortools_vrptw"
    assert plan.solver_time_ms >= 0
    assert plan.based_on_plan_version == 0
    assert plan.unassigned_orders == ()

    expected_plan_id = uuid5(
        NAMESPACE_URL,
        f"dispatchiq-optimizer:ortools_vrptw:{STORE_ID}:{T0.isoformat()}:1",
    )
    assert len(plan.assignments) == 1
    assignment = plan.assignments[0]
    assert assignment.plan_id == expected_plan_id
    assert assignment.plan_version == 1
    assert assignment.order_id == ORDER_1_ID
    assert assignment.rider_id == RIDER_A_ID
    assert assignment.sequence == 1
    assert assignment.planned_pickup_at == T0 + timedelta(seconds=20)
    assert assignment.planned_delivery_at == T0 + timedelta(seconds=60)
    assert assignment.explanation == AssignmentExplanation(
        marginal_cost_s=60,
        next_best_rider_id=None,
        slack_s=1440,
        binding_constraints=(),
    )

    assert len(plan.routes) == 1
    route = plan.routes[0]
    assert route.rider_id == RIDER_A_ID
    assert route.stops == (
        RouteStop(
            order_id=ORDER_1_ID,
            action=StopAction.PICKUP,
            matrix_index=0,
            planned_at=T0 + timedelta(seconds=20),
            frozen=False,
        ),
        RouteStop(
            order_id=ORDER_1_ID,
            action=StopAction.DELIVERY,
            matrix_index=2,
            planned_at=T0 + timedelta(seconds=60),
            frozen=False,
        ),
    )
    assert plan.objective == ObjectiveBreakdown(
        lateness_s=0,
        travel_time_s=60,
        unassigned_count=0,
        workload_imbalance_s=0,
        total_cost=60,
    )
    _assert_route_invariants(problem, plan)


def test_repeated_runs_are_deterministic_except_runtime() -> None:
    problem = _simple_three_node_problem()

    first = solve_vrptw(problem)
    second = solve_vrptw(problem)

    assert first.assignments == second.assignments
    assert first.routes == second.routes
    assert first.unassigned_orders == second.unassigned_orders
    assert first.objective == second.objective
    assert first.status is second.status
    assert first.solver_name == second.solver_name


def test_two_orders_share_a_route_with_pickup_before_delivery_and_dual_capacity() -> None:
    # Locations: 0=store, 1=rider A, 2=order 1, 3=order 2.
    rider = _rider(
        RIDER_A_ID,
        RIDER_A_LOC,
        capacity=RiderCapacity(max_orders=2, max_weight_g=5000),
    )
    problem = _problem(
        locations=(STORE_LOC, RIDER_A_LOC, ORDER_1_LOC, ORDER_2_LOC),
        matrix=_matrix(
            4,
            [
                (1, 0, 10),
                (0, 2, 30),
                (0, 3, 40),
                (2, 0, 25),
                (3, 0, 35),
                (2, 3, 15),
                (3, 2, 15),
            ],
        ),
        riders=(rider,),
        orders=(
            _order(ORDER_1_ID, ORDER_1_LOC),
            _order(ORDER_2_ID, ORDER_2_LOC),
        ),
    )

    plan = solve_vrptw(problem)

    assert plan.status is PlanStatus.SUCCEEDED
    assert plan.unassigned_orders == ()
    assert {assignment.order_id for assignment in plan.assignments} == {
        ORDER_1_ID,
        ORDER_2_ID,
    }
    assert all(assignment.rider_id == RIDER_A_ID for assignment in plan.assignments)
    assert sorted(assignment.sequence for assignment in plan.assignments) == [1, 2]

    assert len(plan.routes) == 1
    route = plan.routes[0]
    stops_by_order: dict[UUID, dict[StopAction, datetime]] = {}
    for stop in route.stops:
        stops_by_order.setdefault(stop.order_id, {})[stop.action] = stop.planned_at
    for assignment in plan.assignments:
        stop_times = stops_by_order[assignment.order_id]
        assert assignment.planned_pickup_at == stop_times[StopAction.PICKUP]
        assert assignment.planned_delivery_at == stop_times[StopAction.DELIVERY]
        assert assignment.planned_pickup_at <= assignment.planned_delivery_at

    expected_travel = 0
    current_matrix_index = 1
    for stop in route.stops:
        leg = problem.travel_time_matrix_s[current_matrix_index][stop.matrix_index]
        assert leg is not None
        expected_travel += leg
        current_matrix_index = stop.matrix_index
    assert plan.objective.travel_time_s == expected_travel
    assert plan.objective.lateness_s == 0
    assert plan.objective.unassigned_count == 0
    assert plan.objective.workload_imbalance_s == 0
    assert plan.objective.total_cost == expected_travel
    _assert_route_invariants(problem, plan)


def test_max_orders_capacity_blocks_second_order_with_explicit_reason() -> None:
    # Locations: 0=store, 1=rider A, 2=order 1, 3=order 2.
    rider = _rider(
        RIDER_A_ID,
        RIDER_A_LOC,
        capacity=RiderCapacity(max_orders=1, max_weight_g=10_000),
    )
    problem = _problem(
        locations=(STORE_LOC, RIDER_A_LOC, ORDER_1_LOC, ORDER_2_LOC),
        matrix=_matrix(
            4,
            [
                (1, 0, 20),
                (0, 2, 40),
                (0, 3, 80),
                (2, 0, 20),
                (3, 0, 20),
                (2, 3, 10),
                (3, 2, 10),
            ],
        ),
        riders=(rider,),
        orders=(
            # Order 1 is also cheaper to serve, so the optimum is unambiguous.
            _order(ORDER_1_ID, ORDER_1_LOC, created_at=T0 - timedelta(minutes=10)),
            _order(ORDER_2_ID, ORDER_2_LOC),
        ),
    )

    plan = solve_vrptw(problem)

    assert plan.status is PlanStatus.SUCCEEDED
    assert len(plan.assignments) == 1
    assignment = plan.assignments[0]
    assert assignment.order_id == ORDER_1_ID
    assert assignment.rider_id == RIDER_A_ID
    assert assignment.explanation.binding_constraints == ("max_orders",)
    assert len(plan.unassigned_orders) == 1
    reason = plan.unassigned_orders[0]
    assert reason.order_id == ORDER_2_ID
    assert reason.reason_code == "rider_at_max_orders"
    assert str(ORDER_2_ID) in reason.detail
    assert "rider_at_max_orders" in reason.detail
    assert len(reason.detail) <= 256
    assert plan.objective == ObjectiveBreakdown(
        lateness_s=0,
        travel_time_s=60,
        unassigned_count=1,
        workload_imbalance_s=0,
        total_cost=60 + 100_000,
    )
    _assert_route_invariants(problem, plan)


def test_max_weight_capacity_blocks_second_order_with_explicit_reason() -> None:
    # Locations: 0=store, 1=rider A, 2=order 1, 3=order 2.
    rider = _rider(
        RIDER_A_ID,
        RIDER_A_LOC,
        capacity=RiderCapacity(max_orders=5, max_weight_g=1500),
    )
    problem = _problem(
        locations=(STORE_LOC, RIDER_A_LOC, ORDER_1_LOC, ORDER_2_LOC),
        matrix=_matrix(
            4,
            [
                (1, 0, 20),
                (0, 2, 40),
                (0, 3, 80),
                (2, 0, 20),
                (3, 0, 20),
                (2, 3, 10),
                (3, 2, 10),
            ],
        ),
        riders=(rider,),
        orders=(
            _order(
                ORDER_1_ID,
                ORDER_1_LOC,
                weight_g=1500,
                created_at=T0 - timedelta(minutes=10),
            ),
            _order(ORDER_2_ID, ORDER_2_LOC, weight_g=600),
        ),
    )

    plan = solve_vrptw(problem)

    assert plan.status is PlanStatus.SUCCEEDED
    assert len(plan.assignments) == 1
    assignment = plan.assignments[0]
    assert assignment.order_id == ORDER_1_ID
    assert assignment.explanation.binding_constraints == ("max_weight_g",)
    assert len(plan.unassigned_orders) == 1
    reason = plan.unassigned_orders[0]
    assert reason.order_id == ORDER_2_ID
    assert reason.reason_code == "rider_at_max_weight_g"
    assert plan.objective.travel_time_s == 60
    assert plan.objective.unassigned_count == 1
    assert plan.objective.total_cost == 60 + 100_000
    _assert_route_invariants(problem, plan)


def test_single_overweight_order_is_failed_and_explicitly_unassigned() -> None:
    rider = _rider(
        RIDER_A_ID,
        RIDER_A_LOC,
        capacity=RiderCapacity(max_orders=5, max_weight_g=500),
    )
    problem = _problem(
        locations=(STORE_LOC, RIDER_A_LOC, ORDER_1_LOC),
        matrix=_matrix(3, [(1, 0, 20), (0, 2, 40)]),
        riders=(rider,),
        orders=(_order(ORDER_1_ID, ORDER_1_LOC, weight_g=1000),),
    )

    plan = solve_vrptw(problem)

    assert plan.status is PlanStatus.FAILED
    assert plan.degraded_reason is None
    assert plan.assignments == ()
    assert plan.routes == ()
    assert len(plan.unassigned_orders) == 1
    reason = plan.unassigned_orders[0]
    assert reason.order_id == ORDER_1_ID
    assert reason.reason_code == "rider_at_max_weight_g"
    assert str(ORDER_1_ID) in reason.detail
    assert "rider_at_max_weight_g" in reason.detail
    assert len(reason.detail) <= 256
    assert plan.objective == ObjectiveBreakdown(
        lateness_s=0,
        travel_time_s=0,
        unassigned_count=1,
        workload_imbalance_s=0,
        total_cost=100_000,
    )


@pytest.mark.parametrize(
    ("rider_factory", "expected_reason"),
    [
        (
            lambda: _rider(RIDER_A_ID, RIDER_A_LOC, status=RiderStatus.UNAVAILABLE),
            "rider_not_available",
        ),
        (
            lambda: _rider(RIDER_A_ID, RIDER_A_LOC, status=RiderStatus.OFFLINE),
            "rider_not_available",
        ),
        (
            lambda: _rider(
                RIDER_A_ID,
                RIDER_A_LOC,
                shift_start=T0 + timedelta(seconds=1),
            ),
            "rider_outside_shift",
        ),
        (
            lambda: _rider(
                RIDER_A_ID,
                RIDER_A_LOC,
                shift_end=T0 + timedelta(seconds=30),
            ),
            "rider_outside_shift",
        ),
        (
            lambda: _rider(RIDER_A_ID, RIDER_A_LOC, store_id=OTHER_STORE_ID),
            "no_available_rider",
        ),
    ],
)
def test_rider_eligibility_filters_produce_explicit_reasons(
    rider_factory: Any,
    expected_reason: str,
) -> None:
    rider = cast(Rider, rider_factory())
    problem = _problem(
        locations=(STORE_LOC, RIDER_A_LOC, ORDER_1_LOC),
        matrix=_matrix(3, [(1, 0, 20), (0, 2, 40)]),
        riders=(rider,),
        orders=(_order(ORDER_1_ID, ORDER_1_LOC),),
    )

    plan = solve_vrptw(problem)

    assert plan.status is PlanStatus.FAILED
    assert plan.degraded_reason is None
    assert plan.assignments == ()
    assert plan.routes == ()
    assert len(plan.unassigned_orders) == 1
    reason = plan.unassigned_orders[0]
    assert reason.order_id == ORDER_1_ID
    assert reason.reason_code == expected_reason
    assert str(ORDER_1_ID) in reason.detail
    assert expected_reason in reason.detail
    assert len(reason.detail) <= 256
    assert plan.objective.unassigned_count == 1
    assert plan.objective.total_cost == 100_000


def test_no_riders_and_zero_orders_have_explicit_statuses() -> None:
    no_riders_problem = _problem(
        locations=(STORE_LOC, ORDER_1_LOC),
        matrix=_matrix(2, [(0, 1, 40)]),
        riders=(),
        orders=(_order(ORDER_1_ID, ORDER_1_LOC),),
    )
    no_riders_plan = solve_vrptw(no_riders_problem)
    assert no_riders_plan.status is PlanStatus.FAILED
    assert no_riders_plan.unassigned_orders[0].reason_code == "no_available_rider"
    assert no_riders_plan.solver_time_ms == 0

    zero_orders_problem = _problem(
        locations=(STORE_LOC, RIDER_A_LOC),
        matrix=_matrix(2, []),
        riders=(_rider(RIDER_A_ID, RIDER_A_LOC),),
        orders=(),
    )
    zero_orders_plan = solve_vrptw(zero_orders_problem)
    assert zero_orders_plan.status is PlanStatus.SUCCEEDED
    assert zero_orders_plan.degraded_reason is None
    assert zero_orders_plan.assignments == ()
    assert zero_orders_plan.routes == ()
    assert zero_orders_plan.unassigned_orders == ()
    assert zero_orders_plan.objective == ObjectiveBreakdown(
        lateness_s=0,
        travel_time_s=0,
        unassigned_count=0,
        workload_imbalance_s=0,
        total_cost=0,
    )
    assert zero_orders_plan.solver_time_ms == 0


def test_unreachable_and_over_bound_arcs_are_forbidden() -> None:
    base_locations = (STORE_LOC, RIDER_A_LOC, ORDER_1_LOC)
    orders = (_order(ORDER_1_ID, ORDER_1_LOC),)
    riders = (_rider(RIDER_A_ID, RIDER_A_LOC),)

    rider_to_store_missing = solve_vrptw(
        _problem(
            locations=base_locations,
            matrix=_matrix(3, [(0, 2, 40)]),
            riders=riders,
            orders=orders,
        )
    )
    assert rider_to_store_missing.status is PlanStatus.FAILED
    assert rider_to_store_missing.unassigned_orders[0].reason_code == "unreachable_pair"

    store_to_order_missing = solve_vrptw(
        _problem(
            locations=base_locations,
            matrix=_matrix(3, [(1, 0, 20)]),
            riders=riders,
            orders=orders,
        )
    )
    assert store_to_order_missing.status is PlanStatus.FAILED
    assert store_to_order_missing.unassigned_orders[0].reason_code == "unreachable_pair"

    over_max_arc = solve_vrptw(
        _problem(
            locations=base_locations,
            matrix=_matrix(3, [(1, 0, 20), (0, 2, 40)]),
            riders=riders,
            orders=orders,
        ),
        options=OrToolsSolverOptions(max_arc_s=30),
    )
    assert over_max_arc.status is PlanStatus.FAILED
    assert over_max_arc.unassigned_orders[0].reason_code == "unreachable_pair"


def test_soft_lateness_objective_and_negative_slack() -> None:
    # Promise window: 940s after creation, valid for the 15-90 minute contract.
    late_order = _order(
        ORDER_1_ID,
        ORDER_1_LOC,
        created_at=T0 - timedelta(minutes=15),
        ready_at=T0 + timedelta(seconds=30),
        promised_by=T0 + timedelta(seconds=40),
    )
    config = SolverConfig(
        time_limit_ms=100,
        lateness_weight=7,
        travel_time_weight=3,
        unassigned_penalty=5000,
    )
    problem = _problem(
        locations=(STORE_LOC, RIDER_A_LOC, ORDER_1_LOC),
        matrix=_matrix(3, [(1, 0, 20), (0, 2, 40)]),
        riders=(_rider(RIDER_A_ID, RIDER_A_LOC),),
        orders=(late_order,),
        solver_config=config,
    )

    plan = solve_vrptw(problem)

    assert plan.status is PlanStatus.SUCCEEDED
    assert len(plan.assignments) == 1
    assignment = plan.assignments[0]
    assert assignment.planned_pickup_at == T0 + timedelta(seconds=30)
    assert assignment.planned_delivery_at == T0 + timedelta(seconds=70)
    assert assignment.explanation == AssignmentExplanation(
        marginal_cost_s=60,
        next_best_rider_id=None,
        slack_s=-30,
        binding_constraints=("ready_at", "promised_by"),
    )
    assert plan.objective == ObjectiveBreakdown(
        lateness_s=30,
        travel_time_s=60,
        unassigned_count=0,
        workload_imbalance_s=0,
        total_cost=30 * 7 + 60 * 3,
    )
    _assert_route_invariants(problem, plan)


def test_frozen_assignments_are_preserved_excluded_from_routes_and_consume_capacity() -> None:
    frozen = Assignment(
        plan_id=FROZEN_PLAN_ID,
        plan_version=1,
        order_id=FROZEN_ORDER_ID,
        rider_id=RIDER_A_ID,
        sequence=1,
        planned_pickup_at=T0 - timedelta(minutes=1),
        planned_delivery_at=T0 + timedelta(minutes=10),
        explanation=AssignmentExplanation(
            marginal_cost_s=0,
            next_best_rider_id=None,
            slack_s=100,
            binding_constraints=(),
        ),
    )
    rider_a = _rider(
        RIDER_A_ID,
        RIDER_A_LOC,
        capacity=RiderCapacity(max_orders=1, max_weight_g=10_000),
    )
    rider_b = _rider(RIDER_B_ID, RIDER_B_LOC)
    # Locations: 0=store, 1=rider A, 2=rider B, 3=order 1, 4=frozen order.
    problem = _problem(
        locations=(
            STORE_LOC,
            RIDER_A_LOC,
            RIDER_B_LOC,
            ORDER_1_LOC,
            FROZEN_ORDER_LOC,
        ),
        matrix=_matrix(
            5,
            [
                (1, 0, 10),
                (2, 0, 30),
                (0, 3, 40),
                (0, 4, 50),
                (3, 0, 40),
                (4, 0, 50),
                (3, 4, 10),
                (4, 3, 10),
            ],
        ),
        riders=(rider_a, rider_b),
        orders=(
            _order(ORDER_1_ID, ORDER_1_LOC),
            _order(FROZEN_ORDER_ID, FROZEN_ORDER_LOC, weight_g=2000),
        ),
        frozen_assignments=(frozen,),
        current_plan_version=3,
    )

    plan = solve_vrptw(problem)

    assert plan.assignments[0] == frozen
    assert plan.assignments[0].plan_id == FROZEN_PLAN_ID
    assert plan.assignments[0].plan_version == 1
    assert len(plan.assignments) == 2
    new_assignment = plan.assignments[1]
    assert new_assignment.order_id == ORDER_1_ID
    assert new_assignment.rider_id == RIDER_B_ID
    assert new_assignment.plan_version == 4
    assert new_assignment.plan_id == uuid5(
        NAMESPACE_URL,
        f"dispatchiq-optimizer:ortools_vrptw:{STORE_ID}:{T0.isoformat()}:4",
    )
    assert plan.based_on_plan_version == 3
    assert plan.unassigned_orders == ()
    assert [route.rider_id for route in plan.routes] == [RIDER_B_ID]
    assert all(stop.order_id != FROZEN_ORDER_ID for route in plan.routes for stop in route.stops)
    assert plan.objective == ObjectiveBreakdown(
        lateness_s=0,
        travel_time_s=70,
        unassigned_count=0,
        workload_imbalance_s=0,
        total_cost=70,
    )
    assert plan.status is PlanStatus.SUCCEEDED
    _assert_route_invariants(problem, plan)


def test_frozen_weight_consumes_residual_weight_capacity() -> None:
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
        matrix=_matrix(4, [(1, 0, 10), (0, 3, 40)]),
        riders=(rider_a,),
        orders=(
            _order(FROZEN_ORDER_ID, FROZEN_ORDER_LOC, weight_g=900),
            _order(ORDER_2_ID, ORDER_2_LOC, weight_g=700),
        ),
        frozen_assignments=(frozen,),
    )

    plan = solve_vrptw(problem)

    assert plan.assignments == (frozen,)
    assert plan.routes == ()
    assert plan.status is PlanStatus.FAILED
    assert len(plan.unassigned_orders) == 1
    reason = plan.unassigned_orders[0]
    assert reason.order_id == ORDER_2_ID
    assert reason.reason_code == "rider_at_max_weight_g"
    assert plan.objective.unassigned_count == 1
    assert plan.objective.total_cost == 100_000


def test_workload_imbalance_objective_includes_idle_candidate_rider() -> None:
    # Locations: 0=store, 1=rider A, 2=rider B, 3=order 1.
    # Rider A serves in 10+20=30s; rider B is a feasible candidate at 100+20=120s.
    config = SolverConfig(
        time_limit_ms=100,
        lateness_weight=7,
        travel_time_weight=2,
        unassigned_penalty=5000,
        workload_imbalance_weight=7,
    )
    problem = _problem(
        locations=(STORE_LOC, RIDER_A_LOC, RIDER_B_LOC, ORDER_1_LOC),
        matrix=_matrix(
            4,
            [
                (1, 0, 10),
                (2, 0, 100),
                (0, 3, 20),
                (1, 3, 500),
                (2, 3, 500),
                (3, 0, 20),
            ],
        ),
        riders=(
            _rider(RIDER_A_ID, RIDER_A_LOC),
            _rider(RIDER_B_ID, RIDER_B_LOC),
        ),
        orders=(_order(ORDER_1_ID, ORDER_1_LOC),),
        solver_config=config,
    )

    plan = solve_vrptw(problem)

    assert plan.status is PlanStatus.SUCCEEDED
    assert len(plan.assignments) == 1
    assignment = plan.assignments[0]
    assert assignment.order_id == ORDER_1_ID
    assert assignment.rider_id == RIDER_A_ID
    assert assignment.planned_pickup_at == T0 + timedelta(seconds=10)
    assert assignment.planned_delivery_at == T0 + timedelta(seconds=30)
    assert assignment.explanation == AssignmentExplanation(
        marginal_cost_s=30,
        next_best_rider_id=RIDER_B_ID,
        slack_s=1470,
        binding_constraints=(),
    )
    # Idle rider B has workload 0, so imbalance = max(30, 0) - min(30, 0) = 30.
    assert plan.objective == ObjectiveBreakdown(
        lateness_s=0,
        travel_time_s=30,
        unassigned_count=0,
        workload_imbalance_s=30,
        total_cost=30 * 2 + 30 * 7,
    )
    _assert_route_invariants(problem, plan)


def test_timeout_is_bounded_and_returns_degraded_incumbent() -> None:
    rng = random.Random(7)
    riders = tuple(
        _rider(
            UUID(int=100 + index),
            GeoPoint(latitude=30.0444 + 0.0005 * index, longitude=31.2360 + 0.0005 * index),
        )
        for index in range(8)
    )
    orders = tuple(
        _order(
            UUID(int=1000 + index),
            GeoPoint(latitude=30.0500 + 0.002 * index, longitude=31.2400 + 0.002 * index),
        )
        for index in range(30)
    )
    locations = (
        (STORE_LOC,)
        + tuple(rider.current_location for rider in riders)
        + tuple(order.customer_location for order in orders)
    )
    size = len(locations)
    entries: list[tuple[int, int, int | None]] = []
    for row in range(size):
        for column in range(size):
            if row != column:
                entries.append((row, column, rng.randint(10, 300)))
    problem = _problem(
        locations=locations,
        matrix=_matrix(size, entries, diagonal=0),
        riders=riders,
        orders=orders,
        solver_config=SolverConfig(time_limit_ms=200),
    )

    plan = solve_vrptw(
        problem,
        options=OrToolsSolverOptions(local_search_metaheuristic="GUIDED_LOCAL_SEARCH"),
    )

    assert plan.status is PlanStatus.DEGRADED
    assert plan.degraded_reason is DegradedReason.TIMEOUT_INCUMBENT
    assert len(plan.assignments) > 0
    assert plan.solver_time_ms >= 0
    assert plan.solver_time_ms < 5000
    assert plan.objective.unassigned_count == len(plan.unassigned_orders)
    assigned = {assignment.order_id for assignment in plan.assignments}
    unassigned = {reason.order_id for reason in plan.unassigned_orders}
    assert assigned | unassigned == {order.id for order in orders}
    assert not (assigned & unassigned)
    _assert_route_invariants(problem, plan)


def test_solver_wrapper_implements_protocol_and_validates_options() -> None:
    solver = OrToolsVrptwSolver()
    assert isinstance(solver, OptimizerSolver)
    assert solver.options == OrToolsSolverOptions()
    assert solver.options.first_solution_strategy == "PATH_CHEAPEST_ARC"
    assert solver.options.local_search_metaheuristic == "GUIDED_LOCAL_SEARCH"

    problem = _simple_three_node_problem()
    wrapped_plan = solver.solve(problem)
    function_plan = solve_vrptw(problem)
    assert wrapped_plan.assignments == function_plan.assignments
    assert wrapped_plan.objective == function_plan.objective

    invalid_options = (
        {"first_solution_strategy": "NOT_A_STRATEGY"},
        {"local_search_metaheuristic": "NOT_A_HEURISTIC"},
        {"log_search": cast(Any, 1)},
        {"max_horizon_s": 0},
        {"max_horizon_s": cast(Any, True)},
        {"max_arc_s": -1},
    )
    for kwargs in invalid_options:
        with pytest.raises(DomainValidationError):
            OrToolsSolverOptions(**cast(Any, kwargs))

    with pytest.raises(DomainValidationError):
        OrToolsVrptwSolver(options=cast(Any, "invalid"))
    with pytest.raises(DomainValidationError):
        validate_problem(cast(Any, object()))


def test_solver_rejects_invalid_problem_boundaries_with_typed_errors() -> None:
    base = _simple_three_node_problem()
    validate_problem(base)

    with pytest.raises(DomainValidationError):
        solve_vrptw(cast(Any, object()))

    bad_shape = base.model_copy(update={"travel_time_matrix_s": _matrix(2, [(0, 1, 1), (1, 0, 1)])})
    with pytest.raises(DomainValidationError):
        solve_vrptw(bad_shape)

    bad_entry = base.model_copy(
        update={
            "travel_time_matrix_s": _matrix(
                3,
                [(0, 0, -1), (1, 0, 20), (0, 2, 40)],
            )
        }
    )
    with pytest.raises(DomainValidationError):
        solve_vrptw(bad_entry)

    bad_bool_entry = base.model_copy(
        update={
            "travel_time_matrix_s": _matrix(
                3,
                [(0, 0, cast(Any, True)), (1, 0, 20), (0, 2, 40)],
            )
        }
    )
    with pytest.raises(DomainValidationError):
        solve_vrptw(bad_bool_entry)

    missing_location = base.model_copy(
        update={
            "orders": (
                _order(
                    ORDER_1_ID,
                    GeoPoint(latitude=30.9, longitude=31.9),
                ),
            )
        }
    )
    with pytest.raises(DomainValidationError):
        solve_vrptw(missing_location)

    duplicate_rider = base.riders[0]
    duplicate_riders = base.model_copy(update={"riders": (duplicate_rider, duplicate_rider)})
    with pytest.raises(DomainValidationError):
        solve_vrptw(duplicate_riders)

    duplicate_order = base.orders[0]
    duplicate_orders = base.model_copy(update={"orders": (duplicate_order, duplicate_order)})
    with pytest.raises(DomainValidationError):
        solve_vrptw(duplicate_orders)

    frozen = Assignment(
        plan_id=FROZEN_PLAN_ID,
        plan_version=1,
        order_id=FROZEN_ORDER_ID,
        rider_id=RIDER_A_ID,
        sequence=1,
        planned_pickup_at=T0,
        planned_delivery_at=T0 + timedelta(minutes=5),
        explanation=AssignmentExplanation(marginal_cost_s=0, slack_s=100),
    )
    duplicate_frozen = base.model_copy(update={"frozen_assignments": (frozen, frozen)})
    with pytest.raises(DomainValidationError):
        solve_vrptw(duplicate_frozen)

    non_utc_time = base.model_copy(
        update={
            "decision_time": T0.astimezone(timezone(timedelta(hours=2))),
        }
    )
    with pytest.raises(DomainValidationError):
        solve_vrptw(non_utc_time)

    bad_config = SolverConfig.model_construct(
        time_limit_ms=0,
        lateness_weight=100,
        travel_time_weight=1,
        unassigned_penalty=100_000,
        stability_penalty=120,
        workload_imbalance_weight=5,
    )
    invalid_config_problem = base.model_copy(update={"solver_config": bad_config})
    with pytest.raises(DomainValidationError):
        solve_vrptw(invalid_config_problem)

    with pytest.raises(DomainValidationError) as exc_info:
        solve_vrptw(
            base,
            options=OrToolsSolverOptions(max_horizon_s=60),
        )
    assert exc_info.value.code == "validation_error"
    assert exc_info.value.details["required_horizon_s"] == 14_400
    assert exc_info.value.details["max_horizon_s"] == 60
