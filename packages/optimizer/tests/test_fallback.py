"""Focused unit tests for the O03 fallback ladder and degraded plan contract."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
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
    OrderItem,
    Plan,
    PlanStatus,
    Rider,
    RiderCapacity,
    RiderStatus,
    SolverConfig,
    Store,
    TriggerType,
    VehicleType,
)
from dispatchiq_optimizer.fallback import (
    FallbackBranch,
    FallbackLadderConfig,
    FallbackMode,
    FallbackOutcome,
    solve_with_fallback,
)

T0 = datetime(2026, 12, 13, 10, 0, tzinfo=UTC)
STORE_ID = UUID("00000000-0000-4000-8000-000000000000")
OTHER_STORE_ID = UUID("00000000-0000-4000-8000-000000000099")
RIDER_A_ID = UUID("00000000-0000-4000-8000-000000000001")
ORDER_1_ID = UUID("00000000-0000-4000-8000-000000000101")
ORDER_2_ID = UUID("00000000-0000-4000-8000-000000000102")

STORE_LOC = GeoPoint(latitude=30.0444, longitude=31.2357)
RIDER_A_LOC = GeoPoint(latitude=30.0450, longitude=31.2360)
ORDER_1_LOC = GeoPoint(latitude=30.0470, longitude=31.2380)
ORDER_2_LOC = GeoPoint(latitude=30.0480, longitude=31.2390)


def _store() -> Store:
    return Store(
        id=STORE_ID,
        name="Test Dark Store",
        location=STORE_LOC,
        opens_at=time(0, 0),
        closes_at=time(23, 59),
        prep_time_s=0,
    )


def _rider() -> Rider:
    return Rider(
        id=RIDER_A_ID,
        store_id=STORE_ID,
        vehicle_type=VehicleType.SCOOTER,
        capacity=RiderCapacity(max_orders=4, max_weight_g=10_000),
        shift_start=T0 - timedelta(hours=1),
        shift_end=T0 + timedelta(hours=4),
        status=RiderStatus.AVAILABLE,
        current_location=RIDER_A_LOC,
    )


def _order(order_id: UUID, location: GeoPoint) -> Order:
    created = T0 - timedelta(minutes=5)
    return Order(
        id=order_id,
        store_id=STORE_ID,
        customer_location=location,
        created_at=created,
        ready_at=created + timedelta(minutes=1),
        promised_by=created + timedelta(minutes=30),
        items=(OrderItem(sku="sku-1", name="Item", quantity=1, unit_weight_g=1000),),
        weight_g=1000,
    )


def _problem(*, include_order_2: bool = False) -> DispatchProblem:
    locations: tuple[GeoPoint, ...] = (
        (STORE_LOC, RIDER_A_LOC, ORDER_1_LOC, ORDER_2_LOC)
        if include_order_2
        else (STORE_LOC, RIDER_A_LOC, ORDER_1_LOC)
    )
    size = len(locations)
    matrix = tuple(tuple(0 if r == c else 30 for c in range(size)) for r in range(size))
    orders = (
        (_order(ORDER_1_ID, ORDER_1_LOC), _order(ORDER_2_ID, ORDER_2_LOC))
        if include_order_2
        else (_order(ORDER_1_ID, ORDER_1_LOC),)
    )
    return DispatchProblem(
        decision_time=T0,
        store=_store(),
        riders=(_rider(),),
        orders=orders,
        matrix_locations=locations,
        travel_time_matrix_s=matrix,
        solver_config=SolverConfig(time_limit_ms=100),
    )


def _prior_plan(*, store_id: UUID = STORE_ID, version: int = 2) -> Plan:
    plan_id = uuid4()
    return Plan(
        id=plan_id,
        store_id=store_id,
        version=version,
        created_at=T0 - timedelta(minutes=2),
        trigger=TriggerType.SCHEDULED,
        status=PlanStatus.SUCCEEDED,
        solver_name="ortools_vrptw",
        solver_time_ms=15,
        objective=ObjectiveBreakdown(
            lateness_s=0,
            travel_time_s=60,
            unassigned_count=0,
            workload_imbalance_s=0,
            total_cost=60,
        ),
        input_event_watermark=10,
        assignments=(
            Assignment(
                plan_id=plan_id,
                plan_version=version,
                order_id=ORDER_1_ID,
                rider_id=RIDER_A_ID,
                sequence=1,
                planned_pickup_at=T0 + timedelta(seconds=30),
                planned_delivery_at=T0 + timedelta(seconds=60),
                explanation=AssignmentExplanation(marginal_cost_s=60, slack_s=1440),
            ),
        ),
    )


def test_primary_success_branch_returns_clean_succeeded_plan() -> None:
    problem = _problem()
    heuristic_called = False

    def spy_heuristic(_problem: DispatchProblem) -> DispatchPlan:
        nonlocal heuristic_called
        heuristic_called = True
        raise AssertionError("Heuristic should not be invoked when primary succeeds")

    outcome = solve_with_fallback(
        problem,
        heuristic_solver=spy_heuristic,
        config=FallbackLadderConfig(mode=FallbackMode.ORTOOLS_WITH_FALLBACK),
    )

    assert heuristic_called is False
    assert outcome.branch is FallbackBranch.PRIMARY_SUCCEEDED
    assert outcome.plan is not None
    assert outcome.plan.status is PlanStatus.SUCCEEDED
    assert outcome.plan.degraded_reason is None
    assert outcome.plan.solver_name == "ortools_vrptw"
    assert outcome.alert_message is None
    assert outcome.failure_details == ()


def test_timeout_incumbent_branch_surfaces_degraded_status_without_heuristic() -> None:
    problem = _problem()
    heuristic_called = False

    def timeout_incumbent_primary(p: DispatchProblem) -> DispatchPlan:
        plan_id = uuid4()
        return DispatchPlan(
            store_id=p.store.id,
            based_on_plan_version=p.current_plan_version,
            solver_name="ortools_vrptw",
            solver_time_ms=100,
            status=PlanStatus.DEGRADED,
            degraded_reason=DegradedReason.TIMEOUT_INCUMBENT,
            assignments=(
                Assignment(
                    plan_id=plan_id,
                    plan_version=p.current_plan_version + 1,
                    order_id=ORDER_1_ID,
                    rider_id=RIDER_A_ID,
                    sequence=1,
                    planned_pickup_at=T0 + timedelta(seconds=30),
                    planned_delivery_at=T0 + timedelta(seconds=60),
                    explanation=AssignmentExplanation(marginal_cost_s=60, slack_s=1440),
                ),
            ),
            objective=ObjectiveBreakdown(
                lateness_s=0,
                travel_time_s=60,
                unassigned_count=0,
                workload_imbalance_s=0,
                total_cost=60,
            ),
        )

    def spy_heuristic(_problem: DispatchProblem) -> DispatchPlan:
        nonlocal heuristic_called
        heuristic_called = True
        raise AssertionError("Heuristic should not run when timeout incumbent is valid")

    outcome = solve_with_fallback(
        problem,
        primary_solver=timeout_incumbent_primary,
        heuristic_solver=spy_heuristic,
        config=FallbackLadderConfig(mode=FallbackMode.ORTOOLS_WITH_FALLBACK),
    )

    assert heuristic_called is False
    assert outcome.branch is FallbackBranch.TIMEOUT_INCUMBENT
    assert outcome.plan is not None
    assert outcome.plan.status is PlanStatus.DEGRADED
    assert outcome.plan.degraded_reason is DegradedReason.TIMEOUT_INCUMBENT
    assert outcome.alert_message is not None


def test_primary_failure_and_empty_plan_trigger_labelled_heuristic_fallback() -> None:
    problem = _problem()

    def exploding_primary(_problem: DispatchProblem) -> DispatchPlan:
        raise TimeoutError("OR-Tools exceeded hard deadline")

    outcome = solve_with_fallback(
        problem,
        primary_solver=exploding_primary,
        config=FallbackLadderConfig(mode=FallbackMode.ORTOOLS_WITH_FALLBACK),
    )

    assert outcome.branch is FallbackBranch.HEURISTIC_FALLBACK
    assert outcome.plan is not None
    # Fallback MUST be labelled DEGRADED / HEURISTIC_FALLBACK even when greedy assigns all.
    assert outcome.plan.status is PlanStatus.DEGRADED
    assert outcome.plan.degraded_reason is DegradedReason.HEURISTIC_FALLBACK
    assert outcome.plan.solver_name == "nearest_available_rider"
    assert len(outcome.plan.assignments) == 1
    assert any("TimeoutError" in msg for msg in outcome.failure_details)
    assert outcome.alert_message is not None

    # Primary returning an unlabelled empty success-shaped plan must ALSO be rejected.
    def unlabelled_empty_primary(p: DispatchProblem) -> DispatchPlan:
        return DispatchPlan(
            store_id=p.store.id,
            based_on_plan_version=p.current_plan_version,
            solver_name="broken_solver",
            solver_time_ms=1,
            status=PlanStatus.SUCCEEDED,
            assignments=(),
            unassigned_orders=(),
            objective=ObjectiveBreakdown(
                lateness_s=0,
                travel_time_s=0,
                unassigned_count=0,
                workload_imbalance_s=0,
                total_cost=0,
            ),
        )

    empty_outcome = solve_with_fallback(
        problem,
        primary_solver=unlabelled_empty_primary,
        config=FallbackLadderConfig(mode=FallbackMode.ORTOOLS_WITH_FALLBACK),
    )
    assert empty_outcome.branch is FallbackBranch.HEURISTIC_FALLBACK
    assert empty_outcome.plan is not None
    assert empty_outcome.plan.status is PlanStatus.DEGRADED
    assert empty_outcome.plan.degraded_reason is DegradedReason.HEURISTIC_FALLBACK
    assert any("unaccounted" in msg for msg in empty_outcome.failure_details)


def test_all_new_paths_failing_retains_prior_plan_and_surfaces_dropped_orders() -> None:
    problem = _problem(include_order_2=True)
    prior = _prior_plan(version=2)

    def failing_primary(_problem: DispatchProblem) -> DispatchPlan:
        raise RuntimeError("solver crash")

    def failing_heuristic(_problem: DispatchProblem) -> DispatchPlan:
        raise RuntimeError("heuristic crash")

    outcome = solve_with_fallback(
        problem,
        primary_solver=failing_primary,
        heuristic_solver=failing_heuristic,
        prior_plan=prior,
        config=FallbackLadderConfig(mode=FallbackMode.ORTOOLS_WITH_FALLBACK),
    )

    assert outcome.branch is FallbackBranch.PRIOR_PLAN_RETAINED
    assert outcome.retained_prior_plan_id == prior.id
    assert outcome.retained_prior_plan_version == 2
    assert outcome.plan is not None
    assert outcome.plan.status is PlanStatus.DEGRADED
    assert outcome.plan.degraded_reason is DegradedReason.PRIOR_PLAN_RETAINED
    assert outcome.plan.based_on_plan_version == 2
    assert [a.order_id for a in outcome.plan.assignments] == [ORDER_1_ID]
    assert len(outcome.plan.unassigned_orders) == 1
    assert outcome.plan.unassigned_orders[0].order_id == ORDER_2_ID
    assert outcome.plan.unassigned_orders[0].reason_code == "prior_plan_retained"
    assert outcome.alert_message is not None
    assert len(outcome.failure_details) == 2


def test_heuristic_feature_flag_disabled_skips_heuristic_to_retention_or_failure() -> None:
    problem = _problem()
    prior = _prior_plan(version=3)
    heuristic_called = False

    def failing_primary(_problem: DispatchProblem) -> DispatchPlan:
        raise RuntimeError("primary unavailable")

    def spy_heuristic(_problem: DispatchProblem) -> DispatchPlan:
        nonlocal heuristic_called
        heuristic_called = True
        raise AssertionError("Heuristic must not run when disabled by feature flag")

    retained = solve_with_fallback(
        problem,
        primary_solver=failing_primary,
        heuristic_solver=spy_heuristic,
        prior_plan=prior,
        config=FallbackLadderConfig(
            mode=FallbackMode.ORTOOLS_WITH_FALLBACK,
            enable_heuristic_fallback=False,
        ),
    )
    assert heuristic_called is False
    assert retained.branch is FallbackBranch.PRIOR_PLAN_RETAINED
    assert retained.plan is not None
    assert retained.plan.degraded_reason is DegradedReason.PRIOR_PLAN_RETAINED

    # Without a prior plan, all paths fail explicitly with plan=None (no fake success).
    failed = solve_with_fallback(
        problem,
        primary_solver=failing_primary,
        heuristic_solver=spy_heuristic,
        prior_plan=None,
        config=FallbackLadderConfig(mode=FallbackMode.ORTOOLS_ONLY),
    )
    assert failed.branch is FallbackBranch.ALL_PATHS_FAILED
    assert failed.plan is None
    assert failed.alert_message is not None
    assert len(failed.failure_details) == 2


def test_greedy_only_mode_skips_primary_solver() -> None:
    problem = _problem()

    def spy_primary(_problem: DispatchProblem) -> DispatchPlan:
        raise AssertionError("Primary solver must not run in GREEDY_ONLY mode")

    outcome = solve_with_fallback(
        problem,
        primary_solver=spy_primary,
        config=FallbackLadderConfig(mode=FallbackMode.GREEDY_ONLY),
    )
    assert outcome.branch is FallbackBranch.PRIMARY_SUCCEEDED
    assert outcome.plan is not None
    assert outcome.plan.solver_name == "nearest_available_rider"
    assert outcome.plan.status is PlanStatus.SUCCEEDED


def test_fallback_config_and_store_mismatch_validation() -> None:
    with pytest.raises(DomainValidationError):
        FallbackLadderConfig(mode=cast(Any, "invalid_mode"))
    with pytest.raises(DomainValidationError):
        FallbackLadderConfig(enable_heuristic_fallback=cast(Any, "yes"))
    with pytest.raises(DomainValidationError):
        FallbackOutcome(
            branch=FallbackBranch.ALL_PATHS_FAILED,
            plan=None,
            failure_details=(),
            alert_message="missing details",
        )

    problem = _problem()
    wrong_store_prior = _prior_plan(store_id=OTHER_STORE_ID, version=1)

    def failing_primary(_problem: DispatchProblem) -> DispatchPlan:
        raise RuntimeError("boom")

    with pytest.raises(DomainValidationError):
        solve_with_fallback(
            problem,
            primary_solver=failing_primary,
            prior_plan=wrong_store_prior,
            config=FallbackLadderConfig(mode=FallbackMode.ORTOOLS_ONLY),
        )
