"""DispatchIQ dispatch optimization package."""

from dispatchiq_optimizer.baseline import fixed_zone_fcfs, nearest_available_rider
from dispatchiq_optimizer.benchmark import (
    BENCHMARK_VARIANTS,
    VARIANT_FIXED_ZONE,
    VARIANT_GREEDY,
    VARIANT_ORTOOLS,
    BenchmarkConfig,
    BenchmarkDayInput,
    DayVariantMetrics,
    PairedBenchmarkReport,
    PairedMetricComparison,
    bootstrap_paired_ci,
    compare_paired_metrics,
    render_markdown_report,
    replay_day_for_variant,
    run_paired_benchmark,
    wilcoxon_signed_rank,
)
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
    "BENCHMARK_VARIANTS",
    "BenchmarkConfig",
    "BenchmarkDayInput",
    "DayVariantMetrics",
    "FallbackBranch",
    "FallbackLadderConfig",
    "FallbackMode",
    "FallbackOutcome",
    "InvariantViolation",
    "OptimizerSolver",
    "OrToolsSolverOptions",
    "OrToolsVrptwSolver",
    "PairedBenchmarkReport",
    "PairedMetricComparison",
    "PlanDiff",
    "PlanValidationResult",
    "RollingEventBatch",
    "RollingHorizonConfig",
    "RollingHorizonResult",
    "RollingHorizonState",
    "VARIANT_FIXED_ZONE",
    "VARIANT_GREEDY",
    "VARIANT_ORTOOLS",
    "bootstrap_paired_ci",
    "build_assignment_explanation",
    "coalesce_and_apply_events",
    "compare_paired_metrics",
    "compute_plan_diff",
    "fixed_zone_fcfs",
    "nearest_available_rider",
    "render_markdown_report",
    "replay_day_for_variant",
    "run_paired_benchmark",
    "run_rolling_horizon_cycle",
    "solve_vrptw",
    "solve_with_fallback",
    "validate_dispatch_plan",
    "validate_problem",
    "validate_solver_options",
    "wilcoxon_signed_rank",
]
