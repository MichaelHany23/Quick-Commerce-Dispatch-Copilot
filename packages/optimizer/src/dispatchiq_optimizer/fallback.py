"""Explicit fallback ladder and degraded-plan contract for DispatchIQ optimization.

Implements the O03 fallback ladder behind validated configuration:
1. Primary solver (OR-Tools VRPTW by default) -> ``PlanStatus.SUCCEEDED`` or
   ``PlanStatus.DEGRADED`` with ``DegradedReason.TIMEOUT_INCUMBENT``.
2. Heuristic fallback (``nearest_available_rider`` by default, gated by feature flag)
   -> always labelled ``PlanStatus.DEGRADED`` with ``DegradedReason.HEURISTIC_FALLBACK``.
3. Prior-plan retention (gated by config and availability of a prior plan)
   -> labelled ``PlanStatus.DEGRADED`` with ``DegradedReason.PRIOR_PLAN_RETAINED``,
   preserving prior assignments for active orders and surfacing newly dropped orders.
4. Explicit terminal failure (``FallbackBranch.ALL_PATHS_FAILED``, ``plan=None``)
   when all planning paths fail and no prior plan can be retained.

No branch can silently return an unlabelled empty or success-shaped plan.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from dispatchiq_core.errors import DomainValidationError
from dispatchiq_core.models import (
    Assignment,
    DegradedReason,
    DispatchPlan,
    DispatchProblem,
    ObjectiveBreakdown,
    Plan,
    PlanStatus,
    UnassignedOrderReason,
)

from dispatchiq_optimizer.baseline import nearest_available_rider
from dispatchiq_optimizer.contracts import validate_problem
from dispatchiq_optimizer.ortools_solver import solve_vrptw

SolverCallable = Callable[[DispatchProblem], DispatchPlan]


class FallbackMode(StrEnum):
    """Feature-flagged solver execution modes."""

    ORTOOLS_WITH_FALLBACK = "ortools_with_fallback"
    ORTOOLS_ONLY = "ortools_only"
    GREEDY_ONLY = "greedy_only"


class FallbackBranch(StrEnum):
    """Explicit ladder outcome branch taken while producing a plan."""

    PRIMARY_SUCCEEDED = "primary_succeeded"
    TIMEOUT_INCUMBENT = "timeout_incumbent"
    HEURISTIC_FALLBACK = "heuristic_fallback"
    PRIOR_PLAN_RETAINED = "prior_plan_retained"
    ALL_PATHS_FAILED = "all_paths_failed"


@dataclass(frozen=True)
class FallbackLadderConfig:
    """Validated feature-flag configuration for the O03 fallback ladder."""

    mode: FallbackMode = FallbackMode.ORTOOLS_WITH_FALLBACK
    enable_heuristic_fallback: bool = True
    retain_prior_plan_on_failure: bool = True

    def __post_init__(self) -> None:
        if isinstance(self.mode, str) and not isinstance(self.mode, FallbackMode):
            try:
                object.__setattr__(self, "mode", FallbackMode(self.mode))
            except ValueError as exc:
                raise DomainValidationError(
                    f"Unsupported fallback mode: {self.mode!r}",
                    details={"mode": self.mode},
                ) from exc
        elif not isinstance(self.mode, FallbackMode):
            raise DomainValidationError(
                f"mode must be a FallbackMode, got {type(self.mode).__name__}"
            )
        if not isinstance(self.enable_heuristic_fallback, bool):
            raise DomainValidationError("enable_heuristic_fallback must be a boolean")
        if not isinstance(self.retain_prior_plan_on_failure, bool):
            raise DomainValidationError("retain_prior_plan_on_failure must be a boolean")


@dataclass(frozen=True)
class FallbackOutcome:
    """Explicit, validated result of executing the O03 fallback ladder."""

    branch: FallbackBranch
    plan: DispatchPlan | None
    retained_prior_plan_id: UUID | None = None
    retained_prior_plan_version: int | None = None
    failure_details: tuple[str, ...] = ()
    alert_message: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.branch, FallbackBranch):
            raise DomainValidationError("branch must be a FallbackBranch")
        object.__setattr__(self, "failure_details", tuple(self.failure_details))

        if self.branch is FallbackBranch.ALL_PATHS_FAILED:
            if self.plan is not None:
                raise DomainValidationError("ALL_PATHS_FAILED cannot carry a plan")
            if not self.failure_details:
                raise DomainValidationError("ALL_PATHS_FAILED must record failure_details")
            if not self.alert_message:
                raise DomainValidationError("ALL_PATHS_FAILED must include an alert_message")
            return

        if self.plan is None:
            raise DomainValidationError(f"Branch '{self.branch.value}' requires a DispatchPlan")

        if self.branch is FallbackBranch.PRIMARY_SUCCEEDED:
            if (
                self.plan.status is not PlanStatus.SUCCEEDED
                or self.plan.degraded_reason is not None
            ):
                raise DomainValidationError(
                    "PRIMARY_SUCCEEDED requires status=SUCCEEDED and degraded_reason=None"
                )
        elif self.branch is FallbackBranch.TIMEOUT_INCUMBENT:
            if (
                self.plan.status is not PlanStatus.DEGRADED
                or self.plan.degraded_reason is not DegradedReason.TIMEOUT_INCUMBENT
            ):
                raise DomainValidationError(
                    "TIMEOUT_INCUMBENT requires status=DEGRADED and "
                    "degraded_reason=TIMEOUT_INCUMBENT"
                )
            if not self.alert_message:
                raise DomainValidationError("TIMEOUT_INCUMBENT must include an alert_message")
        elif self.branch is FallbackBranch.HEURISTIC_FALLBACK:
            if (
                self.plan.status is not PlanStatus.DEGRADED
                or self.plan.degraded_reason is not DegradedReason.HEURISTIC_FALLBACK
            ):
                raise DomainValidationError(
                    "HEURISTIC_FALLBACK requires status=DEGRADED and "
                    "degraded_reason=HEURISTIC_FALLBACK"
                )
            if not self.alert_message:
                raise DomainValidationError("HEURISTIC_FALLBACK must include an alert_message")
        elif self.branch is FallbackBranch.PRIOR_PLAN_RETAINED:
            if (
                self.plan.status is not PlanStatus.DEGRADED
                or self.plan.degraded_reason is not DegradedReason.PRIOR_PLAN_RETAINED
            ):
                raise DomainValidationError(
                    "PRIOR_PLAN_RETAINED requires status=DEGRADED and "
                    "degraded_reason=PRIOR_PLAN_RETAINED"
                )
            if self.retained_prior_plan_id is None or self.retained_prior_plan_version is None:
                raise DomainValidationError(
                    "PRIOR_PLAN_RETAINED requires retained_prior_plan_id and "
                    "retained_prior_plan_version"
                )
            if not self.alert_message:
                raise DomainValidationError("PRIOR_PLAN_RETAINED must include an alert_message")


def _validate_candidate_completeness(
    problem: DispatchProblem,
    candidate: DispatchPlan,
    *,
    stage: str,
) -> str | None:
    """Reject unlabelled empty plans or candidates that silently drop eligible orders."""
    if not isinstance(candidate, DispatchPlan):
        return f"{stage} returned non-DispatchPlan object ({type(candidate).__name__})"
    if candidate.store_id != problem.store.id:
        return f"{stage} returned plan for wrong store_id {candidate.store_id}"
    if candidate.status not in {PlanStatus.SUCCEEDED, PlanStatus.DEGRADED}:
        return f"{stage} returned non-publishable status={candidate.status.value}"

    assigned_ids = {assignment.order_id for assignment in candidate.assignments}
    unassigned_ids = {reason.order_id for reason in candidate.unassigned_orders}
    if assigned_ids & unassigned_ids:
        return f"{stage} returned order(s) as both assigned and unassigned"

    frozen_ids = {assignment.order_id for assignment in problem.frozen_assignments}
    missing_frozen = frozen_ids - assigned_ids
    if missing_frozen:
        return f"{stage} dropped {len(missing_frozen)} frozen assignment(s)"

    expected_order_ids = {order.id for order in problem.orders}
    unaccounted = expected_order_ids - (assigned_ids | unassigned_ids)
    if unaccounted:
        return (
            f"{stage} returned incomplete plan missing {len(unaccounted)} "
            "unaccounted order(s) (no unlabelled empty/partial plans allowed)"
        )
    return None


def _build_retained_prior_plan(
    problem: DispatchProblem,
    prior_plan: Plan,
    *,
    elapsed_ms: int,
) -> DispatchPlan:
    """Build a traceable degraded DispatchPlan preserving prior assignments."""
    active_order_ids = {order.id for order in problem.orders}
    retained_by_order: dict[UUID, Assignment] = {}

    for frozen in problem.frozen_assignments:
        retained_by_order[frozen.order_id] = frozen

    for assignment in prior_plan.assignments:
        if assignment.order_id in active_order_ids and assignment.order_id not in retained_by_order:
            retained_by_order[assignment.order_id] = assignment

    retained_assignments = tuple(
        retained_by_order[order_id] for order_id in sorted(retained_by_order, key=str)
    )

    unassigned: list[UnassignedOrderReason] = []
    for order in sorted(problem.orders, key=lambda item: (item.created_at, str(item.id))):
        if order.id in retained_by_order:
            continue
        detail = (
            f"Order {order.id}: prior_plan_retained: all new planning paths failed; "
            f"retained prior plan v{prior_plan.version}."
        )
        unassigned.append(
            UnassignedOrderReason(
                order_id=order.id,
                reason_code=DegradedReason.PRIOR_PLAN_RETAINED.value,
                detail=detail[:256],
            )
        )

    prior_obj = prior_plan.objective
    lateness_s = prior_obj.lateness_s if prior_obj is not None else 0
    travel_time_s = prior_obj.travel_time_s if prior_obj is not None else 0
    workload_imbalance_s = prior_obj.workload_imbalance_s if prior_obj is not None else 0
    unassigned_count = len(unassigned)
    cfg = problem.solver_config
    total_cost = (
        lateness_s * cfg.lateness_weight
        + travel_time_s * cfg.travel_time_weight
        + unassigned_count * cfg.unassigned_penalty
        + workload_imbalance_s * cfg.workload_imbalance_weight
    )

    return DispatchPlan(
        store_id=problem.store.id,
        based_on_plan_version=prior_plan.version,
        solver_name=prior_plan.solver_name,
        solver_time_ms=elapsed_ms,
        status=PlanStatus.DEGRADED,
        degraded_reason=DegradedReason.PRIOR_PLAN_RETAINED,
        routes=(),
        assignments=retained_assignments,
        unassigned_orders=tuple(unassigned),
        objective=ObjectiveBreakdown(
            lateness_s=lateness_s,
            travel_time_s=travel_time_s,
            unassigned_count=unassigned_count,
            workload_imbalance_s=workload_imbalance_s,
            total_cost=total_cost,
        ),
    )


def _retain_or_fail(
    problem: DispatchProblem,
    *,
    prior_plan: Plan | None,
    config: FallbackLadderConfig,
    failure_details: list[str],
    elapsed_ms: int,
) -> FallbackOutcome:
    if config.retain_prior_plan_on_failure and prior_plan is not None:
        if prior_plan.store_id != problem.store.id:
            raise DomainValidationError(
                "prior_plan.store_id does not match problem.store.id",
                details={
                    "prior_plan_store_id": str(prior_plan.store_id),
                    "problem_store_id": str(problem.store.id),
                },
            )
        retained_plan = _build_retained_prior_plan(
            problem,
            prior_plan,
            elapsed_ms=elapsed_ms,
        )
        dropped_count = len(retained_plan.unassigned_orders)
        return FallbackOutcome(
            branch=FallbackBranch.PRIOR_PLAN_RETAINED,
            plan=retained_plan,
            retained_prior_plan_id=prior_plan.id,
            retained_prior_plan_version=prior_plan.version,
            failure_details=tuple(failure_details),
            alert_message=(
                f"All new planning paths failed; retained prior plan v{prior_plan.version} "
                f"({len(retained_plan.assignments)} retained assignments, "
                f"{dropped_count} dropped orders)."
            ),
        )

    return FallbackOutcome(
        branch=FallbackBranch.ALL_PATHS_FAILED,
        plan=None,
        failure_details=tuple(failure_details),
        alert_message=(
            "All planning paths failed and no prior plan was available for retention: "
            + "; ".join(failure_details)
        ),
    )


def solve_with_fallback(
    problem: DispatchProblem,
    *,
    primary_solver: SolverCallable | None = None,
    heuristic_solver: SolverCallable | None = None,
    prior_plan: Plan | None = None,
    config: FallbackLadderConfig | None = None,
) -> FallbackOutcome:
    """Execute the O03 fallback ladder with explicit degraded labeling and retention."""
    validate_problem(problem)
    resolved_config = config if config is not None else FallbackLadderConfig()
    if not isinstance(resolved_config, FallbackLadderConfig):
        raise DomainValidationError("config must be a FallbackLadderConfig instance")

    primary = primary_solver if primary_solver is not None else solve_vrptw
    heuristic = heuristic_solver if heuristic_solver is not None else nearest_available_rider
    failure_details: list[str] = []
    started = time.perf_counter()

    # Direct greedy mode (feature-flag rollback path).
    if resolved_config.mode is FallbackMode.GREEDY_ONLY:
        try:
            candidate = heuristic(problem)
        except Exception as exc:
            failure_details.append(f"greedy_solver raised {type(exc).__name__}: {exc}")
        else:
            invalid_reason = _validate_candidate_completeness(
                problem,
                candidate,
                stage="greedy_solver",
            )
            if invalid_reason is None:
                elapsed_ms = max(0, int(round((time.perf_counter() - started) * 1000)))
                stamped = candidate.model_copy(update={"solver_time_ms": elapsed_ms})
                if stamped.status is PlanStatus.SUCCEEDED:
                    return FallbackOutcome(
                        branch=FallbackBranch.PRIMARY_SUCCEEDED,
                        plan=stamped,
                    )
                degraded = stamped.model_copy(
                    update={
                        "status": PlanStatus.DEGRADED,
                        "degraded_reason": DegradedReason.HEURISTIC_FALLBACK,
                    }
                )
                return FallbackOutcome(
                    branch=FallbackBranch.HEURISTIC_FALLBACK,
                    plan=degraded,
                    alert_message=(
                        f"Greedy solver published degraded plan with "
                        f"{len(degraded.unassigned_orders)} unassigned order(s)."
                    ),
                )
            failure_details.append(invalid_reason)

        elapsed_ms = max(0, int(round((time.perf_counter() - started) * 1000)))
        return _retain_or_fail(
            problem,
            prior_plan=prior_plan,
            config=resolved_config,
            failure_details=failure_details,
            elapsed_ms=elapsed_ms,
        )

    # Rung 1: Primary solver (OR-Tools VRPTW by default).
    try:
        primary_candidate = primary(problem)
    except Exception as exc:
        failure_details.append(f"primary_solver raised {type(exc).__name__}: {exc}")
    else:
        invalid_reason = _validate_candidate_completeness(
            problem,
            primary_candidate,
            stage="primary_solver",
        )
        if invalid_reason is None:
            if primary_candidate.status is PlanStatus.SUCCEEDED:
                return FallbackOutcome(
                    branch=FallbackBranch.PRIMARY_SUCCEEDED,
                    plan=primary_candidate,
                )
            if primary_candidate.degraded_reason is DegradedReason.TIMEOUT_INCUMBENT:
                return FallbackOutcome(
                    branch=FallbackBranch.TIMEOUT_INCUMBENT,
                    plan=primary_candidate,
                    alert_message=(
                        f"Primary solver {primary_candidate.solver_name} hit time budget "
                        f"({primary_candidate.solver_time_ms}ms) and returned a degraded "
                        f"incumbent ({len(primary_candidate.unassigned_orders)} unassigned)."
                    ),
                )
            # Any other degraded primary result (e.g. travel_time_fallback) is surfaced explicitly.
            degraded_reason = primary_candidate.degraded_reason or DegradedReason.HEURISTIC_FALLBACK
            stamped = primary_candidate.model_copy(
                update={
                    "status": PlanStatus.DEGRADED,
                    "degraded_reason": degraded_reason,
                }
            )
            return FallbackOutcome(
                branch=FallbackBranch.HEURISTIC_FALLBACK,
                plan=stamped,
                alert_message=(
                    f"Primary solver {stamped.solver_name} returned degraded plan "
                    f"(reason={degraded_reason.value}, "
                    f"unassigned={len(stamped.unassigned_orders)})."
                ),
            )
        failure_details.append(invalid_reason)

    # Rung 2: Heuristic fallback (gated by feature flag and mode).
    run_heuristic = (
        resolved_config.mode is FallbackMode.ORTOOLS_WITH_FALLBACK
        and resolved_config.enable_heuristic_fallback
    )
    if run_heuristic:
        try:
            fallback_candidate = heuristic(problem)
        except Exception as exc:
            failure_details.append(f"heuristic_fallback raised {type(exc).__name__}: {exc}")
        else:
            invalid_reason = _validate_candidate_completeness(
                problem,
                fallback_candidate,
                stage="heuristic_fallback",
            )
            if invalid_reason is None:
                elapsed_ms = max(0, int(round((time.perf_counter() - started) * 1000)))
                degraded_fallback = fallback_candidate.model_copy(
                    update={
                        "status": PlanStatus.DEGRADED,
                        "degraded_reason": DegradedReason.HEURISTIC_FALLBACK,
                        "solver_time_ms": elapsed_ms,
                    }
                )
                return FallbackOutcome(
                    branch=FallbackBranch.HEURISTIC_FALLBACK,
                    plan=degraded_fallback,
                    failure_details=tuple(failure_details),
                    alert_message=(
                        f"Primary solver failed ({'; '.join(failure_details)}); "
                        f"fell back to {degraded_fallback.solver_name} "
                        f"({len(degraded_fallback.unassigned_orders)} unassigned)."
                    ),
                )
            failure_details.append(invalid_reason)
    else:
        failure_details.append("heuristic_fallback disabled by feature flag")

    # Rung 3: Prior-plan retention or explicit total failure.
    elapsed_ms = max(0, int(round((time.perf_counter() - started) * 1000)))
    return _retain_or_fail(
        problem,
        prior_plan=prior_plan,
        config=resolved_config,
        failure_details=failure_details,
        elapsed_ms=elapsed_ms,
    )


__all__ = [
    "FallbackBranch",
    "FallbackLadderConfig",
    "FallbackMode",
    "FallbackOutcome",
    "SolverCallable",
    "solve_with_fallback",
]
