"""Deterministic assignment explanations derived from solved routes and matrix costs."""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import timedelta
from uuid import UUID

from dispatchiq_core.errors import DomainValidationError
from dispatchiq_core.models import (
    Assignment,
    AssignmentExplanation,
    DispatchProblem,
    Order,
    Rider,
    RiderRoute,
    RiderStatus,
    StopAction,
)


def _location_index(problem: DispatchProblem) -> dict[tuple[float, float], int]:
    index: dict[tuple[float, float], int] = {}
    for position, location in enumerate(problem.matrix_locations):
        index.setdefault((location.latitude, location.longitude), position)
    return index


def _travel_time_s(problem: DispatchProblem, from_index: int, to_index: int) -> int | None:
    return problem.travel_time_matrix_s[from_index][to_index]


def _route_travel_cost_s(
    problem: DispatchProblem,
    route: RiderRoute,
    *,
    start_matrix_index: int,
) -> int | None:
    total = 0
    current = start_matrix_index
    for stop in route.stops:
        leg = _travel_time_s(problem, current, stop.matrix_index)
        if leg is None:
            return None
        total += leg
        current = stop.matrix_index
    return total


def _find_order(problem: DispatchProblem, order_id: UUID) -> Order:
    for order in problem.orders:
        if order.id == order_id:
            return order
    raise DomainValidationError(
        f"Order {order_id} is not present in the dispatch problem",
        details={"order_id": str(order_id)},
    )


def _find_rider(problem: DispatchProblem, rider_id: UUID) -> Rider:
    for rider in problem.riders:
        if rider.id == rider_id:
            return rider
    raise DomainValidationError(
        f"Rider {rider_id} is not present in the dispatch problem",
        details={"rider_id": str(rider_id)},
    )


def _order_weight_by_id(problem: DispatchProblem) -> dict[UUID, int]:
    return {order.id: order.weight_g for order in problem.orders}


def _rider_assigned_load(
    problem: DispatchProblem,
    routes: Sequence[RiderRoute],
) -> dict[UUID, tuple[int, int]]:
    """Return total assigned order count and gram weight per rider (routes + frozen)."""
    weights = _order_weight_by_id(problem)
    counts: dict[UUID, int] = {}
    weight_totals: dict[UUID, int] = {}

    for route in routes:
        order_ids = {stop.order_id for stop in route.stops}
        counts[route.rider_id] = counts.get(route.rider_id, 0) + len(order_ids)
        weight_totals[route.rider_id] = weight_totals.get(route.rider_id, 0) + sum(
            weights.get(order_id, 0) for order_id in order_ids
        )

    for frozen in problem.frozen_assignments:
        counts[frozen.rider_id] = counts.get(frozen.rider_id, 0) + 1
        weight_totals[frozen.rider_id] = weight_totals.get(frozen.rider_id, 0) + weights.get(
            frozen.order_id, 0
        )

    return {
        rider_id: (counts.get(rider_id, 0), weight_totals.get(rider_id, 0))
        for rider_id in set(counts) | set(weight_totals)
    }


def _marginal_cost_s(
    problem: DispatchProblem,
    assignment: Assignment,
    order: Order,
    rider: Rider,
    routes: Sequence[RiderRoute],
    loc_to_index: dict[tuple[float, float], int],
) -> int:
    rider_key = (rider.current_location.latitude, rider.current_location.longitude)
    rider_start_index = loc_to_index.get(rider_key)
    if rider_start_index is None:
        raise DomainValidationError(
            "Rider current_location is not present in matrix_locations",
            details={"rider_id": str(rider.id)},
        )

    route = next((candidate for candidate in routes if candidate.rider_id == rider.id), None)
    if route is not None and any(stop.order_id == order.id for stop in route.stops):
        with_order = _route_travel_cost_s(problem, route, start_matrix_index=rider_start_index)
        remaining_route = RiderRoute(
            rider_id=route.rider_id,
            stops=tuple(stop for stop in route.stops if stop.order_id != order.id),
        )
        without_order = _route_travel_cost_s(
            problem,
            remaining_route,
            start_matrix_index=rider_start_index,
        )
        if with_order is not None and without_order is not None:
            return with_order - without_order

    # Fallback for an assignment whose route was not supplied: direct pickup-delivery path.
    store_index = loc_to_index.get(
        (problem.store.location.latitude, problem.store.location.longitude)
    )
    order_index = loc_to_index.get(
        (order.customer_location.latitude, order.customer_location.longitude)
    )
    if store_index is None or order_index is None:
        raise DomainValidationError("Assignment location is not present in matrix_locations")
    first_leg = _travel_time_s(problem, rider_start_index, store_index)
    second_leg = _travel_time_s(problem, store_index, order_index)
    if first_leg is None or second_leg is None:
        raise DomainValidationError(
            "Assignment requires an unreachable matrix arc",
            details={"order_id": str(order.id), "rider_id": str(rider.id)},
        )
    return first_leg + second_leg


def _next_best_rider_id(
    problem: DispatchProblem,
    order: Order,
    assigned_rider_id: UUID,
    routes: Sequence[RiderRoute],
    loc_to_index: dict[tuple[float, float], int],
) -> UUID | None:
    store_key = (problem.store.location.latitude, problem.store.location.longitude)
    store_index = loc_to_index.get(store_key)
    order_key = (order.customer_location.latitude, order.customer_location.longitude)
    order_index = loc_to_index.get(order_key)
    if store_index is None or order_index is None:
        return None

    delivery_leg = _travel_time_s(problem, store_index, order_index)
    if delivery_leg is None:
        return None

    ready_offset_s = max(
        0,
        math.ceil((order.ready_at - problem.decision_time).total_seconds()),
    )
    load_by_rider = _rider_assigned_load(problem, routes)
    candidates: list[tuple[int, str, UUID]] = []

    for rider in problem.riders:
        if rider.id == assigned_rider_id:
            continue
        if rider.store_id != problem.store.id:
            continue
        if rider.status != RiderStatus.AVAILABLE:
            continue
        if not (rider.shift_start <= problem.decision_time < rider.shift_end):
            continue

        assigned_count, assigned_weight_g = load_by_rider.get(rider.id, (0, 0))
        if assigned_count + 1 > rider.capacity.max_orders:
            continue
        if assigned_weight_g + order.weight_g > rider.capacity.max_weight_g:
            continue

        rider_key = (rider.current_location.latitude, rider.current_location.longitude)
        rider_index = loc_to_index.get(rider_key)
        if rider_index is None:
            continue
        start_leg = _travel_time_s(problem, rider_index, store_index)
        if start_leg is None:
            continue

        pickup_offset_s = max(start_leg, ready_offset_s)
        delivery_offset_s = pickup_offset_s + delivery_leg
        projected_delivery = problem.decision_time + timedelta(seconds=delivery_offset_s)
        if projected_delivery > rider.shift_end:
            continue

        candidates.append((start_leg + delivery_leg, str(rider.id), rider.id))

    if not candidates:
        return None
    candidates.sort(key=lambda item: (item[0], item[1]))
    return candidates[0][2]


def _binding_constraints(
    problem: DispatchProblem,
    assignment: Assignment,
    order: Order,
    rider: Rider,
    routes: Sequence[RiderRoute],
    slack_s: int,
) -> tuple[str, ...]:
    weights = _order_weight_by_id(problem)
    frozen_for_rider = [
        frozen for frozen in problem.frozen_assignments if frozen.rider_id == rider.id
    ]
    frozen_order_ids = {frozen.order_id for frozen in problem.frozen_assignments}

    route = next((candidate for candidate in routes if candidate.rider_id == rider.id), None)
    route_order_ids = (
        {stop.order_id for stop in route.stops if stop.action is StopAction.PICKUP}
        if route is not None
        else set()
    )
    assigned_orders = len(frozen_for_rider) + len(route_order_ids)
    assigned_weight_g = sum(weights.get(frozen.order_id, 0) for frozen in frozen_for_rider) + sum(
        weights.get(order_id, 0) for order_id in route_order_ids
    )

    constraints: list[str] = []
    if assigned_orders == rider.capacity.max_orders:
        constraints.append("max_orders")
    if assigned_weight_g == rider.capacity.max_weight_g:
        constraints.append("max_weight_g")
    if assignment.planned_delivery_at == rider.shift_end:
        constraints.append("shift_end")
    if order.ready_at > problem.decision_time and assignment.planned_pickup_at == order.ready_at:
        constraints.append("ready_at")
    if slack_s <= 0:
        constraints.append("promised_by")
    if order.id in frozen_order_ids or (
        frozen_for_rider
        and (
            assigned_orders == rider.capacity.max_orders
            or assigned_weight_g == rider.capacity.max_weight_g
        )
    ):
        constraints.append("frozen_assignment")

    return tuple(constraints)


def build_assignment_explanation(
    problem: DispatchProblem,
    assignment: Assignment,
    *,
    routes: Sequence[RiderRoute] = (),
) -> AssignmentExplanation:
    """Build a deterministic explanation for one assignment.

    Every field derives from ``problem``, its integer-seconds travel-time matrix, the
    assignment's planned times, and the solved rider routes. The returned ``slack_s`` is
    signed: positive when early, zero on time, and negative when late.
    """
    order = _find_order(problem, assignment.order_id)
    rider = _find_rider(problem, assignment.rider_id)
    loc_to_index = _location_index(problem)

    slack_s = int((order.promised_by - assignment.planned_delivery_at).total_seconds())
    marginal_cost_s = _marginal_cost_s(
        problem,
        assignment,
        order,
        rider,
        routes,
        loc_to_index,
    )
    next_best_rider_id = _next_best_rider_id(
        problem,
        order,
        assignment.rider_id,
        routes,
        loc_to_index,
    )
    binding_constraints = _binding_constraints(
        problem,
        assignment,
        order,
        rider,
        routes,
        slack_s,
    )

    return AssignmentExplanation(
        marginal_cost_s=marginal_cost_s,
        next_best_rider_id=next_best_rider_id,
        slack_s=slack_s,
        binding_constraints=binding_constraints,
    )


__all__ = ["build_assignment_explanation"]
