"""DispatchIQ dispatch optimization package."""

from dispatchiq_optimizer.baseline import fixed_zone_fcfs, nearest_available_rider
from dispatchiq_optimizer.contracts import (
    OptimizerSolver,
    OrToolsSolverOptions,
    validate_problem,
    validate_solver_options,
)
from dispatchiq_optimizer.explain import build_assignment_explanation
from dispatchiq_optimizer.fallback import (
    FallbackBranch,
    FallbackLadderConfig,
    FallbackMode,
    FallbackOutcome,
    solve_with_fallback,
)
from dispatchiq_optimizer.ortools_solver import OrToolsVrptwSolver, solve_vrptw
from dispatchiq_optimizer.rolling_horizon import (
    PlanDiff,
    RollingEventBatch,
    RollingHorizonConfig,
    RollingHorizonResult,
    RollingHorizonState,
    coalesce_and_apply_events,
    compute_plan_diff,
    run_rolling_horizon_cycle,
)
from dispatchiq_optimizer.validation import (
    InvariantViolation,
    PlanValidationResult,
    validate_dispatch_plan,
)

__all__: list[str] = [
    "FallbackBranch",
    "FallbackLadderConfig",
    "FallbackMode",
    "FallbackOutcome",
    "InvariantViolation",
    "OptimizerSolver",
    "OrToolsSolverOptions",
    "OrToolsVrptwSolver",
    "PlanDiff",
    "PlanValidationResult",
    "RollingEventBatch",
    "RollingHorizonConfig",
    "RollingHorizonResult",
    "RollingHorizonState",
    "build_assignment_explanation",
    "coalesce_and_apply_events",
    "compute_plan_diff",
    "fixed_zone_fcfs",
    "nearest_available_rider",
    "run_rolling_horizon_cycle",
    "solve_vrptw",
    "solve_with_fallback",
    "validate_dispatch_plan",
    "validate_problem",
    "validate_solver_options",
]
