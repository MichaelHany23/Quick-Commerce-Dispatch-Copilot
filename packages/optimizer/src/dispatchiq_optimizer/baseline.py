"""Deterministic baseline dispatch algorithms for DispatchIQ.

Implements nearest-available-rider and fixed-zone/FCFS baselines using the
canonical ``DispatchProblem`` / ``DispatchPlan`` types from ``dispatchiq_core``.
Both algorithms are deterministic, enforce rider status, shift windows,
residual capacity (max_orders and max_weight_g together), reachable matrix
pairs, exact matrix location matching, frozen assignments, and explicit
unassigned-order reasons.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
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
    PlanStatus,
    Rider,
    RiderRoute,
    RiderStatus,
    RouteStop,
    StopAction,
    UnassignedOrderReason,
)

SOLVER_NEAREST_AVAILABLE_RIDER = "nearest_available_rider"
SOLVER_FIXED_ZONE_FCFS = "fixed_zone_fcfs"

_REASON_DETAIL_SUFFIX: dict[str, str] = {
    "rider_not_available": "no rider for the store has AVAILABLE status",
    "rider_outside_shift": "no available rider can complete the order within the shift",
    "rider_at_max_orders": "all otherwise eligible riders reached max_orders capacity",
    "rider_at_max_weight_g": "all otherwise eligible riders would exceed max_weight_g capacity",
    "order_location_missing_from_matrix": "order location is absent from matrix_locations",
    "rider_location_missing_from_matrix": (
        "no eligible rider location is present in matrix_locations"
    ),
    "unreachable_pair": "all candidate rider-order matrix pairs are unreachable",
    "no_available_rider": (
        "no rider satisfies availability, shift, capacity, and reachability constraints"
    ),
    "no_rider_in_order_zone": "no rider for the store is located in the order's H3 zone",
}


@dataclass(frozen=True)
class _EligibleRider:
    """Precomputed eligibility and timing for one rider and one order."""

    rider: Rider
    rider_matrix_index: int
    leg_s: int
    pickup_at: datetime
    delivery_at: datetime


def _location_index(
    matrix_locations: tuple[GeoPoint, ...],
) -> dict[tuple[float, float], int]:
    """Map exact (latitude, longitude) coordinates to matrix index."""
    index: dict[tuple[float, float], int] = {}
    for position, location in enumerate(matrix_locations):
        index.setdefault((location.latitude, location.longitude), position)
    return index


def _plan_id(
    *,
    solver_name: str,
    store_id: UUID,
    decision_time: datetime,
    plan_version: int,
) -> UUID:
    """Build a deterministic UUIDv5 plan identifier."""
    identity = (
        f"dispatchiq-baseline:{solver_name}:{store_id}:{decision_time.isoformat()}:{plan_version}"
    )
    return uuid5(NAMESPACE_URL, identity)


def _unassigned_reason(order_id: UUID, code: str) -> UnassignedOrderReason:
    """Build an explicit, deterministic unassigned-order record."""
    suffix = _REASON_DETAIL_SUFFIX[code]
    detail = f"Order {order_id}: {code}: {suffix}."
    if len(detail) > 256:
        detail = detail[:256]
    return UnassignedOrderReason(order_id=order_id, reason_code=code, detail=detail)


def _select_eligible_riders(
    *,
    problem: DispatchProblem,
    order: Order,
    order_index: int,
    candidates: list[Rider],
    loc_to_index: dict[tuple[float, float], int],
    rider_order_count: dict[UUID, int],
    rider_weight_g: dict[UUID, int],
) -> tuple[list[_EligibleRider], str | None]:
    """Evaluate eligibility rules and return eligible riders or one reason code."""
    available = [rider for rider in candidates if rider.status == RiderStatus.AVAILABLE]
    if not available:
        return [], "rider_not_available"

    in_decision_shift = [
        rider for rider in available if rider.shift_start <= problem.decision_time < rider.shift_end
    ]
    if not in_decision_shift:
        return [], "rider_outside_shift"

    capacity_ok: list[Rider] = []
    capacity_rejections: list[str] = []
    for rider in in_decision_shift:
        if rider_order_count.get(rider.id, 0) >= rider.capacity.max_orders:
            capacity_rejections.append("rider_at_max_orders")
        elif rider_weight_g.get(rider.id, 0) + order.weight_g > rider.capacity.max_weight_g:
            capacity_rejections.append("rider_at_max_weight_g")
        else:
            capacity_ok.append(rider)

    if not capacity_ok:
        if all(code == "rider_at_max_orders" for code in capacity_rejections):
            return [], "rider_at_max_orders"
        if all(code == "rider_at_max_weight_g" for code in capacity_rejections):
            return [], "rider_at_max_weight_g"
        return [], "no_available_rider"

    missing_locations: list[Rider] = []
    unreachable: list[Rider] = []
    timed_candidates: list[_EligibleRider] = []

    for rider in capacity_ok:
        rider_coords = (
            rider.current_location.latitude,
            rider.current_location.longitude,
        )
        rider_index = loc_to_index.get(rider_coords)
        if rider_index is None:
            missing_locations.append(rider)
            continue

        leg_s = problem.travel_time_matrix_s[rider_index][order_index]
        if leg_s is None:
            unreachable.append(rider)
            continue

        pickup_at = problem.decision_time + timedelta(seconds=leg_s)
        delivery_at = pickup_at + timedelta(seconds=leg_s)
        timed_candidates.append(
            _EligibleRider(
                rider=rider,
                rider_matrix_index=rider_index,
                leg_s=leg_s,
                pickup_at=pickup_at,
                delivery_at=delivery_at,
            )
        )

    eligible: list[_EligibleRider] = []
    delivery_outside_shift: list[_EligibleRider] = []
    for candidate in timed_candidates:
        rider = candidate.rider
        if (
            candidate.pickup_at < rider.shift_start
            or candidate.pickup_at > rider.shift_end
            or candidate.delivery_at < rider.shift_start
            or candidate.delivery_at > rider.shift_end
        ):
            delivery_outside_shift.append(candidate)
        else:
            eligible.append(candidate)

    if eligible:
        return eligible, None
    if delivery_outside_shift:
        return [], "rider_outside_shift"
    if missing_locations:
        return [], "rider_location_missing_from_matrix"
    if unreachable:
        return [], "unreachable_pair"
    return [], "no_available_rider"


def _execute_baseline(
    problem: DispatchProblem,
    *,
    solver_name: str,
    fixed_zone: bool,
) -> DispatchPlan:
    """Shared deterministic execution for both baseline algorithms."""
    plan_version = problem.current_plan_version + 1
    plan_id = _plan_id(
        solver_name=solver_name,
        store_id=problem.store.id,
        decision_time=problem.decision_time,
        plan_version=plan_version,
    )
    loc_to_index = _location_index(problem.matrix_locations)
    sorted_riders = tuple(sorted(problem.riders, key=lambda rider: str(rider.id)))

    rider_zones: dict[UUID, str] = {}
    if fixed_zone:
        for rider in sorted_riders:
            rider_zones[rider.id] = point_to_h3(
                latitude=rider.current_location.latitude,
                longitude=rider.current_location.longitude,
                resolution=H3_RESOLUTION,
            )

    frozen_order_ids = {assignment.order_id for assignment in problem.frozen_assignments}
    orders_by_id = {order.id: order for order in problem.orders}

    rider_order_count: dict[UUID, int] = {}
    rider_weight_g: dict[UUID, int] = {}
    for frozen in problem.frozen_assignments:
        rider_order_count[frozen.rider_id] = rider_order_count.get(frozen.rider_id, 0) + 1
        frozen_order = orders_by_id.get(frozen.order_id)
        if frozen_order is not None:
            rider_weight_g[frozen.rider_id] = (
                rider_weight_g.get(frozen.rider_id, 0) + frozen_order.weight_g
            )

    eligible_orders = sorted(
        (order for order in problem.orders if order.id not in frozen_order_ids),
        key=lambda order: (order.created_at, str(order.id)),
    )

    new_assignments: list[Assignment] = []
    routes: list[RiderRoute] = []
    unassigned: list[UnassignedOrderReason] = []
    total_travel_s = 0
    total_lateness_s = 0

    for order in eligible_orders:
        order_index = loc_to_index.get(
            (order.customer_location.latitude, order.customer_location.longitude)
        )
        if order_index is None:
            unassigned.append(_unassigned_reason(order.id, "order_location_missing_from_matrix"))
            continue

        store_riders = [rider for rider in sorted_riders if rider.store_id == problem.store.id]
        if not store_riders:
            unassigned.append(_unassigned_reason(order.id, "no_available_rider"))
            continue

        candidates = store_riders
        if fixed_zone:
            order_zone = point_to_h3(
                latitude=order.customer_location.latitude,
                longitude=order.customer_location.longitude,
                resolution=H3_RESOLUTION,
            )
            candidates = [rider for rider in store_riders if rider_zones[rider.id] == order_zone]
            if not candidates:
                unassigned.append(_unassigned_reason(order.id, "no_rider_in_order_zone"))
                continue

        eligible, reason_code = _select_eligible_riders(
            problem=problem,
            order=order,
            order_index=order_index,
            candidates=candidates,
            loc_to_index=loc_to_index,
            rider_order_count=rider_order_count,
            rider_weight_g=rider_weight_g,
        )
        if not eligible:
            if reason_code is None:
                reason_code = "no_available_rider"
            unassigned.append(_unassigned_reason(order.id, reason_code))
            continue

        ordered = sorted(eligible, key=lambda item: (item.leg_s, str(item.rider.id)))
        selected = ordered[0]
        next_best_rider_id = ordered[1].rider.id if len(ordered) > 1 else None

        late_s = max(0, int((selected.delivery_at - order.promised_by).total_seconds()))
        route_travel_s = selected.leg_s * 2
        total_lateness_s += late_s
        total_travel_s += route_travel_s

        slack_s = max(0, int((order.promised_by - selected.delivery_at).total_seconds()))
        binding_constraints: tuple[str, ...] = ("promised_by",) if slack_s == 0 else ()

        new_assignments.append(
            Assignment(
                plan_id=plan_id,
                plan_version=plan_version,
                order_id=order.id,
                rider_id=selected.rider.id,
                sequence=1,
                planned_pickup_at=selected.pickup_at,
                planned_delivery_at=selected.delivery_at,
                explanation=AssignmentExplanation(
                    marginal_cost_s=selected.leg_s,
                    next_best_rider_id=next_best_rider_id,
                    slack_s=slack_s,
                    binding_constraints=binding_constraints,
                ),
            )
        )
        routes.append(
            RiderRoute(
                rider_id=selected.rider.id,
                stops=(
                    RouteStop(
                        order_id=order.id,
                        action=StopAction.PICKUP,
                        matrix_index=selected.rider_matrix_index,
                        planned_at=selected.pickup_at,
                        frozen=False,
                    ),
                    RouteStop(
                        order_id=order.id,
                        action=StopAction.DELIVERY,
                        matrix_index=order_index,
                        planned_at=selected.delivery_at,
                        frozen=False,
                    ),
                ),
            )
        )
        rider_order_count[selected.rider.id] = rider_order_count.get(selected.rider.id, 0) + 1
        rider_weight_g[selected.rider.id] = (
            rider_weight_g.get(selected.rider.id, 0) + order.weight_g
        )

    routes.sort(key=lambda route: (str(route.rider_id), str(route.stops[0].order_id)))

    status = PlanStatus.SUCCEEDED
    degraded_reason: DegradedReason | None = None
    if unassigned:
        status = PlanStatus.DEGRADED
        degraded_reason = DegradedReason.HEURISTIC_FALLBACK

    config = problem.solver_config
    total_cost = (
        total_lateness_s * config.lateness_weight
        + total_travel_s * config.travel_time_weight
        + len(unassigned) * config.unassigned_penalty
    )
    objective = ObjectiveBreakdown(
        lateness_s=total_lateness_s,
        travel_time_s=total_travel_s,
        unassigned_count=len(unassigned),
        workload_imbalance_s=0,
        total_cost=total_cost,
    )

    return DispatchPlan(
        store_id=problem.store.id,
        based_on_plan_version=problem.current_plan_version,
        solver_name=solver_name,
        solver_time_ms=0,
        status=status,
        degraded_reason=degraded_reason,
        routes=tuple(routes),
        assignments=tuple(problem.frozen_assignments) + tuple(new_assignments),
        unassigned_orders=tuple(unassigned),
        objective=objective,
    )


def nearest_available_rider(problem: DispatchProblem) -> DispatchPlan:
    """Assign each eligible order to the nearest available rider in its store."""
    return _execute_baseline(
        problem,
        solver_name=SOLVER_NEAREST_AVAILABLE_RIDER,
        fixed_zone=False,
    )


def fixed_zone_fcfs(problem: DispatchProblem) -> DispatchPlan:
    """Assign each eligible order FCFS to the nearest rider in the same H3 zone."""
    return _execute_baseline(
        problem,
        solver_name=SOLVER_FIXED_ZONE_FCFS,
        fixed_zone=True,
    )
