"""Optimizer-only contracts, configuration, and boundary validation for DispatchIQ.

Canonical domain models (``DispatchProblem``, ``DispatchPlan``, ``Order``, ``Rider``,
``Assignment``, and friends) are owned by :mod:`dispatchiq_core.models` and are imported
here rather than redeclared.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol, runtime_checkable
from uuid import UUID

from dispatchiq_core.errors import DomainValidationError
from dispatchiq_core.models import DispatchPlan, DispatchProblem, GeoPoint, Order, SolverConfig

SUPPORTED_FIRST_SOLUTION_STRATEGIES: frozenset[str] = frozenset(
    {
        "AUTOMATIC",
        "PATH_CHEAPEST_ARC",
        "PATH_MOST_CONSTRAINED_ARC",
        "EVALUATOR_STRATEGY",
        "SAVINGS",
        "PARALLEL_SAVINGS",
        "SWEEP",
        "CHRISTOFIDES",
        "ALL_UNPERFORMED",
        "BEST_INSERTION",
        "PARALLEL_CHEAPEST_INSERTION",
        "SEQUENTIAL_CHEAPEST_INSERTION",
        "LOCAL_CHEAPEST_INSERTION",
        "LOCAL_CHEAPEST_COST_INSERTION",
        "GLOBAL_CHEAPEST_ARC",
        "LOCAL_CHEAPEST_ARC",
        "FIRST_UNBOUND_MIN_VALUE",
    }
)

SUPPORTED_LOCAL_SEARCH_METAHEURISTICS: frozenset[str] = frozenset(
    {
        "AUTOMATIC",
        "GREEDY_DESCENT",
        "GUIDED_LOCAL_SEARCH",
        "SIMULATED_ANNEALING",
        "TABU_SEARCH",
        "GENERIC_TABU_SEARCH",
    }
)

DEFAULT_MAX_HORIZON_S = 7 * 24 * 60 * 60
DEFAULT_MAX_ARC_S = 7 * 24 * 60 * 60


@runtime_checkable
class OptimizerSolver(Protocol):
    """Common protocol implemented by dispatch solvers."""

    def solve(self, problem: DispatchProblem) -> DispatchPlan: ...


def _validate_positive_int(value: object, *, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise DomainValidationError(
            f"{field_name} must be a positive integer",
            details={"field": field_name, "value": repr(value)},
        )
    return value


@dataclass(frozen=True)
class OrToolsSolverOptions:
    """Immutable, validated configuration for the OR-Tools VRPTW solver.

    ``max_horizon_s`` bounds the planning horizon measured from ``decision_time`` to a
    rider's shift end. ``max_arc_s`` bounds an individual matrix arc; larger matrix entries
    are treated as forbidden arcs rather than silently clamped.
    """

    first_solution_strategy: str = "PATH_CHEAPEST_ARC"
    local_search_metaheuristic: str = "GUIDED_LOCAL_SEARCH"
    log_search: bool = False
    max_horizon_s: int = DEFAULT_MAX_HORIZON_S
    max_arc_s: int = DEFAULT_MAX_ARC_S

    def __post_init__(self) -> None:
        if (
            not isinstance(self.first_solution_strategy, str)
            or self.first_solution_strategy not in SUPPORTED_FIRST_SOLUTION_STRATEGIES
        ):
            raise DomainValidationError(
                "Unsupported first_solution_strategy",
                details={"value": repr(self.first_solution_strategy)},
            )
        if (
            not isinstance(self.local_search_metaheuristic, str)
            or self.local_search_metaheuristic not in SUPPORTED_LOCAL_SEARCH_METAHEURISTICS
        ):
            raise DomainValidationError(
                "Unsupported local_search_metaheuristic",
                details={"value": repr(self.local_search_metaheuristic)},
            )
        if not isinstance(self.log_search, bool):
            raise DomainValidationError(
                "log_search must be a boolean",
                details={"value": repr(self.log_search)},
            )
        _validate_positive_int(self.max_horizon_s, field_name="max_horizon_s")
        _validate_positive_int(self.max_arc_s, field_name="max_arc_s")


def validate_solver_options(options: OrToolsSolverOptions) -> OrToolsSolverOptions:
    """Validate options even if a caller constructed them through object internals."""
    if not isinstance(options, OrToolsSolverOptions):
        raise DomainValidationError("options must be an OrToolsSolverOptions instance")
    # Re-run all validation rules without relying solely on frozen dataclass construction.
    OrToolsSolverOptions(
        first_solution_strategy=options.first_solution_strategy,
        local_search_metaheuristic=options.local_search_metaheuristic,
        log_search=options.log_search,
        max_horizon_s=options.max_horizon_s,
        max_arc_s=options.max_arc_s,
    )
    return options


def _require_utc_datetime(value: object, *, field_name: str) -> None:
    if not isinstance(value, datetime):
        raise DomainValidationError(
            f"{field_name} must be a timezone-aware UTC datetime",
            details={"field": field_name},
        )
    if value.tzinfo is None or value.utcoffset() != timedelta(0):
        raise DomainValidationError(
            f"{field_name} must be a timezone-aware UTC datetime",
            details={"field": field_name, "value": value.isoformat()},
        )


def _require_location_index(
    point: GeoPoint,
    *,
    index: dict[tuple[float, float], int],
    field_name: str,
) -> None:
    key = (point.latitude, point.longitude)
    if key not in index:
        raise DomainValidationError(
            f"{field_name} coordinates are not present in matrix_locations",
            details={"field": field_name, "latitude": point.latitude, "longitude": point.longitude},
        )


def validate_problem(problem: DispatchProblem) -> None:
    """Validate a ``DispatchProblem`` at the solver boundary.

    Raises :class:`DomainValidationError` for non-square or non-integer-time matrices,
    negative/boolean matrix entries, missing exact coordinate matches, duplicate entity IDs,
    or non-UTC timestamps. No value is coerced.
    """
    if not isinstance(problem, DispatchProblem):
        raise DomainValidationError("problem must be a DispatchProblem instance")

    _require_utc_datetime(problem.decision_time, field_name="decision_time")

    config = problem.solver_config
    if not isinstance(config, SolverConfig):
        raise DomainValidationError("solver_config must be a SolverConfig instance")
    _validate_positive_int(config.time_limit_ms, field_name="solver_config.time_limit_ms")
    for field_name in ("lateness_weight", "travel_time_weight", "unassigned_penalty"):
        value = getattr(config, field_name)
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise DomainValidationError(
                f"solver_config.{field_name} must be a positive integer",
                details={"field": field_name, "value": repr(value)},
            )
    for field_name in ("stability_penalty", "workload_imbalance_weight"):
        value = getattr(config, field_name)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise DomainValidationError(
                f"solver_config.{field_name} must be a non-negative integer",
                details={"field": field_name, "value": repr(value)},
            )

    locations_raw: Sequence[object] = problem.matrix_locations
    if len(locations_raw) == 0:
        raise DomainValidationError("matrix_locations must contain at least the store location")
    location_index: dict[tuple[float, float], int] = {}
    for position, location in enumerate(locations_raw):
        if not isinstance(location, GeoPoint):
            raise DomainValidationError(
                "matrix_locations entries must be GeoPoint instances",
                details={"index": position},
            )
        location_index.setdefault((location.latitude, location.longitude), position)

    matrix = problem.travel_time_matrix_s
    size = len(locations_raw)
    if len(matrix) != size:
        raise DomainValidationError(
            "travel_time_matrix_s row count must match matrix_locations",
            details={"rows": len(matrix), "locations": size},
        )
    for row_index, row in enumerate(matrix):
        if len(row) != size:
            raise DomainValidationError(
                "travel_time_matrix_s must be square",
                details={"row": row_index, "columns": len(row), "locations": size},
            )
        for column_index, value in enumerate(row):
            if value is None:
                continue
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise DomainValidationError(
                    "travel_time_matrix_s entries must be non-negative integer seconds or None",
                    details={"row": row_index, "column": column_index, "value": repr(value)},
                )

    _require_location_index(
        problem.store.location,
        index=location_index,
        field_name="store.location",
    )

    seen_rider_ids: set[UUID] = set()
    for rider in problem.riders:
        if rider.id in seen_rider_ids:
            raise DomainValidationError(
                "Duplicate rider id in problem.riders",
                details={"rider_id": str(rider.id)},
            )
        seen_rider_ids.add(rider.id)
        _require_utc_datetime(rider.shift_start, field_name="rider.shift_start")
        _require_utc_datetime(rider.shift_end, field_name="rider.shift_end")
        _require_location_index(
            rider.current_location,
            index=location_index,
            field_name="rider.current_location",
        )

    orders_by_id: dict[UUID, Order] = {}
    for order in problem.orders:
        if order.id in orders_by_id:
            raise DomainValidationError(
                "Duplicate order id in problem.orders",
                details={"order_id": str(order.id)},
            )
        orders_by_id[order.id] = order
        _require_utc_datetime(order.created_at, field_name="order.created_at")
        _require_utc_datetime(order.ready_at, field_name="order.ready_at")
        _require_utc_datetime(order.promised_by, field_name="order.promised_by")
        _require_location_index(
            order.customer_location,
            index=location_index,
            field_name="order.customer_location",
        )

    seen_frozen_orders: set[UUID] = set()
    for assignment in problem.frozen_assignments:
        _require_utc_datetime(
            assignment.planned_pickup_at,
            field_name="frozen_assignment.planned_pickup_at",
        )
        _require_utc_datetime(
            assignment.planned_delivery_at,
            field_name="frozen_assignment.planned_delivery_at",
        )
        if assignment.order_id in seen_frozen_orders:
            raise DomainValidationError(
                "Duplicate order id in problem.frozen_assignments",
                details={"order_id": str(assignment.order_id)},
            )
        seen_frozen_orders.add(assignment.order_id)


__all__ = [
    "DEFAULT_MAX_ARC_S",
    "DEFAULT_MAX_HORIZON_S",
    "OptimizerSolver",
    "OrToolsSolverOptions",
    "SUPPORTED_FIRST_SOLUTION_STRATEGIES",
    "SUPPORTED_LOCAL_SEARCH_METAHEURISTICS",
    "validate_problem",
    "validate_solver_options",
]
