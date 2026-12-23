"""Property-based small-instance invariant tests and malformed-route rejection tests (O02)."""

from __future__ import annotations

import random
from datetime import UTC, datetime, time, timedelta
from uuid import UUID, uuid4

import pytest
from dispatchiq_core.models import (
    Assignment,
    AssignmentExplanation,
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
    UnassignedOrderReason,
    VehicleType,
)
from dispatchiq_optimizer.baseline import nearest_available_rider
from dispatchiq_optimizer.ortools_solver import solve_vrptw
from dispatchiq_optimizer.validation import validate_dispatch_plan

T0 = datetime(2026, 12, 13, 10, 0, tzinfo=UTC)
STORE_ID = UUID("00000000-0000-4000-8000-000000000030")
STORE_LOC = GeoPoint(latitude=30.0444, longitude=31.2357)


def _generate_small_problem(seed: int) -> DispatchProblem:
    """Deterministically generate a valid small VRPTW problem from ``seed``."""
    rng = random.Random(seed)
    store = Store(
        id=STORE_ID,
        name=f"Seed Store {seed}",
        location=STORE_LOC,
        opens_at=time(8, 0),
        closes_at=time(23, 0),
        prep_time_s=0,
    )

    num_riders = rng.randint(1, 3)
    num_orders = rng.randint(1, 6)

    locations: list[GeoPoint] = [STORE_LOC]
    riders: list[Rider] = []
    for r_idx in range(num_riders):
        loc = GeoPoint(
            latitude=round(30.0444 + 0.001 * (r_idx + 1) + rng.uniform(0.0, 0.0005), 6),
            longitude=round(31.2357 + 0.001 * (r_idx + 1) + rng.uniform(0.0, 0.0005), 6),
        )
        locations.append(loc)
        status = (
            RiderStatus.AVAILABLE if (r_idx == 0 or rng.random() > 0.2) else RiderStatus.OFFLINE
        )
        riders.append(
            Rider(
                id=UUID(int=seed * 1000 + 10 + r_idx),
                store_id=STORE_ID,
                vehicle_type=VehicleType.SCOOTER,
                capacity=RiderCapacity(
                    max_orders=rng.randint(1, 3),
                    max_weight_g=rng.randint(1500, 6000),
                ),
                shift_start=T0 - timedelta(minutes=30),
                shift_end=T0 + timedelta(minutes=rng.randint(20, 120)),
                status=status,
                current_location=loc,
            )
        )

    orders: list[Order] = []
    for o_idx in range(num_orders):
        loc = GeoPoint(
            latitude=round(30.0500 + 0.0015 * (o_idx + 1) + rng.uniform(0.0, 0.0005), 6),
            longitude=round(31.2400 + 0.0015 * (o_idx + 1) + rng.uniform(0.0, 0.0005), 6),
        )
        locations.append(loc)
        weight_g = rng.choice([500, 1000, 1500, 2500])
        created_at = T0 - timedelta(minutes=rng.randint(1, 10))
        ready_at = T0 + timedelta(seconds=rng.choice([0, 30, 120]))
        promised_by = created_at + timedelta(minutes=rng.randint(20, 45))
        orders.append(
            Order(
                id=UUID(int=seed * 1000 + 100 + o_idx),
                store_id=STORE_ID,
                customer_location=loc,
                created_at=created_at,
                ready_at=ready_at,
                promised_by=promised_by,
                items=(
                    OrderItem(
                        sku=f"SKU-{o_idx}",
                        name=f"Item {o_idx}",
                        quantity=1,
                        unit_weight_g=weight_g,
                    ),
                ),
                weight_g=weight_g,
            )
        )

    size = len(locations)
    matrix: list[tuple[int | None, ...]] = []
    for i in range(size):
        row: list[int | None] = []
        for j in range(size):
            if i == j:
                row.append(0)
            elif rng.random() < 0.08:
                row.append(None)
            else:
                row.append(rng.randint(20, 300))
        matrix.append(tuple(row))

    return DispatchProblem(
        decision_time=T0,
        store=store,
        riders=tuple(riders),
        orders=tuple(orders),
        matrix_locations=tuple(locations),
        travel_time_matrix_s=tuple(matrix),
        solver_config=SolverConfig(time_limit_ms=100),
    )


@pytest.mark.parametrize("seed", list(range(1, 21)))
def test_property_small_instances_satisfy_all_hard_invariants(seed: int) -> None:
    """Every generated small instance solved by OR-Tools satisfies all hard invariants."""
    problem = _generate_small_problem(seed)

    ortools_plan = solve_vrptw(problem)
    ortools_result = validate_dispatch_plan(problem, ortools_plan)
    assert ortools_result.valid is True, f"seed={seed} violations={ortools_result.violations}"

    # T01's nearest_available_rider baseline models pickup as decision_time + leg_s without
    # waiting for future ready_at; all other hard invariants (capacity, shift, uniqueness,
    # pickup-before-delivery, non-decreasing route times) must still hold on every seed.
    baseline_plan = nearest_available_rider(problem)
    baseline_result = validate_dispatch_plan(problem, baseline_plan)
    non_ready_violations = [
        v for v in baseline_result.violations if v.code != "pickup_before_ready"
    ]
    assert non_ready_violations == [], f"seed={seed} violations={non_ready_violations}"


def _base_valid_problem_and_plan() -> tuple[DispatchProblem, DispatchPlan]:
    problem = _generate_small_problem(seed=101)
    # Build a guaranteed simple feasible 1-rider 2-order problem for fault injection.
    rider_loc = GeoPoint(latitude=30.0450, longitude=31.2360)
    o1_loc = GeoPoint(latitude=30.0470, longitude=31.2380)
    o2_loc = GeoPoint(latitude=30.0490, longitude=31.2400)
    rider = Rider(
        id=UUID("00000000-0000-4000-8000-000000000031"),
        store_id=STORE_ID,
        vehicle_type=VehicleType.SCOOTER,
        capacity=RiderCapacity(max_orders=1, max_weight_g=1000),
        shift_start=T0 - timedelta(hours=1),
        shift_end=T0 + timedelta(minutes=10),
        status=RiderStatus.AVAILABLE,
        current_location=rider_loc,
    )
    o1 = Order(
        id=UUID("00000000-0000-4000-8000-000000000131"),
        store_id=STORE_ID,
        customer_location=o1_loc,
        created_at=T0 - timedelta(minutes=5),
        ready_at=T0 + timedelta(seconds=60),
        promised_by=T0 + timedelta(minutes=25),
        items=(OrderItem(sku="A", name="A", quantity=1, unit_weight_g=800),),
        weight_g=800,
    )
    o2 = Order(
        id=UUID("00000000-0000-4000-8000-000000000132"),
        store_id=STORE_ID,
        customer_location=o2_loc,
        created_at=T0 - timedelta(minutes=5),
        ready_at=T0 + timedelta(seconds=60),
        promised_by=T0 + timedelta(minutes=25),
        items=(OrderItem(sku="B", name="B", quantity=1, unit_weight_g=800),),
        weight_g=800,
    )
    problem = DispatchProblem(
        decision_time=T0,
        store=Store(
            id=STORE_ID,
            name="Fault Injection Store",
            location=STORE_LOC,
            opens_at=time(8, 0),
            closes_at=time(23, 0),
            prep_time_s=0,
        ),
        riders=(rider,),
        orders=(o1, o2),
        matrix_locations=(STORE_LOC, rider_loc, o1_loc, o2_loc),
        travel_time_matrix_s=(
            (0, 30, 40, None),
            (30, 0, 50, 60),
            (40, 50, 0, 20),
            (None, 60, 20, 0),
        ),
        solver_config=SolverConfig(time_limit_ms=100),
    )
    plan = solve_vrptw(problem)
    assert validate_dispatch_plan(problem, plan).valid is True
    return problem, plan


def test_malformed_routes_and_capacity_violations_fail_validator() -> None:
    problem, valid_plan = _base_valid_problem_and_plan()
    rider = problem.riders[0]
    o1, o2 = problem.orders
    plan_id = uuid4()

    # 1. Exceed both max_orders (1) and max_weight_g (1000g) by assigning both 800g orders.
    overloaded_plan = DispatchPlan.model_construct(
        store_id=STORE_ID,
        based_on_plan_version=0,
        solver_name="malformed",
        solver_time_ms=1,
        status=PlanStatus.SUCCEEDED,
        degraded_reason=None,
        routes=(),
        assignments=(
            Assignment(
                plan_id=plan_id,
                plan_version=1,
                order_id=o1.id,
                rider_id=rider.id,
                sequence=1,
                planned_pickup_at=T0 + timedelta(seconds=60),
                planned_delivery_at=T0 + timedelta(seconds=100),
                explanation=AssignmentExplanation(marginal_cost_s=70, slack_s=1000),
            ),
            Assignment(
                plan_id=plan_id,
                plan_version=1,
                order_id=o2.id,
                rider_id=rider.id,
                sequence=2,
                planned_pickup_at=T0 + timedelta(seconds=120),
                planned_delivery_at=T0 + timedelta(seconds=160),
                explanation=AssignmentExplanation(marginal_cost_s=70, slack_s=1000),
            ),
        ),
        unassigned_orders=(),
        objective=ObjectiveBreakdown(
            lateness_s=0,
            travel_time_s=140,
            unassigned_count=0,
            workload_imbalance_s=0,
            total_cost=140,
        ),
    )
    overload_codes = {v.code for v in validate_dispatch_plan(problem, overloaded_plan).violations}
    assert "max_orders_exceeded" in overload_codes
    assert "max_weight_g_exceeded" in overload_codes

    # 2. Malformed route: delivery before pickup, decreasing timestamps, pickup before ready,
    #    exceeding shift_end, and traversing unreachable arc (0 -> 3 is None).
    bad_route = RiderRoute.model_construct(
        rider_id=rider.id,
        stops=(
            RouteStop(
                order_id=o1.id,
                action=StopAction.DELIVERY,
                matrix_index=2,
                planned_at=T0 + timedelta(seconds=100),
            ),
            RouteStop(
                order_id=o1.id,
                action=StopAction.PICKUP,
                matrix_index=0,
                planned_at=T0 + timedelta(seconds=10),  # decreasing AND before ready_at (60s)
            ),
            RouteStop(
                order_id=o2.id,
                action=StopAction.DELIVERY,
                matrix_index=3,  # arc 0 -> 3 is None (unreachable)
                planned_at=rider.shift_end + timedelta(minutes=5),  # outside shift
            ),
        ),
    )
    malformed_route_plan = valid_plan.model_copy(update={"routes": (bad_route,)})
    route_codes = {v.code for v in validate_dispatch_plan(problem, malformed_route_plan).violations}
    assert {
        "delivery_before_pickup",
        "route_time_decreasing",
        "pickup_before_ready",
        "unreachable_arc",
        "stop_outside_shift",
    }.issubset(route_codes)

    # 3. Unaccounted order (empty assignments and empty unassigned_orders).
    empty_plan = valid_plan.model_copy(
        update={
            "assignments": (),
            "unassigned_orders": (),
            "routes": (),
            "objective": ObjectiveBreakdown(
                lateness_s=0,
                travel_time_s=0,
                unassigned_count=0,
                workload_imbalance_s=0,
                total_cost=0,
            ),
        }
    )
    empty_codes = {v.code for v in validate_dispatch_plan(problem, empty_plan).violations}
    assert "unaccounted_order" in empty_codes

    # 4. Duplicate assignment & order marked both assigned and unassigned.
    dup_plan = DispatchPlan.model_construct(
        store_id=STORE_ID,
        based_on_plan_version=0,
        solver_name="malformed",
        solver_time_ms=1,
        status=PlanStatus.SUCCEEDED,
        degraded_reason=None,
        routes=(),
        assignments=(valid_plan.assignments[0], valid_plan.assignments[0]),
        unassigned_orders=(
            UnassignedOrderReason(
                order_id=o1.id,
                reason_code="bad",
                detail="Order marked both assigned and unassigned",
            ),
            UnassignedOrderReason(
                order_id=o2.id,
                reason_code="unreachable_pair",
                detail="Unreachable",
            ),
        ),
        objective=valid_plan.objective,
    )
    dup_codes = {v.code for v in validate_dispatch_plan(problem, dup_plan).violations}
    assert "duplicate_assignment" in dup_codes
    assert "assigned_and_unassigned" in dup_codes
