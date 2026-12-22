"""Bounded static pickup-and-delivery VRPTW solver backed by Google OR-Tools."""

from __future__ import annotations

import math
import time
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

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
    PlanStatus,
    Rider,
    RiderRoute,
    RiderStatus,
    RouteStop,
    StopAction,
    UnassignedOrderReason,
)
from ortools.constraint_solver import (  # type: ignore[import-untyped]
    pywrapcp,
    routing_enums_pb2,
)

from dispatchiq_optimizer.contracts import (
    OrToolsSolverOptions,
    validate_problem,
    validate_solver_options,
)
from dispatchiq_optimizer.explain import build_assignment_explanation

SOLVER_NAME = "ortools_vrptw"

_REASON_DETAIL_SUFFIX: dict[str, str] = {
    "rider_not_available": "no rider for the store has AVAILABLE status",
    "rider_outside_shift": "no available rider can complete the order within the shift",
    "rider_at_max_orders": "all otherwise eligible riders reached max_orders capacity",
    "rider_at_max_weight_g": "all otherwise eligible riders would exceed max_weight_g capacity",
    "no_available_rider": (
        "no rider satisfies availability, shift, capacity, and reachability constraints"
    ),
    "unreachable_pair": "all candidate rider/store/customer matrix pairs are unreachable",
    "solver_unassigned": (
        "the solver left the order unassigned according to the configured objective weights"
    ),
}


def _point_key(point: GeoPoint) -> tuple[float, float]:
    return (point.latitude, point.longitude)


def _location_index(problem: DispatchProblem) -> dict[tuple[float, float], int]:
    index: dict[tuple[float, float], int] = {}
    for position, location in enumerate(problem.matrix_locations):
        index.setdefault(_point_key(location), position)
    return index


def _floor_seconds(delta: timedelta) -> int:
    return int(math.floor(delta.total_seconds()))


def _ceil_seconds(delta: timedelta) -> int:
    return int(math.ceil(delta.total_seconds()))


def _unassigned_reason(order_id: UUID, code: str) -> UnassignedOrderReason:
    suffix = _REASON_DETAIL_SUFFIX[code]
    detail = f"Order {order_id}: {code}: {suffix}."
    if len(detail) > 256:
        detail = detail[:256]
    return UnassignedOrderReason(order_id=order_id, reason_code=code, detail=detail)


def _plan_id(
    *,
    store_id: UUID,
    decision_time: datetime,
    plan_version: int,
) -> UUID:
    identity = (
        f"dispatchiq-optimizer:{SOLVER_NAME}:{store_id}:{decision_time.isoformat()}:{plan_version}"
    )
    return uuid5(NAMESPACE_URL, identity)


@dataclass(frozen=True)
class _RiderCandidate:
    rider: Rider
    start_matrix_index: int
    residual_max_orders: int
    residual_max_weight_g: int


@dataclass(frozen=True)
class _AssignedTimes:
    rider_id: UUID
    order_id: UUID
    pickup_at: datetime
    delivery_at: datetime


def _order_prefilter_reason(
    problem: DispatchProblem,
    order: Order,
    *,
    store_index: int,
    loc_to_index: dict[tuple[float, float], int],
    store_riders: Sequence[Rider],
    available_store_riders: Sequence[Rider],
    in_shift_riders: Sequence[Rider],
    frozen_count_by_rider: dict[UUID, int],
    frozen_weight_by_rider: dict[UUID, int],
    max_arc_s: int,
) -> str | None:
    if not store_riders:
        return "no_available_rider"
    if not available_store_riders:
        return "rider_not_available"
    if not in_shift_riders:
        return "rider_outside_shift"

    order_index = loc_to_index[_point_key(order.customer_location)]
    delivery_leg = problem.travel_time_matrix_s[store_index][order_index]
    ready_offset_s = max(
        0,
        _ceil_seconds(order.ready_at - problem.decision_time),
    )

    capacity_ok: list[Rider] = []
    capacity_rejections: list[str] = []
    for rider in in_shift_riders:
        residual_orders = rider.capacity.max_orders - frozen_count_by_rider.get(rider.id, 0)
        residual_weight_g = rider.capacity.max_weight_g - frozen_weight_by_rider.get(rider.id, 0)
        if residual_orders < 1:
            capacity_rejections.append("rider_at_max_orders")
        elif residual_weight_g < order.weight_g:
            capacity_rejections.append("rider_at_max_weight_g")
        else:
            capacity_ok.append(rider)

    if not capacity_ok:
        if all(code == "rider_at_max_orders" for code in capacity_rejections):
            return "rider_at_max_orders"
        if all(code == "rider_at_max_weight_g" for code in capacity_rejections):
            return "rider_at_max_weight_g"
        return "no_available_rider"

    if delivery_leg is None or delivery_leg > max_arc_s:
        return "unreachable_pair"

    reachable_riders: list[tuple[Rider, int]] = []
    for rider in capacity_ok:
        rider_index = loc_to_index[_point_key(rider.current_location)]
        start_leg = problem.travel_time_matrix_s[rider_index][store_index]
        if start_leg is None or start_leg > max_arc_s:
            continue
        reachable_riders.append((rider, start_leg))

    if not reachable_riders:
        return "unreachable_pair"

    for rider, start_leg in reachable_riders:
        pickup_offset_s = max(start_leg, ready_offset_s)
        delivery_offset_s = pickup_offset_s + delivery_leg
        shift_end_offset_s = _floor_seconds(rider.shift_end - problem.decision_time)
        if delivery_offset_s <= shift_end_offset_s:
            return None

    return "rider_outside_shift"


def _classify_solver_unassigned(
    order: Order,
    *,
    candidates: Sequence[_RiderCandidate],
    assigned_count_by_rider: dict[UUID, int],
    assigned_weight_by_rider: dict[UUID, int],
) -> str:
    """Explain why a solver-feasible order was left unassigned."""
    capacity_rejections: list[str] = []
    has_spare_capacity = False
    for candidate in candidates:
        rider = candidate.rider
        used_orders = assigned_count_by_rider.get(rider.id, 0)
        used_weight_g = assigned_weight_by_rider.get(rider.id, 0)
        if used_orders + 1 > rider.capacity.max_orders:
            capacity_rejections.append("rider_at_max_orders")
            continue
        if used_weight_g + order.weight_g > rider.capacity.max_weight_g:
            capacity_rejections.append("rider_at_max_weight_g")
            continue
        has_spare_capacity = True
        break

    if has_spare_capacity:
        return "solver_unassigned"
    if capacity_rejections and all(code == "rider_at_max_orders" for code in capacity_rejections):
        return "rider_at_max_orders"
    if capacity_rejections and all(code == "rider_at_max_weight_g" for code in capacity_rejections):
        return "rider_at_max_weight_g"
    return "no_available_rider"


class OrToolsVrptwSolver:
    """Stateful wrapper implementing the shared ``OptimizerSolver`` protocol."""

    def __init__(self, options: OrToolsSolverOptions | None = None) -> None:
        self._options = validate_solver_options(
            options if options is not None else OrToolsSolverOptions()
        )

    @property
    def options(self) -> OrToolsSolverOptions:
        return self._options

    def solve(self, problem: DispatchProblem) -> DispatchPlan:
        return solve_vrptw(problem, options=self._options)


def _build_unsolved_plan(
    problem: DispatchProblem,
    *,
    unassigned: Sequence[UnassignedOrderReason],
    status: PlanStatus,
    solver_time_ms: int,
) -> DispatchPlan:
    config = problem.solver_config
    unassigned_count = len(unassigned)
    objective = ObjectiveBreakdown(
        lateness_s=0,
        travel_time_s=0,
        unassigned_count=unassigned_count,
        workload_imbalance_s=0,
        total_cost=unassigned_count * config.unassigned_penalty,
    )
    return DispatchPlan(
        store_id=problem.store.id,
        based_on_plan_version=problem.current_plan_version,
        solver_name=SOLVER_NAME,
        solver_time_ms=solver_time_ms,
        status=status,
        degraded_reason=None,
        routes=(),
        assignments=tuple(problem.frozen_assignments),
        unassigned_orders=tuple(unassigned),
        objective=objective,
    )


def solve_vrptw(
    problem: DispatchProblem,
    *,
    options: OrToolsSolverOptions | None = None,
) -> DispatchPlan:
    """Solve a static pickup-and-delivery VRPTW snapshot with bounded OR-Tools search."""
    validate_problem(problem)
    resolved_options = validate_solver_options(
        options if options is not None else OrToolsSolverOptions()
    )
    config = problem.solver_config
    decision_time = problem.decision_time
    plan_version = problem.current_plan_version + 1
    plan_id = _plan_id(
        store_id=problem.store.id,
        decision_time=decision_time,
        plan_version=plan_version,
    )
    loc_to_index = _location_index(problem)
    store_index = loc_to_index[_point_key(problem.store.location)]
    orders_by_id = {order.id: order for order in problem.orders}

    frozen_ids = {assignment.order_id for assignment in problem.frozen_assignments}
    frozen_count_by_rider: Counter[UUID] = Counter()
    frozen_weight_by_rider: dict[UUID, int] = defaultdict(int)
    for frozen in problem.frozen_assignments:
        frozen_count_by_rider[frozen.rider_id] += 1
        frozen_order = orders_by_id.get(frozen.order_id)
        if frozen_order is not None:
            frozen_weight_by_rider[frozen.rider_id] += frozen_order.weight_g

    store_riders = sorted(
        (rider for rider in problem.riders if rider.store_id == problem.store.id),
        key=lambda rider: str(rider.id),
    )
    available_store_riders = [
        rider for rider in store_riders if rider.status == RiderStatus.AVAILABLE
    ]
    in_shift_riders = [
        rider
        for rider in available_store_riders
        if rider.shift_start <= decision_time < rider.shift_end
    ]

    max_shift_offset_s = 0
    for rider in in_shift_riders:
        offset_s = _floor_seconds(rider.shift_end - decision_time)
        max_shift_offset_s = max(max_shift_offset_s, offset_s)
    if max_shift_offset_s > resolved_options.max_horizon_s:
        raise DomainValidationError(
            "Required planning horizon exceeds OrToolsSolverOptions.max_horizon_s",
            details={
                "required_horizon_s": max_shift_offset_s,
                "max_horizon_s": resolved_options.max_horizon_s,
            },
        )

    candidates: list[_RiderCandidate] = []
    for rider in in_shift_riders:
        residual_orders = rider.capacity.max_orders - frozen_count_by_rider.get(rider.id, 0)
        residual_weight_g = rider.capacity.max_weight_g - frozen_weight_by_rider.get(rider.id, 0)
        if residual_orders <= 0 or residual_weight_g <= 0:
            continue
        candidates.append(
            _RiderCandidate(
                rider=rider,
                start_matrix_index=loc_to_index[_point_key(rider.current_location)],
                residual_max_orders=residual_orders,
                residual_max_weight_g=residual_weight_g,
            )
        )

    eligible_orders = sorted(
        (order for order in problem.orders if order.id not in frozen_ids),
        key=lambda order: (order.created_at, str(order.id)),
    )

    unassigned_by_order: dict[UUID, UnassignedOrderReason] = {}
    feasible_orders: list[Order] = []
    for order in eligible_orders:
        reason_code = _order_prefilter_reason(
            problem,
            order,
            store_index=store_index,
            loc_to_index=loc_to_index,
            store_riders=store_riders,
            available_store_riders=available_store_riders,
            in_shift_riders=in_shift_riders,
            frozen_count_by_rider=dict(frozen_count_by_rider),
            frozen_weight_by_rider=dict(frozen_weight_by_rider),
            max_arc_s=resolved_options.max_arc_s,
        )
        if reason_code is None:
            feasible_orders.append(order)
        else:
            unassigned_by_order[order.id] = _unassigned_reason(order.id, reason_code)

    if not feasible_orders or not candidates:
        for order in feasible_orders:
            reason_code = _classify_solver_unassigned(
                order,
                candidates=candidates,
                assigned_count_by_rider={},
                assigned_weight_by_rider={},
            )
            unassigned_by_order[order.id] = _unassigned_reason(order.id, reason_code)
        ordered_unassigned = tuple(
            unassigned_by_order[order.id]
            for order in eligible_orders
            if order.id in unassigned_by_order
        )
        if not eligible_orders:
            return _build_unsolved_plan(
                problem,
                unassigned=ordered_unassigned,
                status=PlanStatus.SUCCEEDED,
                solver_time_ms=0,
            )
        return _build_unsolved_plan(
            problem,
            unassigned=ordered_unassigned,
            status=PlanStatus.FAILED,
            solver_time_ms=0,
        )

    # Node layout:
    #   [0, V)                        -> per-rider start nodes
    #   [V, 2 * V)                    -> mandatory zero-travel shadow nodes (one per rider)
    #   [2 * V, 2 * V + 2 * O)        -> pickup/delivery pairs per feasible order
    #   [.., .. + V)                  -> per-rider dummy end nodes (zero return travel)
    #
    # Every vehicle is forced through its shadow node immediately after its start so
    # that all candidate riders participate in the workload span cost (including idle
    # riders whose workload is zero). Shadow arcs preserve the original start-location
    # travel cost and do not appear in the resulting RiderRoute.
    vehicle_count = len(candidates)
    start_node_ids = list(range(vehicle_count))
    shadow_node_ids = list(range(vehicle_count, 2 * vehicle_count))
    next_node_id = 2 * vehicle_count
    order_node_map: dict[UUID, tuple[int, int]] = {}
    for order in feasible_orders:
        pickup_node = next_node_id
        delivery_node = next_node_id + 1
        next_node_id += 2
        order_node_map[order.id] = (pickup_node, delivery_node)
    end_node_ids = list(range(next_node_id, next_node_id + vehicle_count))
    num_nodes = next_node_id + vehicle_count

    node_matrix_index: list[int | None] = [None] * num_nodes
    node_stop_info: dict[int, tuple[UUID, StopAction]] = {}
    shadow_node_set = set(shadow_node_ids)
    for vehicle, candidate in enumerate(candidates):
        node_matrix_index[start_node_ids[vehicle]] = candidate.start_matrix_index
        node_matrix_index[shadow_node_ids[vehicle]] = candidate.start_matrix_index
        node_matrix_index[end_node_ids[vehicle]] = None
    for order in feasible_orders:
        pickup_node, delivery_node = order_node_map[order.id]
        node_matrix_index[pickup_node] = store_index
        node_matrix_index[delivery_node] = loc_to_index[_point_key(order.customer_location)]
        node_stop_info[pickup_node] = (order.id, StopAction.PICKUP)
        node_stop_info[delivery_node] = (order.id, StopAction.DELIVERY)

    base_offset_s = min(
        0,
        min(_floor_seconds(order.promised_by - decision_time) for order in feasible_orders),
    )
    start_scaled_s = -base_offset_s
    shift_capacities_scaled = [
        _floor_seconds(candidate.rider.shift_end - decision_time) - base_offset_s
        for candidate in candidates
    ]
    time_slack_max = max(shift_capacities_scaled)

    manager: Any = pywrapcp.RoutingIndexManager(
        num_nodes,
        vehicle_count,
        start_node_ids,
        end_node_ids,
    )
    routing: Any = pywrapcp.RoutingModel(manager)

    forbidden_transit_s = resolved_options.max_horizon_s + resolved_options.max_arc_s + 1
    shadow_after_start = {
        (start_node_ids[vehicle], shadow_node_ids[vehicle]) for vehicle in range(vehicle_count)
    }

    def _arc_seconds(from_node: int, to_node: int) -> int:
        if (from_node, to_node) in shadow_after_start:
            return 0
        from_index = node_matrix_index[from_node]
        to_index = node_matrix_index[to_node]
        if from_index is None or to_index is None:
            return 0
        travel_s = problem.travel_time_matrix_s[from_index][to_index]
        if travel_s is None or travel_s > resolved_options.max_arc_s:
            return forbidden_transit_s
        return travel_s

    def _travel_callback(from_routing_index: int, to_routing_index: int) -> int:
        from_node = int(manager.IndexToNode(from_routing_index))
        to_node = int(manager.IndexToNode(to_routing_index))
        return _arc_seconds(from_node, to_node)

    travel_callback_index: int = int(routing.RegisterTransitCallback(_travel_callback))

    travel_weight = config.travel_time_weight

    def _cost_callback(from_routing_index: int, to_routing_index: int) -> int:
        return _travel_callback(from_routing_index, to_routing_index) * travel_weight

    cost_callback_index: int = int(routing.RegisterTransitCallback(_cost_callback))
    routing.SetArcCostEvaluatorOfAllVehicles(cost_callback_index)

    # Capacity is charged per order assigned to a rider's route (matching the canonical
    # RiderCapacity total-order/total-weight contract), not only the simultaneous load
    # between pickup and delivery. Both pickup and delivery carry the pickup once.
    count_delta: dict[int, int] = {}
    weight_delta: dict[int, int] = {}
    for order in feasible_orders:
        pickup_node, _delivery_node = order_node_map[order.id]
        count_delta[pickup_node] = 1
        weight_delta[pickup_node] = order.weight_g

    def _count_demand(from_routing_index: int) -> int:
        node = int(manager.IndexToNode(from_routing_index))
        return count_delta.get(node, 0)

    def _weight_demand(from_routing_index: int) -> int:
        node = int(manager.IndexToNode(from_routing_index))
        return weight_delta.get(node, 0)

    count_callback_index: int = int(routing.RegisterUnaryTransitCallback(_count_demand))
    weight_callback_index: int = int(routing.RegisterUnaryTransitCallback(_weight_demand))

    routing.AddDimensionWithVehicleCapacity(
        count_callback_index,
        0,
        [candidate.residual_max_orders for candidate in candidates],
        True,
        "OrderCount",
    )
    routing.AddDimensionWithVehicleCapacity(
        weight_callback_index,
        0,
        [candidate.residual_max_weight_g for candidate in candidates],
        True,
        "Weight",
    )
    routing.AddDimensionWithVehicleCapacity(
        travel_callback_index,
        time_slack_max,
        shift_capacities_scaled,
        False,
        "Time",
    )
    time_dimension: Any = routing.GetDimensionOrDie("Time")

    for vehicle in range(vehicle_count):
        start_index = int(routing.Start(vehicle))
        end_index = int(routing.End(vehicle))
        time_dimension.CumulVar(start_index).SetRange(start_scaled_s, start_scaled_s)
        time_dimension.CumulVar(end_index).SetMax(shift_capacities_scaled[vehicle])
        routing.AddVariableMinimizedByFinalizer(time_dimension.CumulVar(end_index))

    for order in feasible_orders:
        pickup_node, delivery_node = order_node_map[order.id]
        pickup_index = int(manager.NodeToIndex(pickup_node))
        delivery_index = int(manager.NodeToIndex(delivery_node))
        ready_offset_s = max(
            0,
            _ceil_seconds(order.ready_at - decision_time),
        )
        time_dimension.CumulVar(pickup_index).SetMin(ready_offset_s - base_offset_s)
        promised_offset_s = _floor_seconds(order.promised_by - decision_time)
        time_dimension.SetCumulVarSoftUpperBound(
            delivery_index,
            promised_offset_s - base_offset_s,
            config.lateness_weight,
        )
        routing.AddPickupAndDelivery(pickup_index, delivery_index)
        routing.solver().Add(routing.VehicleVar(pickup_index) == routing.VehicleVar(delivery_index))
        routing.solver().Add(routing.ActiveVar(pickup_index) == routing.ActiveVar(delivery_index))
        routing.solver().Add(
            time_dimension.CumulVar(pickup_index) <= time_dimension.CumulVar(delivery_index)
        )
        routing.AddDisjunction([pickup_index], config.unassigned_penalty)
        routing.AddDisjunction([delivery_index], 0)
        routing.AddVariableMinimizedByFinalizer(time_dimension.CumulVar(pickup_index))
        routing.AddVariableMinimizedByFinalizer(time_dimension.CumulVar(delivery_index))

    if config.workload_imbalance_weight > 0 and vehicle_count >= 2:
        # Workload span gives max_v(W_v). Inverse work span uses C on the start arc
        # and -travel on subsequent arcs, so each vehicle span is C - W_v and the
        # global span gives max_v(C - W_v) = C - min_v(W_v). Their sum is
        # C + (max_v W_v - min_v W_v); C is a constant that does not change the
        # argmin, and the reported objective is computed directly from extracted routes.
        workload_bound_s = max(
            max(0, _floor_seconds(candidate.rider.shift_end - decision_time))
            for candidate in candidates
        )
        routing.AddDimensionWithVehicleCapacity(
            travel_callback_index,
            0,
            [workload_bound_s] * vehicle_count,
            True,
            "Workload",
        )
        workload_dimension: Any = routing.GetDimensionOrDie("Workload")
        workload_dimension.SetGlobalSpanCostCoefficient(config.workload_imbalance_weight)

        starts_set = set(start_node_ids)

        def _inverse_workload_callback(from_routing_index: int, to_routing_index: int) -> int:
            from_node = int(manager.IndexToNode(from_routing_index))
            to_node = int(manager.IndexToNode(to_routing_index))
            leg_s = _arc_seconds(from_node, to_node)
            if leg_s > workload_bound_s:
                return 0
            if from_node in starts_set:
                return workload_bound_s - leg_s
            return -leg_s

        inverse_callback_index: int = int(
            routing.RegisterTransitCallback(_inverse_workload_callback)
        )
        routing.AddDimensionWithVehicleCapacity(
            inverse_callback_index,
            0,
            [workload_bound_s] * vehicle_count,
            True,
            "InverseWorkload",
        )
        inverse_dimension: Any = routing.GetDimensionOrDie("InverseWorkload")
        inverse_dimension.SetGlobalSpanCostCoefficient(config.workload_imbalance_weight)

    order_node_ids = list(node_stop_info.keys())
    order_routing_indices = [int(manager.NodeToIndex(node)) for node in order_node_ids]
    shadow_routing_indices = [int(manager.NodeToIndex(node)) for node in shadow_node_ids]

    removal_sources: list[tuple[int, int]] = [
        (int(routing.Start(vehicle)), start_node_ids[vehicle]) for vehicle in range(vehicle_count)
    ]
    for node in [*shadow_node_ids, *order_node_ids]:
        removal_sources.append((int(manager.NodeToIndex(node)), node))

    for from_routing_index, from_node in removal_sources:
        next_var: Any = routing.NextVar(from_routing_index)
        if from_node not in start_node_ids:
            for shadow_routing_index in shadow_routing_indices:
                next_var.RemoveValue(shadow_routing_index)
        from_matrix_index = node_matrix_index[from_node]
        if from_matrix_index is None:
            continue
        for to_node, to_routing_index in zip(order_node_ids, order_routing_indices, strict=True):
            # Optional pickup/delivery nodes need the self-loop value in OR-Tools so the
            # solver can leave them unperformed; only forbid real inter-node arcs here.
            if to_node == from_node:
                continue
            to_matrix_index = node_matrix_index[to_node]
            if to_matrix_index is None:
                continue
            travel_s = problem.travel_time_matrix_s[from_matrix_index][to_matrix_index]
            if travel_s is None or travel_s > resolved_options.max_arc_s:
                next_var.RemoveValue(to_routing_index)

    for vehicle in range(vehicle_count):
        routing.NextVar(int(routing.Start(vehicle))).SetValue(shadow_routing_indices[vehicle])

    search_parameters: Any = pywrapcp.DefaultRoutingSearchParameters()
    search_parameters.first_solution_strategy = getattr(
        routing_enums_pb2.FirstSolutionStrategy,
        resolved_options.first_solution_strategy,
    )
    local_search = resolved_options.local_search_metaheuristic
    if local_search == "GUIDED_LOCAL_SEARCH" and vehicle_count == 1 and len(feasible_orders) == 1:
        # Guided local search does not terminate early on a single-rider, single-order
        # instance and returns ROUTING_PARTIAL_SUCCESS_LOCAL_OPTIMUM_NOT_REACHED at
        # time limit even after finding the unique optimum.
        local_search = "GREEDY_DESCENT"
    search_parameters.local_search_metaheuristic = getattr(
        routing_enums_pb2.LocalSearchMetaheuristic,
        local_search,
    )
    search_parameters.time_limit.FromMilliseconds(config.time_limit_ms)
    search_parameters.log_search = resolved_options.log_search
    search_parameters.sat_parameters.random_seed = 0
    routing.solver().ReSeed(0)

    started_at = time.perf_counter()
    assignment: Any = routing.SolveWithParameters(search_parameters)
    elapsed_ms = max(0, int(round((time.perf_counter() - started_at) * 1000)))
    status_code = int(routing.status()) if assignment is not None else 0

    if assignment is None:
        for order in feasible_orders:
            unassigned_by_order[order.id] = _unassigned_reason(order.id, "solver_unassigned")
        ordered_unassigned = tuple(
            unassigned_by_order[order.id]
            for order in eligible_orders
            if order.id in unassigned_by_order
        )
        return _build_unsolved_plan(
            problem,
            unassigned=ordered_unassigned,
            status=PlanStatus.FAILED,
            solver_time_ms=elapsed_ms,
        )

    routes: list[RiderRoute] = []
    assigned_times: dict[UUID, _AssignedTimes] = {}
    route_travel_by_rider: dict[UUID, int] = {}

    for vehicle, candidate in enumerate(candidates):
        current_routing_index = int(routing.Start(vehicle))
        route_entries: list[tuple[int, int]] = []
        while True:
            next_routing_index = int(assignment.Value(routing.NextVar(current_routing_index)))
            if routing.IsEnd(next_routing_index):
                break
            route_entries.append((next_routing_index, int(manager.IndexToNode(next_routing_index))))
            current_routing_index = next_routing_index

        real_entries: list[tuple[int, int]] = []
        for routing_index, node in route_entries:
            if node in shadow_node_set:
                continue
            if node not in node_stop_info:
                raise DomainValidationError(
                    "Solver produced a route containing an unknown node",
                    details={"node": node, "rider_id": str(candidate.rider.id)},
                )
            real_entries.append((routing_index, node))

        if not real_entries:
            continue

        current_matrix_index = candidate.start_matrix_index
        route_travel_s = 0
        planned_order_times: dict[UUID, dict[StopAction, datetime]] = {}
        pickup_order_sequence: list[UUID] = []
        stops: list[RouteStop] = []

        for routing_index, node in real_entries:
            stop_info = node_stop_info[node]
            order_id, action = stop_info
            order = orders_by_id[order_id]
            matrix_index = node_matrix_index[node]
            if matrix_index is None:
                raise DomainValidationError(
                    "Solver produced a route stop without a matrix location",
                    details={"order_id": str(order_id)},
                )
            leg_s = problem.travel_time_matrix_s[current_matrix_index][matrix_index]
            if leg_s is None or leg_s > resolved_options.max_arc_s:
                raise DomainValidationError(
                    "Solver produced a route across a forbidden matrix arc",
                    details={
                        "rider_id": str(candidate.rider.id),
                        "from_matrix_index": current_matrix_index,
                        "to_matrix_index": matrix_index,
                    },
                )
            route_travel_s += leg_s
            planned_offset_s = (
                int(assignment.Value(time_dimension.CumulVar(routing_index))) - start_scaled_s
            )
            if planned_offset_s < 0:
                raise DomainValidationError(
                    "Solver produced a stop before the decision time",
                    details={"order_id": str(order_id)},
                )
            if action is StopAction.PICKUP:
                ready_offset_s = max(
                    0,
                    _ceil_seconds(order.ready_at - decision_time),
                )
                if planned_offset_s < ready_offset_s:
                    raise DomainValidationError(
                        "Solver produced a pickup before order ready_at",
                        details={"order_id": str(order_id)},
                    )
                pickup_order_sequence.append(order_id)
            planned_at = decision_time + timedelta(seconds=planned_offset_s)
            stops.append(
                RouteStop(
                    order_id=order_id,
                    action=action,
                    matrix_index=matrix_index,
                    planned_at=planned_at,
                    frozen=False,
                )
            )
            planned_order_times.setdefault(order_id, {})[action] = planned_at
            current_matrix_index = matrix_index

        last_planned_at = stops[-1].planned_at
        if last_planned_at > candidate.rider.shift_end:
            raise DomainValidationError(
                "Solver produced a route that exceeds the rider shift_end",
                details={
                    "rider_id": str(candidate.rider.id),
                    "route_end": last_planned_at.isoformat(),
                    "shift_end": candidate.rider.shift_end.isoformat(),
                },
            )

        route = RiderRoute(rider_id=candidate.rider.id, stops=tuple(stops))
        routes.append(route)
        route_travel_by_rider[candidate.rider.id] = route_travel_s
        for order_id in pickup_order_sequence:
            times = planned_order_times.get(order_id, {})
            pickup_at = times.get(StopAction.PICKUP)
            delivery_at = times.get(StopAction.DELIVERY)
            if pickup_at is None or delivery_at is None:
                raise DomainValidationError(
                    "Solver produced an incomplete pickup/delivery pair",
                    details={"order_id": str(order_id)},
                )
            assigned_times[order_id] = _AssignedTimes(
                rider_id=candidate.rider.id,
                order_id=order_id,
                pickup_at=pickup_at,
                delivery_at=delivery_at,
            )

    assigned_count_by_rider: Counter[UUID] = Counter()
    assigned_weight_by_rider: dict[UUID, int] = defaultdict(int)
    for item in assigned_times.values():
        assigned_count_by_rider[item.rider_id] += 1
        assigned_weight_by_rider[item.rider_id] += orders_by_id[item.order_id].weight_g
    for frozen in problem.frozen_assignments:
        assigned_count_by_rider[frozen.rider_id] += 1
        frozen_order = orders_by_id.get(frozen.order_id)
        if frozen_order is not None:
            assigned_weight_by_rider[frozen.rider_id] += frozen_order.weight_g

    for order in feasible_orders:
        if order.id not in assigned_times:
            reason_code = _classify_solver_unassigned(
                order,
                candidates=candidates,
                assigned_count_by_rider=dict(assigned_count_by_rider),
                assigned_weight_by_rider=dict(assigned_weight_by_rider),
            )
            unassigned_by_order[order.id] = _unassigned_reason(order.id, reason_code)

    routes.sort(key=lambda route: str(route.rider_id))
    routes_tuple = tuple(routes)

    sequence_by_rider: dict[UUID, int] = {}
    new_assignments: list[Assignment] = []
    for route in routes_tuple:
        for stop in route.stops:
            if stop.action is not StopAction.PICKUP or stop.order_id not in assigned_times:
                continue
            item = assigned_times[stop.order_id]
            sequence = sequence_by_rider.get(item.rider_id, 0) + 1
            sequence_by_rider[item.rider_id] = sequence
            provisional = Assignment(
                plan_id=plan_id,
                plan_version=plan_version,
                order_id=item.order_id,
                rider_id=item.rider_id,
                sequence=sequence,
                planned_pickup_at=item.pickup_at,
                planned_delivery_at=item.delivery_at,
                explanation=AssignmentExplanation(marginal_cost_s=0, slack_s=0),
            )
            explanation = build_assignment_explanation(
                problem,
                provisional,
                routes=routes_tuple,
            )
            new_assignments.append(provisional.model_copy(update={"explanation": explanation}))

    ordered_unassigned = tuple(
        unassigned_by_order[order.id]
        for order in eligible_orders
        if order.id in unassigned_by_order
    )

    total_lateness_s = 0
    for item in assigned_times.values():
        order = orders_by_id[item.order_id]
        total_lateness_s += max(
            0,
            int((item.delivery_at - order.promised_by).total_seconds()),
        )
    total_travel_s = sum(route_travel_by_rider.values())
    if len(candidates) >= 2:
        workloads = [route_travel_by_rider.get(candidate.rider.id, 0) for candidate in candidates]
        workload_imbalance_s = max(workloads) - min(workloads)
    else:
        workload_imbalance_s = 0
    unassigned_count = len(ordered_unassigned)
    total_cost = (
        total_lateness_s * config.lateness_weight
        + total_travel_s * config.travel_time_weight
        + unassigned_count * config.unassigned_penalty
        + workload_imbalance_s * config.workload_imbalance_weight
    )
    objective = ObjectiveBreakdown(
        lateness_s=total_lateness_s,
        travel_time_s=total_travel_s,
        unassigned_count=unassigned_count,
        workload_imbalance_s=workload_imbalance_s,
        total_cost=total_cost,
    )

    success_status = int(routing_enums_pb2.RoutingSearchStatus.ROUTING_SUCCESS)
    optimal_status = int(routing_enums_pb2.RoutingSearchStatus.ROUTING_OPTIMAL)
    if not new_assignments:
        plan_status = PlanStatus.FAILED
        degraded_reason: DegradedReason | None = None
    elif status_code in {success_status, optimal_status}:
        # Guided local search commonly returns ROUTING_SUCCESS after consuming its
        # configured budget; an incumbent accompanied by an explicit timeout/partial
        # status is what distinguishes a degraded timeout result.
        plan_status = PlanStatus.SUCCEEDED
        degraded_reason = None
    else:
        plan_status = PlanStatus.DEGRADED
        degraded_reason = DegradedReason.TIMEOUT_INCUMBENT

    return DispatchPlan(
        store_id=problem.store.id,
        based_on_plan_version=problem.current_plan_version,
        solver_name=SOLVER_NAME,
        solver_time_ms=elapsed_ms,
        status=plan_status,
        degraded_reason=degraded_reason,
        routes=routes_tuple,
        assignments=tuple(problem.frozen_assignments) + tuple(new_assignments),
        unassigned_orders=ordered_unassigned,
        objective=objective,
    )


__all__ = ["OrToolsVrptwSolver", "SOLVER_NAME", "solve_vrptw"]
