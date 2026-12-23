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

__all__: list[str] = [
    "FallbackBranch",
    "FallbackLadderConfig",
    "FallbackMode",
    "FallbackOutcome",
    "OptimizerSolver",
    "OrToolsSolverOptions",
    "OrToolsVrptwSolver",
    "build_assignment_explanation",
    "fixed_zone_fcfs",
    "nearest_available_rider",
    "solve_vrptw",
    "solve_with_fallback",
    "validate_problem",
    "validate_solver_options",
]
