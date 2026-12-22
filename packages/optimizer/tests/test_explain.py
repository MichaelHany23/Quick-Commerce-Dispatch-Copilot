"""Focused hand-calculated tests for deterministic assignment explanations."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from uuid import UUID

import pytest
from dispatchiq_core.errors import DomainValidationError
from dispatchiq_core.models import (
    Assignment,
    AssignmentExplanation,
    DispatchProblem,
    GeoPoint,
    Order,
    OrderItem,
    Rider,
    RiderCapacity,
    RiderRoute,
    RiderStatus,
    RouteStop,
    StopAction,
    Store,
    VehicleType,
)
from dispatchiq_optimizer import build_assignment_explanation

T0 = datetime(2026, 12, 13, 10, 0, tzinfo=UTC)

STORE_ID = UUID("00000000-0000-4000-8000-000000000000")
RIDER_A_ID = UUID("00000000-0000-4000-8000-000000000001")
RIDER_B_ID = UUID("00000000-0000-4000-8000-000000000002")
ORDER_1_ID = UUID("00000000-0000-4000-8000-000000000101")
ORDER_2_ID = UUID("00000000-0000-4000-8000-000000000102")
FROZEN_ORDER_ID = UUID("00000000-0000-4000-8000-000000000201")
PLAN_ID = UUID("00000000-0000-4000-8000-000000009001")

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
    max_orders: int = 5,
    max_weight_g: int = 10_000,
    status: RiderStatus = RiderStatus.AVAILABLE,
    shift_end: datetime = T0 + timedelta(hours=4),
) -> Rider:
    return Rider(
        id=rider_id,
        store_id=STORE_ID,
        vehicle_type=VehicleType.SCOOTER,
        capacity=RiderCapacity(max_orders=max_orders, max_weight_g=max_weight_g),
        shift_start=T0 - timedelta(hours=1),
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
) -> tuple[tuple[int | None, ...], ...]:
    rows: list[list[int | None]] = [[None] * size for _ in range(size)]
    for index in range(size):
        rows[index][index] = 0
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
) -> DispatchProblem:
    return DispatchProblem(
        decision_time=T0,
        store=_store(),
        riders=riders,
        orders=orders,
        frozen_assignments=frozen_assignments,
        matrix_locations=locations,
        travel_time_matrix_s=matrix,
    )


def _assignment(
    order_id: UUID,
    rider_id: UUID,
    *,
    pickup_at: datetime,
    delivery_at: datetime,
    sequence: int = 1,
) -> Assignment:
    return Assignment(
        plan_id=PLAN_ID,
        plan_version=1,
        order_id=order_id,
        rider_id=rider_id,
        sequence=sequence,
        planned_pickup_at=pickup_at,
        planned_delivery_at=delivery_at,
        explanation=AssignmentExplanation(marginal_cost_s=0, slack_s=0),
    )


def test_explanation_fields_are_hand_calculated_from_routes_and_matrix() -> None:
    # Locations: 0=store, 1=rider A, 2=rider B, 3=order 1, 4=order 2.
    rider_a = _rider(
        RIDER_A_ID,
        RIDER_A_LOC,
        max_orders=2,
        max_weight_g=2000,
    )
    rider_b = _rider(RIDER_B_ID, RIDER_B_LOC)
    problem = _problem(
        locations=(
            STORE_LOC,
            RIDER_A_LOC,
            RIDER_B_LOC,
            ORDER_1_LOC,
            ORDER_2_LOC,
        ),
        matrix=_matrix(
            5,
            [
                (1, 0, 10),
                (2, 0, 25),
                (0, 3, 20),
                (3, 0, 30),
                (0, 4, 40),
                (4, 0, 50),
                (3, 4, 15),
                (4, 3, 15),
            ],
        ),
        riders=(rider_a, rider_b),
        orders=(
            _order(ORDER_1_ID, ORDER_1_LOC),
            _order(ORDER_2_ID, ORDER_2_LOC),
        ),
    )
    route_a = RiderRoute(
        rider_id=RIDER_A_ID,
        stops=(
            RouteStop(
                order_id=ORDER_1_ID,
                action=StopAction.PICKUP,
                matrix_index=0,
                planned_at=T0 + timedelta(seconds=10),
            ),
            RouteStop(
                order_id=ORDER_1_ID,
                action=StopAction.DELIVERY,
                matrix_index=3,
                planned_at=T0 + timedelta(seconds=30),
            ),
            RouteStop(
                order_id=ORDER_2_ID,
                action=StopAction.PICKUP,
                matrix_index=0,
                planned_at=T0 + timedelta(seconds=60),
            ),
            RouteStop(
                order_id=ORDER_2_ID,
                action=StopAction.DELIVERY,
                matrix_index=4,
                planned_at=T0 + timedelta(seconds=100),
            ),
        ),
    )
    assignment_o1 = _assignment(
        ORDER_1_ID,
        RIDER_A_ID,
        pickup_at=T0 + timedelta(seconds=10),
        delivery_at=T0 + timedelta(seconds=30),
    )
    assignment_o2 = _assignment(
        ORDER_2_ID,
        RIDER_A_ID,
        pickup_at=T0 + timedelta(seconds=60),
        delivery_at=T0 + timedelta(seconds=100),
    )

    o1_explanation = build_assignment_explanation(
        problem,
        assignment_o1,
        routes=(route_a,),
    )
    # Route with both orders: 10 + 20 + 30 + 40 = 100.
    # Removing order 1 leaves rider A -> store (10) + store -> order 2 (40) = 50.
    assert o1_explanation == AssignmentExplanation(
        marginal_cost_s=50,
        next_best_rider_id=RIDER_B_ID,
        slack_s=1470,
        binding_constraints=("max_orders", "max_weight_g"),
    )

    o2_explanation = build_assignment_explanation(
        problem,
        assignment_o2,
        routes=(route_a,),
    )
    # Removing order 2 leaves rider A -> store (10) + store -> order 1 (20) = 30.
    assert o2_explanation == AssignmentExplanation(
        marginal_cost_s=70,
        next_best_rider_id=RIDER_B_ID,
        slack_s=1400,
        binding_constraints=("max_orders", "max_weight_g"),
    )


def test_explanation_signed_slack_ready_binding_and_route_fallback() -> None:
    # Promise window: 940s after creation, valid for the 15-90 minute contract.
    order = _order(
        ORDER_1_ID,
        ORDER_1_LOC,
        created_at=T0 - timedelta(minutes=15),
        ready_at=T0 + timedelta(seconds=30),
        promised_by=T0 + timedelta(seconds=40),
    )
    problem = _problem(
        locations=(STORE_LOC, RIDER_A_LOC, ORDER_1_LOC),
        matrix=_matrix(3, [(1, 0, 20), (0, 2, 40)]),
        riders=(_rider(RIDER_A_ID, RIDER_A_LOC),),
        orders=(order,),
    )
    assignment = _assignment(
        ORDER_1_ID,
        RIDER_A_ID,
        pickup_at=T0 + timedelta(seconds=30),
        delivery_at=T0 + timedelta(seconds=70),
    )

    explanation = build_assignment_explanation(problem, assignment)

    assert explanation == AssignmentExplanation(
        marginal_cost_s=60,
        next_best_rider_id=None,
        slack_s=-30,
        binding_constraints=("ready_at", "promised_by"),
    )


def test_explanation_marks_frozen_occupancy_as_binding() -> None:
    # Locations: 0=store, 1=rider A, 2=order 1, 3=frozen order.
    frozen = _assignment(
        FROZEN_ORDER_ID,
        RIDER_A_ID,
        pickup_at=T0 - timedelta(minutes=1),
        delivery_at=T0 + timedelta(minutes=10),
    )
    rider_a = _rider(
        RIDER_A_ID,
        RIDER_A_LOC,
        max_orders=2,
        max_weight_g=10_000,
    )
    problem = _problem(
        locations=(
            STORE_LOC,
            RIDER_A_LOC,
            ORDER_1_LOC,
            FROZEN_ORDER_LOC,
        ),
        matrix=_matrix(4, [(1, 0, 10), (0, 2, 20), (2, 0, 30)]),
        riders=(rider_a,),
        orders=(
            _order(ORDER_1_ID, ORDER_1_LOC),
            _order(FROZEN_ORDER_ID, FROZEN_ORDER_LOC, weight_g=900),
        ),
        frozen_assignments=(frozen,),
    )
    route_a = RiderRoute(
        rider_id=RIDER_A_ID,
        stops=(
            RouteStop(
                order_id=ORDER_1_ID,
                action=StopAction.PICKUP,
                matrix_index=0,
                planned_at=T0 + timedelta(seconds=10),
            ),
            RouteStop(
                order_id=ORDER_1_ID,
                action=StopAction.DELIVERY,
                matrix_index=2,
                planned_at=T0 + timedelta(seconds=30),
            ),
        ),
    )
    assignment = _assignment(
        ORDER_1_ID,
        RIDER_A_ID,
        pickup_at=T0 + timedelta(seconds=10),
        delivery_at=T0 + timedelta(seconds=30),
    )

    explanation = build_assignment_explanation(
        problem,
        assignment,
        routes=(route_a,),
    )

    # One frozen order plus one new route order fills max_orders=2.
    assert explanation == AssignmentExplanation(
        marginal_cost_s=30,
        next_best_rider_id=None,
        slack_s=1470,
        binding_constraints=("max_orders", "frozen_assignment"),
    )


def test_next_best_rider_respects_status_shift_and_capacity() -> None:
    base_matrix = _matrix(4, [(1, 0, 20), (2, 0, 25), (0, 3, 40)])
    base_locations = (
        STORE_LOC,
        RIDER_A_LOC,
        RIDER_B_LOC,
        ORDER_1_LOC,
    )
    assignment = _assignment(
        ORDER_1_ID,
        RIDER_A_ID,
        pickup_at=T0 + timedelta(seconds=20),
        delivery_at=T0 + timedelta(seconds=60),
    )

    unavailable_problem = _problem(
        locations=base_locations,
        matrix=base_matrix,
        riders=(
            _rider(RIDER_A_ID, RIDER_A_LOC),
            _rider(RIDER_B_ID, RIDER_B_LOC, status=RiderStatus.UNAVAILABLE),
        ),
        orders=(_order(ORDER_1_ID, ORDER_1_LOC),),
    )
    assert build_assignment_explanation(unavailable_problem, assignment).next_best_rider_id is None

    short_shift_problem = _problem(
        locations=base_locations,
        matrix=base_matrix,
        riders=(
            _rider(RIDER_A_ID, RIDER_A_LOC),
            _rider(
                RIDER_B_ID,
                RIDER_B_LOC,
                shift_end=T0 + timedelta(seconds=30),
            ),
        ),
        orders=(_order(ORDER_1_ID, ORDER_1_LOC),),
    )
    assert build_assignment_explanation(short_shift_problem, assignment).next_best_rider_id is None

    frozen = _assignment(
        FROZEN_ORDER_ID,
        RIDER_B_ID,
        pickup_at=T0 - timedelta(minutes=1),
        delivery_at=T0 + timedelta(minutes=5),
    )
    capacity_problem = _problem(
        locations=(
            STORE_LOC,
            RIDER_A_LOC,
            RIDER_B_LOC,
            ORDER_1_LOC,
            FROZEN_ORDER_LOC,
        ),
        matrix=_matrix(5, [(1, 0, 20), (2, 0, 25), (0, 3, 40)]),
        riders=(
            _rider(RIDER_A_ID, RIDER_A_LOC),
            _rider(RIDER_B_ID, RIDER_B_LOC, max_orders=1),
        ),
        orders=(
            _order(ORDER_1_ID, ORDER_1_LOC),
            _order(FROZEN_ORDER_ID, FROZEN_ORDER_LOC),
        ),
        frozen_assignments=(frozen,),
    )
    assert build_assignment_explanation(capacity_problem, assignment).next_best_rider_id is None


def test_explanation_raises_for_unknown_order_or_rider() -> None:
    problem = _problem(
        locations=(STORE_LOC, RIDER_A_LOC, ORDER_1_LOC),
        matrix=_matrix(3, [(1, 0, 20), (0, 2, 40)]),
        riders=(_rider(RIDER_A_ID, RIDER_A_LOC),),
        orders=(_order(ORDER_1_ID, ORDER_1_LOC),),
    )
    assignment = _assignment(
        ORDER_1_ID,
        RIDER_A_ID,
        pickup_at=T0 + timedelta(seconds=20),
        delivery_at=T0 + timedelta(seconds=60),
    )

    with pytest.raises(DomainValidationError):
        build_assignment_explanation(
            problem,
            assignment.model_copy(update={"order_id": ORDER_2_ID}),
        )
    with pytest.raises(DomainValidationError):
        build_assignment_explanation(
            problem,
            assignment.model_copy(update={"rider_id": RIDER_B_ID}),
        )
