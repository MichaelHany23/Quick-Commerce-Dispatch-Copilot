"""Independent hard-invariant validator for candidate DispatchPlan outputs (O02).

Checks capacity (both max_orders and max_weight_g), rider eligibility, shift limits,
order uniqueness/accounting, frozen-assignment preservation, pickup-before-delivery,
non-decreasing route timestamps, and matrix travel-time feasibility without mutating
inputs or performing any persistence I/O.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from dispatchiq_core.models import (
    DispatchPlan,
    DispatchProblem,
    PlanStatus,
    RiderStatus,
    StopAction,
)


@dataclass(frozen=True)
class InvariantViolation:
    """Single explicit hard-invariant violation found on a candidate plan."""

    code: str
    message: str
    order_id: UUID | None = None
    rider_id: UUID | None = None


@dataclass(frozen=True)
class PlanValidationResult:
    """Result of validating a DispatchPlan against its source DispatchProblem."""

    valid: bool
    violations: tuple[InvariantViolation, ...]


def validate_dispatch_plan(
    problem: DispatchProblem,
    plan: DispatchPlan,
) -> PlanValidationResult:
    """Validate all hard dispatch invariants on ``plan`` against ``problem``."""
    violations: list[InvariantViolation] = []

    if plan.store_id != problem.store.id:
        violations.append(
            InvariantViolation(
                code="store_mismatch",
                message=f"Plan store_id {plan.store_id} does not match problem store_id "
                f"{problem.store.id}",
            )
        )

    if plan.status is PlanStatus.DEGRADED and plan.degraded_reason is None:
        violations.append(
            InvariantViolation(
                code="missing_degraded_reason",
                message="Degraded plan must specify an explicit degraded_reason",
            )
        )

    if plan.objective.unassigned_count != len(plan.unassigned_orders):
        violations.append(
            InvariantViolation(
                code="unassigned_count_mismatch",
                message=(
                    f"objective.unassigned_count ({plan.objective.unassigned_count}) != "
                    f"len(unassigned_orders) ({len(plan.unassigned_orders)})"
                ),
            )
        )

    orders_by_id = {order.id: order for order in problem.orders}
    riders_by_id = {rider.id: rider for rider in problem.riders}
    frozen_by_order = {assignment.order_id: assignment for assignment in problem.frozen_assignments}
    loc_to_index = {
        (loc.latitude, loc.longitude): idx for idx, loc in enumerate(problem.matrix_locations)
    }

    assigned_by_order: dict[UUID, UUID] = {}
    for assignment in plan.assignments:
        if assignment.order_id in assigned_by_order:
            violations.append(
                InvariantViolation(
                    code="duplicate_assignment",
                    message=f"Order {assignment.order_id} appears multiple times in assignments",
                    order_id=assignment.order_id,
                    rider_id=assignment.rider_id,
                )
            )
        else:
            assigned_by_order[assignment.order_id] = assignment.rider_id

        if assignment.order_id not in orders_by_id and assignment.order_id not in frozen_by_order:
            violations.append(
                InvariantViolation(
                    code="unknown_order",
                    message=f"Assigned order {assignment.order_id} is not in DispatchProblem",
                    order_id=assignment.order_id,
                    rider_id=assignment.rider_id,
                )
            )

    unassigned_ids: set[UUID] = set()
    for reason in plan.unassigned_orders:
        if reason.order_id in unassigned_ids:
            violations.append(
                InvariantViolation(
                    code="duplicate_unassigned",
                    message=f"Order {reason.order_id} appears multiple times in unassigned_orders",
                    order_id=reason.order_id,
                )
            )
        unassigned_ids.add(reason.order_id)
        if reason.order_id in assigned_by_order:
            violations.append(
                InvariantViolation(
                    code="assigned_and_unassigned",
                    message=f"Order {reason.order_id} is both assigned and unassigned",
                    order_id=reason.order_id,
                )
            )

    for order_id in orders_by_id:
        if order_id not in assigned_by_order and order_id not in unassigned_ids:
            violations.append(
                InvariantViolation(
                    code="unaccounted_order",
                    message=f"Problem order {order_id} is neither assigned nor unassigned",
                    order_id=order_id,
                )
            )

    # Frozen assignments must never be dropped or reassigned.
    for frozen_order_id, frozen in frozen_by_order.items():
        actual_rider = assigned_by_order.get(frozen_order_id)
        if actual_rider is None:
            violations.append(
                InvariantViolation(
                    code="frozen_order_dropped",
                    message=f"Frozen order {frozen_order_id} was dropped from plan",
                    order_id=frozen_order_id,
                    rider_id=frozen.rider_id,
                )
            )
        elif actual_rider != frozen.rider_id:
            violations.append(
                InvariantViolation(
                    code="frozen_order_reassigned",
                    message=(
                        f"Frozen order {frozen_order_id} was reassigned from {frozen.rider_id} "
                        f"to {actual_rider}"
                    ),
                    order_id=frozen_order_id,
                    rider_id=actual_rider,
                )
            )

    # Rider eligibility, assignment timing, and P02 dual capacity checks.
    rider_order_count: dict[UUID, int] = {}
    rider_weight_g: dict[UUID, int] = {}

    for assignment in plan.assignments:
        rider = riders_by_id.get(assignment.rider_id)
        order = orders_by_id.get(assignment.order_id)
        is_frozen = assignment.order_id in frozen_by_order

        if rider is None:
            violations.append(
                InvariantViolation(
                    code="unknown_rider",
                    message=f"Assigned rider {assignment.rider_id} is not in DispatchProblem",
                    order_id=assignment.order_id,
                    rider_id=assignment.rider_id,
                )
            )
            continue

        rider_order_count[rider.id] = rider_order_count.get(rider.id, 0) + 1
        if order is not None:
            rider_weight_g[rider.id] = rider_weight_g.get(rider.id, 0) + order.weight_g

        if not is_frozen:
            if rider.store_id != problem.store.id:
                violations.append(
                    InvariantViolation(
                        code="rider_wrong_store",
                        message=f"Rider {rider.id} belongs to store {rider.store_id}",
                        order_id=assignment.order_id,
                        rider_id=rider.id,
                    )
                )
            if rider.status is not RiderStatus.AVAILABLE:
                violations.append(
                    InvariantViolation(
                        code="rider_not_available",
                        message=f"Rider {rider.id} has non-AVAILABLE status {rider.status.value}",
                        order_id=assignment.order_id,
                        rider_id=rider.id,
                    )
                )
            if not (rider.shift_start <= problem.decision_time < rider.shift_end):
                violations.append(
                    InvariantViolation(
                        code="rider_outside_shift",
                        message=f"Rider {rider.id} is outside shift at decision_time",
                        order_id=assignment.order_id,
                        rider_id=rider.id,
                    )
                )
            if assignment.planned_delivery_at < assignment.planned_pickup_at:
                violations.append(
                    InvariantViolation(
                        code="delivery_before_pickup",
                        message=f"Order {assignment.order_id} delivery precedes pickup",
                        order_id=assignment.order_id,
                        rider_id=rider.id,
                    )
                )
            if assignment.planned_delivery_at > rider.shift_end:
                violations.append(
                    InvariantViolation(
                        code="stop_outside_shift",
                        message=f"Order {assignment.order_id} delivery exceeds rider shift_end",
                        order_id=assignment.order_id,
                        rider_id=rider.id,
                    )
                )
            if order is not None and assignment.planned_pickup_at < order.ready_at:
                violations.append(
                    InvariantViolation(
                        code="pickup_before_ready",
                        message=f"Order {assignment.order_id} pickup precedes order ready_at",
                        order_id=assignment.order_id,
                        rider_id=rider.id,
                    )
                )

    for rider_id, count in rider_order_count.items():
        rider = riders_by_id[rider_id]
        if count > rider.capacity.max_orders:
            violations.append(
                InvariantViolation(
                    code="max_orders_exceeded",
                    message=(
                        f"Rider {rider_id} assigned {count} orders exceeding "
                        f"max_orders={rider.capacity.max_orders}"
                    ),
                    rider_id=rider_id,
                )
            )
        weight = rider_weight_g.get(rider_id, 0)
        if weight > rider.capacity.max_weight_g:
            violations.append(
                InvariantViolation(
                    code="max_weight_g_exceeded",
                    message=(
                        f"Rider {rider_id} assigned {weight}g exceeding "
                        f"max_weight_g={rider.capacity.max_weight_g}g"
                    ),
                    rider_id=rider_id,
                )
            )

    # Route stop ordering, shift bounds, pickup-before-delivery, and travel-time feasibility.
    matrix_size = len(problem.travel_time_matrix_s)
    for route in plan.routes:
        rider = riders_by_id.get(route.rider_id)
        if rider is None:
            violations.append(
                InvariantViolation(
                    code="unknown_rider",
                    message=f"Route references unknown rider {route.rider_id}",
                    rider_id=route.rider_id,
                )
            )
            continue

        prev_time: datetime = problem.decision_time
        prev_matrix_index = loc_to_index.get(
            (rider.current_location.latitude, rider.current_location.longitude)
        )
        picked_up: set[UUID] = set()
        delivered: set[UUID] = set()

        for idx, stop in enumerate(route.stops):
            if stop.planned_at < problem.decision_time and not stop.frozen:
                violations.append(
                    InvariantViolation(
                        code="stop_before_decision_time",
                        message=f"Stop {idx} for order {stop.order_id} precedes decision_time",
                        order_id=stop.order_id,
                        rider_id=rider.id,
                    )
                )
            if idx > 0 and stop.planned_at < prev_time:
                violations.append(
                    InvariantViolation(
                        code="route_time_decreasing",
                        message=f"Route stop {idx} time precedes previous stop time",
                        order_id=stop.order_id,
                        rider_id=rider.id,
                    )
                )
            if stop.planned_at > rider.shift_end:
                violations.append(
                    InvariantViolation(
                        code="stop_outside_shift",
                        message=f"Route stop {idx} exceeds rider {rider.id} shift_end",
                        order_id=stop.order_id,
                        rider_id=rider.id,
                    )
                )

            if stop.matrix_index < 0 or stop.matrix_index >= matrix_size:
                violations.append(
                    InvariantViolation(
                        code="invalid_matrix_index",
                        message=f"Stop matrix_index {stop.matrix_index} out of bounds",
                        order_id=stop.order_id,
                        rider_id=rider.id,
                    )
                )
            elif prev_matrix_index is not None:
                leg_s = problem.travel_time_matrix_s[prev_matrix_index][stop.matrix_index]
                if leg_s is None:
                    violations.append(
                        InvariantViolation(
                            code="unreachable_arc",
                            message=(
                                f"Route traverses unreachable arc "
                                f"{prev_matrix_index}->{stop.matrix_index}"
                            ),
                            order_id=stop.order_id,
                            rider_id=rider.id,
                        )
                    )
                elif stop.planned_at < prev_time + timedelta(seconds=leg_s):
                    violations.append(
                        InvariantViolation(
                            code="insufficient_travel_time",
                            message=(
                                f"Stop {idx} arrives earlier than matrix travel time ({leg_s}s)"
                            ),
                            order_id=stop.order_id,
                            rider_id=rider.id,
                        )
                    )

            order = orders_by_id.get(stop.order_id)
            if stop.action is StopAction.PICKUP:
                picked_up.add(stop.order_id)
                if order is not None and stop.planned_at < order.ready_at:
                    violations.append(
                        InvariantViolation(
                            code="pickup_before_ready",
                            message=f"Pickup stop for order {stop.order_id} precedes ready_at",
                            order_id=stop.order_id,
                            rider_id=rider.id,
                        )
                    )
            else:
                if stop.order_id not in picked_up:
                    violations.append(
                        InvariantViolation(
                            code="delivery_before_pickup",
                            message=f"Delivery stop for order {stop.order_id} precedes pickup",
                            order_id=stop.order_id,
                            rider_id=rider.id,
                        )
                    )
                delivered.add(stop.order_id)

            prev_time = stop.planned_at
            prev_matrix_index = stop.matrix_index

        for order_id in sorted(picked_up - delivered, key=str):
            violations.append(
                InvariantViolation(
                    code="unmatched_pickup",
                    message=f"Order {order_id} was picked up without a delivery stop",
                    order_id=order_id,
                    rider_id=rider.id,
                )
            )

    return PlanValidationResult(
        valid=len(violations) == 0,
        violations=tuple(violations),
    )


__all__ = [
    "InvariantViolation",
    "PlanValidationResult",
    "validate_dispatch_plan",
]
