"""Paired dispatch benchmark replay engine, bootstrap CIs, and Wilcoxon signed-rank test (O05).

Replays identical event logs through both baseline algorithms (``nearest_available_rider``,
``fixed_zone_fcfs``) and the OR-Tools rolling-horizon optimizer, computes all Section-7
dispatch metrics, and evaluates paired per-day differences with deterministic bootstrap
confidence intervals and two-sided Wilcoxon signed-rank tests.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

from dispatchiq_core.errors import DomainValidationError
from dispatchiq_core.events import (
    AggregateType,
    EventEnvelope,
    EventType,
    OrderAcceptedPayload,
    OrderDeliveredPayload,
    OrderPickedUpPayload,
)
from dispatchiq_core.models import (
    ActorRef,
    ActorType,
    Assignment,
    OrderStatus,
    Rider,
    Store,
)
from dispatchiq_core.ports import TravelTimeProvider

from dispatchiq_optimizer.baseline import fixed_zone_fcfs, nearest_available_rider
from dispatchiq_optimizer.fallback import FallbackLadderConfig, FallbackMode, SolverCallable
from dispatchiq_optimizer.ortools_solver import solve_vrptw
from dispatchiq_optimizer.rolling_horizon import (
    RollingHorizonConfig,
    RollingHorizonState,
    run_rolling_horizon_cycle,
)

VARIANT_GREEDY = "nearest_available_rider"
VARIANT_FIXED_ZONE = "fixed_zone_fcfs"
VARIANT_ORTOOLS = "ortools_rolling"
BENCHMARK_VARIANTS: tuple[str, ...] = (
    VARIANT_GREEDY,
    VARIANT_FIXED_ZONE,
    VARIANT_ORTOOLS,
)

_METRIC_SPECS: tuple[tuple[str, bool], ...] = (
    ("late_order_rate", True),
    ("avg_lateness_s", True),
    ("p95_lateness_s", True),
    ("distance_per_order_m", True),
    ("rider_utilization", False),
    ("orders_per_rider_hour", False),
    ("mean_solve_time_ms", True),
)


def _percentile(values: Sequence[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    rank = (pct / 100.0) * (len(ordered) - 1)
    low = int(math.floor(rank))
    high = int(math.ceil(rank))
    if low == high:
        return float(ordered[low])
    weight = rank - low
    return float(ordered[low] * (1.0 - weight) + ordered[high] * weight)


def bootstrap_paired_ci(
    diffs: Sequence[float],
    *,
    n_resamples: int = 2000,
    confidence: float = 0.95,
    seed: int = 42,
) -> tuple[float, float]:
    """Compute a deterministic percentile bootstrap CI for the mean paired difference."""
    if not diffs:
        raise DomainValidationError("diffs cannot be empty")
    if isinstance(n_resamples, bool) or n_resamples < 100:
        raise DomainValidationError("n_resamples must be an integer >= 100")
    if not (0.0 < confidence < 1.0):
        raise DomainValidationError("confidence must lie strictly in (0, 1)")

    clean = [float(x) for x in diffs]
    if any(not math.isfinite(x) for x in clean):
        raise DomainValidationError("diffs must contain only finite numbers")

    n = len(clean)
    if n == 1:
        return (clean[0], clean[0])

    rng = random.Random(seed)
    means: list[float] = []
    for _ in range(n_resamples):
        total = 0.0
        for _ in range(n):
            total += clean[rng.randrange(n)]
        means.append(total / n)

    alpha = 1.0 - confidence
    lower = _percentile(means, 100.0 * (alpha / 2.0))
    upper = _percentile(means, 100.0 * (1.0 - alpha / 2.0))
    return (lower, upper)


def _rank_abs_with_ties(values: Sequence[float]) -> tuple[list[float], list[int]]:
    """Assign average 1-based ranks to positive magnitudes and return tie group sizes."""
    indexed = sorted(enumerate(values), key=lambda pair: pair[1])
    ranks = [0.0] * len(values)
    tie_sizes: list[int] = []
    i = 0
    while i < len(indexed):
        j = i + 1
        while j < len(indexed) and indexed[j][1] == indexed[i][1]:
            j += 1
        avg_rank = (i + 1 + j) / 2.0
        for k in range(i, j):
            ranks[indexed[k][0]] = avg_rank
        if j - i > 1:
            tie_sizes.append(j - i)
        i = j
    return ranks, tie_sizes


def wilcoxon_signed_rank(diffs: Sequence[float]) -> tuple[float, float]:
    """Compute two-sided Wilcoxon signed-rank statistic ``W`` and ``p``-value.

    Uses exact sign-flip enumeration when the number of non-zero differences is
    ``<= 15`` (with no ties) and a continuity- and tie-corrected normal
    approximation otherwise. Returns ``(0.0, 1.0)`` when all differences are zero.
    """
    if not diffs:
        raise DomainValidationError("diffs cannot be empty")
    clean = [float(x) for x in diffs]
    if any(not math.isfinite(x) for x in clean):
        raise DomainValidationError("diffs must contain only finite numbers")

    non_zero = [x for x in clean if x != 0.0]
    n = len(non_zero)
    if n == 0:
        return (0.0, 1.0)

    magnitudes = [abs(x) for x in non_zero]
    ranks, tie_sizes = _rank_abs_with_ties(magnitudes)
    w_plus = sum(r for x, r in zip(non_zero, ranks, strict=True) if x > 0.0)
    w_minus = sum(r for x, r in zip(non_zero, ranks, strict=True) if x < 0.0)
    statistic = min(w_plus, w_minus)

    if n <= 15 and not tie_sizes:
        # Exact two-sided distribution over all 2^n sign assignments.
        max_sum = n * (n + 1) // 2
        dp = [0] * (max_sum + 1)
        dp[0] = 1
        for rank_int in range(1, n + 1):
            for s in range(max_sum, rank_int - 1, -1):
                dp[s] += dp[s - rank_int]
        stat_int = int(round(statistic))
        tail = sum(dp[: stat_int + 1])
        p_value = min(1.0, (2.0 * tail) / (1 << n))
        return (statistic, p_value)

    mean_w = n * (n + 1) / 4.0
    tie_correction = sum(t * (t * t - 1) for t in tie_sizes) / 48.0
    variance = (n * (n + 1) * (2 * n + 1) / 24.0) - tie_correction
    if variance <= 0.0:
        return (statistic, 1.0)
    z_score = (abs(w_plus - mean_w) - 0.5) / math.sqrt(variance)
    z_score = max(0.0, z_score)
    p_value = min(1.0, math.erfc(z_score / math.sqrt(2.0)))
    return (statistic, p_value)


@dataclass(frozen=True)
class BenchmarkConfig:
    """Validated configuration for paired benchmark replay and statistics."""

    replan_interval_minutes: int = 15
    solver_time_limit_ms: int = 250
    assumed_speed_mps: int = 10
    bootstrap_resamples: int = 2000
    confidence_level: float = 0.95
    alpha: float = 0.05
    bootstrap_seed: int = 42
    stability_penalty: int = 120
    min_improvement_threshold: int = 120

    def __post_init__(self) -> None:
        for name in (
            "replan_interval_minutes",
            "solver_time_limit_ms",
            "assumed_speed_mps",
            "bootstrap_resamples",
        ):
            val = getattr(self, name)
            if isinstance(val, bool) or not isinstance(val, int) or val <= 0:
                raise DomainValidationError(f"{name} must be a positive integer")
        if not (0.0 < self.confidence_level < 1.0):
            raise DomainValidationError("confidence_level must lie in (0, 1)")
        if not (0.0 < self.alpha < 1.0):
            raise DomainValidationError("alpha must lie in (0, 1)")

    def to_dict(self) -> dict[str, Any]:
        return {
            "alpha": self.alpha,
            "assumed_speed_mps": self.assumed_speed_mps,
            "bootstrap_resamples": self.bootstrap_resamples,
            "bootstrap_seed": self.bootstrap_seed,
            "confidence_level": self.confidence_level,
            "min_improvement_threshold": self.min_improvement_threshold,
            "replan_interval_minutes": self.replan_interval_minutes,
            "solver_time_limit_ms": self.solver_time_limit_ms,
            "stability_penalty": self.stability_penalty,
        }


@dataclass(frozen=True)
class BenchmarkDayInput:
    """Single simulated store-day input replayed identically across all variants."""

    day_id: str
    seed: int
    store: Store
    riders: tuple[Rider, ...]
    events: tuple[EventEnvelope, ...]


@dataclass(frozen=True)
class DayVariantMetrics:
    """Section-7 dispatch metrics for one (day, seed, variant) replay."""

    day_id: str
    seed: int
    variant: str
    total_orders: int
    assigned_orders: int
    unassigned_orders: int
    late_order_rate: float
    avg_lateness_s: float
    p95_lateness_s: float
    distance_per_order_m: float
    rider_utilization: float
    orders_per_rider_hour: float
    mean_solve_time_ms: float
    p95_solve_time_ms: float
    cycles_run: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "assigned_orders": self.assigned_orders,
            "avg_lateness_s": self.avg_lateness_s,
            "cycles_run": self.cycles_run,
            "day_id": self.day_id,
            "distance_per_order_m": self.distance_per_order_m,
            "late_order_rate": self.late_order_rate,
            "mean_solve_time_ms": self.mean_solve_time_ms,
            "orders_per_rider_hour": self.orders_per_rider_hour,
            "p95_lateness_s": self.p95_lateness_s,
            "p95_solve_time_ms": self.p95_solve_time_ms,
            "rider_utilization": self.rider_utilization,
            "seed": self.seed,
            "total_orders": self.total_orders,
            "unassigned_orders": self.unassigned_orders,
            "variant": self.variant,
        }


@dataclass(frozen=True)
class PairedMetricComparison:
    """Paired statistical comparison of ``candidate - baseline`` for one metric."""

    metric_name: str
    lower_is_better: bool
    sample_size: int
    baseline_mean: float
    candidate_mean: float
    mean_diff: float
    median_diff: float
    ci_lower: float
    ci_upper: float
    wilcoxon_statistic: float
    wilcoxon_p_value: float
    outcome: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "baseline_mean": self.baseline_mean,
            "candidate_mean": self.candidate_mean,
            "ci_lower": self.ci_lower,
            "ci_upper": self.ci_upper,
            "lower_is_better": self.lower_is_better,
            "mean_diff": self.mean_diff,
            "median_diff": self.median_diff,
            "metric_name": self.metric_name,
            "outcome": self.outcome,
            "sample_size": self.sample_size,
            "wilcoxon_p_value": self.wilcoxon_p_value,
            "wilcoxon_statistic": self.wilcoxon_statistic,
        }


@dataclass(frozen=True)
class PairedBenchmarkReport:
    """Complete paired benchmark report with per-day metrics, statistics, and hash."""

    config: BenchmarkConfig
    metadata: dict[str, Any]
    day_results: tuple[DayVariantMetrics, ...]
    comparisons_vs_greedy: tuple[PairedMetricComparison, ...]
    comparisons_vs_fixed_zone: tuple[PairedMetricComparison, ...]
    report_hash: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "comparisons_vs_fixed_zone": [c.to_dict() for c in self.comparisons_vs_fixed_zone],
            "comparisons_vs_greedy": [c.to_dict() for c in self.comparisons_vs_greedy],
            "config": self.config.to_dict(),
            "day_results": [r.to_dict() for r in self.day_results],
            "metadata": self.metadata,
            "report_hash": self.report_hash,
        }


def compare_paired_metrics(
    baseline_values: Sequence[float],
    candidate_values: Sequence[float],
    *,
    metric_name: str,
    lower_is_better: bool,
    bootstrap_resamples: int = 2000,
    confidence: float = 0.95,
    alpha: float = 0.05,
    seed: int = 42,
) -> PairedMetricComparison:
    """Compare aligned paired metric arrays with bootstrap CI and Wilcoxon signed-rank test."""
    if not baseline_values or len(baseline_values) != len(candidate_values):
        raise DomainValidationError(
            "baseline_values and candidate_values must be non-empty and equal length"
        )
    base = [float(v) for v in baseline_values]
    cand = [float(v) for v in candidate_values]
    diffs = [c - b for b, c in zip(base, cand, strict=True)]

    n = len(diffs)
    baseline_mean = sum(base) / n
    candidate_mean = sum(cand) / n
    mean_diff = sum(diffs) / n
    median_diff = _percentile(diffs, 50.0)
    ci_lower, ci_upper = bootstrap_paired_ci(
        diffs,
        n_resamples=bootstrap_resamples,
        confidence=confidence,
        seed=seed,
    )
    w_stat, p_value = wilcoxon_signed_rank(diffs)

    if lower_is_better:
        if p_value < alpha and ci_upper < 0.0:
            outcome = "improved"
        elif p_value < alpha and ci_lower > 0.0:
            outcome = "regressed"
        else:
            outcome = "inconclusive"
    else:
        if p_value < alpha and ci_lower > 0.0:
            outcome = "improved"
        elif p_value < alpha and ci_upper < 0.0:
            outcome = "regressed"
        else:
            outcome = "inconclusive"

    return PairedMetricComparison(
        metric_name=metric_name,
        lower_is_better=lower_is_better,
        sample_size=n,
        baseline_mean=baseline_mean,
        candidate_mean=candidate_mean,
        mean_diff=mean_diff,
        median_diff=median_diff,
        ci_lower=ci_lower,
        ci_upper=ci_upper,
        wilcoxon_statistic=w_stat,
        wilcoxon_p_value=p_value,
        outcome=outcome,
    )


def _variant_solver(
    variant: str,
) -> tuple[FallbackLadderConfig, SolverCallable | None, SolverCallable | None]:
    if variant == VARIANT_GREEDY:
        return (
            FallbackLadderConfig(mode=FallbackMode.GREEDY_ONLY),
            None,
            nearest_available_rider,
        )
    if variant == VARIANT_FIXED_ZONE:
        return (
            FallbackLadderConfig(mode=FallbackMode.GREEDY_ONLY),
            None,
            fixed_zone_fcfs,
        )
    if variant == VARIANT_ORTOOLS:
        return (
            FallbackLadderConfig(mode=FallbackMode.ORTOOLS_WITH_FALLBACK),
            solve_vrptw,
            nearest_available_rider,
        )
    raise DomainValidationError(f"Unsupported benchmark variant: {variant!r}")


def replay_day_for_variant(
    day_input: BenchmarkDayInput,
    *,
    variant: str,
    travel_time_provider: TravelTimeProvider,
    config: BenchmarkConfig,
) -> DayVariantMetrics:
    """Replay one simulated store-day chronologically through a single dispatch variant."""
    fallback_cfg, primary_solver, heuristic_solver = _variant_solver(variant)
    rolling_cfg = RollingHorizonConfig(
        stability_penalty=config.stability_penalty,
        min_improvement_threshold=config.min_improvement_threshold,
        solver_time_limit_ms=config.solver_time_limit_ms,
        fallback_config=fallback_cfg,
    )

    store_events = sorted(
        (e for e in day_input.events if e.event_type is EventType.ORDER_CREATED),
        key=lambda e: (e.occurred_at, str(e.event_id)),
    )
    if not store_events:
        return DayVariantMetrics(
            day_id=day_input.day_id,
            seed=day_input.seed,
            variant=variant,
            total_orders=0,
            assigned_orders=0,
            unassigned_orders=0,
            late_order_rate=0.0,
            avg_lateness_s=0.0,
            p95_lateness_s=0.0,
            distance_per_order_m=0.0,
            rider_utilization=0.0,
            orders_per_rider_hour=0.0,
            mean_solve_time_ms=0.0,
            p95_solve_time_ms=0.0,
            cycles_run=0,
        )

    step = timedelta(minutes=config.replan_interval_minutes)
    first_ts = store_events[0].occurred_at
    last_ts = store_events[-1].occurred_at + step

    state = RollingHorizonState(
        store=day_input.store,
        riders=day_input.riders,
        orders=(),
    )

    event_idx = 0
    seq_counter = 0
    solve_times_ms: list[float] = []
    final_assignments: dict[UUID, Assignment] = {}
    total_travel_s = 0
    cycles_run = 0

    tick = first_ts + step
    while tick <= last_ts:
        batch: list[tuple[int, EventEnvelope]] = []
        while event_idx < len(store_events) and store_events[event_idx].occurred_at <= tick:
            seq_counter += 1
            batch.append((seq_counter, store_events[event_idx]))
            event_idx += 1

        # Advance order lifecycle deterministically based on prior published plan ETAs.
        if state.current_plan is not None:
            orders_by_id = {o.id: o for o in state.orders}
            for assignment in state.current_plan.assignments:
                order = orders_by_id.get(assignment.order_id)
                if order is None:
                    continue
                if order.status is OrderStatus.CREATED and assignment.planned_pickup_at <= tick:
                    seq_counter += 1
                    batch.append(
                        (
                            seq_counter,
                            EventEnvelope(
                                event_id=uuid4(),
                                event_type=EventType.ORDER_ACCEPTED,
                                aggregate_type=AggregateType.ORDER,
                                aggregate_id=order.id,
                                occurred_at=tick,
                                received_at=tick,
                                idempotency_key=f"bench:accept:{variant}:{order.id}",
                                actor=ActorRef(type=ActorType.WORKER, id="benchmark"),
                                payload=OrderAcceptedPayload(
                                    order_id=order.id,
                                    store_id=day_input.store.id,
                                    accepted_at=tick,
                                ).model_dump(mode="json"),
                            ),
                        )
                    )
                    seq_counter += 1
                    batch.append(
                        (
                            seq_counter,
                            EventEnvelope(
                                event_id=uuid4(),
                                event_type=EventType.ORDER_PICKED_UP,
                                aggregate_type=AggregateType.ORDER,
                                aggregate_id=order.id,
                                occurred_at=tick,
                                received_at=tick,
                                idempotency_key=f"bench:pickup:{variant}:{order.id}",
                                actor=ActorRef(type=ActorType.WORKER, id="benchmark"),
                                payload=OrderPickedUpPayload(
                                    order_id=order.id,
                                    rider_id=assignment.rider_id,
                                    plan_id=state.current_plan.id,
                                    picked_up_at=tick,
                                ).model_dump(mode="json"),
                            ),
                        )
                    )
                if (
                    order.status
                    in {OrderStatus.CREATED, OrderStatus.ACCEPTED, OrderStatus.PICKED_UP}
                    and assignment.planned_delivery_at <= tick
                ):
                    seq_counter += 1
                    batch.append(
                        (
                            seq_counter,
                            EventEnvelope(
                                event_id=uuid4(),
                                event_type=EventType.ORDER_DELIVERED,
                                aggregate_type=AggregateType.ORDER,
                                aggregate_id=order.id,
                                occurred_at=tick,
                                received_at=tick,
                                idempotency_key=f"bench:deliver:{variant}:{order.id}",
                                actor=ActorRef(type=ActorType.WORKER, id="benchmark"),
                                payload=OrderDeliveredPayload(
                                    order_id=order.id,
                                    rider_id=assignment.rider_id,
                                    plan_id=state.current_plan.id,
                                    delivered_at=tick,
                                ).model_dump(mode="json"),
                            ),
                        )
                    )

        if not batch:
            tick += step
            continue

        result = run_rolling_horizon_cycle(
            state,
            decision_time=tick,
            events=batch,
            travel_time_provider=travel_time_provider,
            config=rolling_cfg,
            primary_solver=primary_solver,
            heuristic_solver=heuristic_solver,
        )
        state = result.state
        if result.published_plan is not None:
            cycles_run += 1
            solve_times_ms.append(float(result.published_plan.solver_time_ms))
            if result.published_plan.objective is not None:
                total_travel_s += result.published_plan.objective.travel_time_s
            for assignment in result.published_plan.assignments:
                final_assignments[assignment.order_id] = assignment

        tick += step

    all_orders = {o.id: o for o in state.orders}
    total_orders = len(all_orders)
    assigned_orders = len(final_assignments)
    unassigned_orders = max(0, total_orders - assigned_orders)

    lateness_values: list[float] = []
    late_count = 0
    for order_id, assignment in final_assignments.items():
        order = all_orders.get(order_id)
        if order is None:
            continue
        late_s = max(0.0, (assignment.planned_delivery_at - order.promised_by).total_seconds())
        lateness_values.append(late_s)
        if late_s > 0.0:
            late_count += 1

    late_order_rate = (late_count / total_orders) if total_orders > 0 else 0.0
    avg_lateness_s = (sum(lateness_values) / len(lateness_values)) if lateness_values else 0.0
    p95_lateness_s = _percentile(lateness_values, 95.0)

    total_distance_m = total_travel_s * config.assumed_speed_mps
    distance_per_order_m = (total_distance_m / assigned_orders) if assigned_orders > 0 else 0.0

    total_shift_s = sum(
        max(0.0, (rider.shift_end - rider.shift_start).total_seconds())
        for rider in day_input.riders
    )
    rider_utilization = min(1.0, total_travel_s / total_shift_s) if total_shift_s > 0.0 else 0.0
    orders_per_rider_hour = (
        (assigned_orders / (total_shift_s / 3600.0)) if total_shift_s > 0.0 else 0.0
    )
    mean_solve_time_ms = (sum(solve_times_ms) / len(solve_times_ms)) if solve_times_ms else 0.0
    p95_solve_time_ms = _percentile(solve_times_ms, 95.0)

    return DayVariantMetrics(
        day_id=day_input.day_id,
        seed=day_input.seed,
        variant=variant,
        total_orders=total_orders,
        assigned_orders=assigned_orders,
        unassigned_orders=unassigned_orders,
        late_order_rate=late_order_rate,
        avg_lateness_s=avg_lateness_s,
        p95_lateness_s=p95_lateness_s,
        distance_per_order_m=distance_per_order_m,
        rider_utilization=rider_utilization,
        orders_per_rider_hour=orders_per_rider_hour,
        mean_solve_time_ms=mean_solve_time_ms,
        p95_solve_time_ms=p95_solve_time_ms,
        cycles_run=cycles_run,
    )


def run_paired_benchmark(
    days: Sequence[BenchmarkDayInput],
    *,
    travel_time_provider: TravelTimeProvider,
    config: BenchmarkConfig | None = None,
    metadata: Mapping[str, Any] | None = None,
) -> PairedBenchmarkReport:
    """Replay identical days across all 3 variants and compute paired statistical comparisons."""
    if not days:
        raise DomainValidationError("days cannot be empty")
    resolved_config = config if config is not None else BenchmarkConfig()
    resolved_meta = dict(metadata) if metadata is not None else {}

    by_variant: dict[str, list[DayVariantMetrics]] = {v: [] for v in BENCHMARK_VARIANTS}
    all_results: list[DayVariantMetrics] = []
    for day_input in days:
        for variant in BENCHMARK_VARIANTS:
            metrics = replay_day_for_variant(
                day_input,
                variant=variant,
                travel_time_provider=travel_time_provider,
                config=resolved_config,
            )
            by_variant[variant].append(metrics)
            all_results.append(metrics)

    def _compare_against(baseline_variant: str) -> tuple[PairedMetricComparison, ...]:
        comparisons: list[PairedMetricComparison] = []
        base_rows = by_variant[baseline_variant]
        cand_rows = by_variant[VARIANT_ORTOOLS]
        for idx, (metric_name, lower_is_better) in enumerate(_METRIC_SPECS):
            comparisons.append(
                compare_paired_metrics(
                    [float(getattr(r, metric_name)) for r in base_rows],
                    [float(getattr(r, metric_name)) for r in cand_rows],
                    metric_name=metric_name,
                    lower_is_better=lower_is_better,
                    bootstrap_resamples=resolved_config.bootstrap_resamples,
                    confidence=resolved_config.confidence_level,
                    alpha=resolved_config.alpha,
                    seed=resolved_config.bootstrap_seed + idx,
                )
            )
        return tuple(comparisons)

    vs_greedy = _compare_against(VARIANT_GREEDY)
    vs_fixed = _compare_against(VARIANT_FIXED_ZONE)

    hash_payload = {
        "comparisons_vs_fixed_zone": [c.to_dict() for c in vs_fixed],
        "comparisons_vs_greedy": [c.to_dict() for c in vs_greedy],
        "config": resolved_config.to_dict(),
        "day_results": [r.to_dict() for r in all_results],
        "metadata": resolved_meta,
    }
    encoded = json.dumps(hash_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    report_hash = hashlib.sha256(encoded).hexdigest()

    return PairedBenchmarkReport(
        config=resolved_config,
        metadata=resolved_meta,
        day_results=tuple(all_results),
        comparisons_vs_greedy=vs_greedy,
        comparisons_vs_fixed_zone=vs_fixed,
        report_hash=report_hash,
    )


def render_markdown_report(report: PairedBenchmarkReport) -> str:
    """Render an honest, reproducible Markdown benchmark report from ``report``."""
    lines: list[str] = [
        "# DispatchIQ Paired Optimization Benchmark Report (O05)",
        "",
        "> **Synthetic-Data Disclosure:** All results below come from deterministic synthetic "
        "simulator replays and are NOT evidence of real-world operational performance.",
        "",
        "## Methodology & Configuration",
        f"- **Report SHA-256:** `{report.report_hash}`",
        f"- **Replan interval:** {report.config.replan_interval_minutes} min",
        f"- **Solver time limit:** {report.config.solver_time_limit_ms} ms",
        f"- **Bootstrap resamples:** {report.config.bootstrap_resamples} "
        f"(CI={report.config.confidence_level:.0%}, alpha={report.config.alpha})",
        "- **Verdict rule:** `improved` / `regressed` requires `Wilcoxon p < alpha` AND the "
        "paired bootstrap CI excluding `0`; otherwise reported honestly as `inconclusive`.",
        "",
    ]

    for title, rows in (
        ("OR-Tools Rolling vs. Nearest-Available-Rider (Greedy)", report.comparisons_vs_greedy),
        ("OR-Tools Rolling vs. Fixed-Zone FCFS", report.comparisons_vs_fixed_zone),
    ):
        lines.append(f"## {title}")
        lines.append("")
        lines.append(
            "| Metric | Baseline Mean | OR-Tools Mean | Mean Diff | 95% Bootstrap CI | "
            "Wilcoxon p | Verdict |"
        )
        lines.append("|---|---:|---:|---:|---:|---:|---|")
        for c in rows:
            lines.append(
                f"| `{c.metric_name}` | {c.baseline_mean:.4f} | {c.candidate_mean:.4f} | "
                f"{c.mean_diff:+.4f} | [{c.ci_lower:+.4f}, {c.ci_upper:+.4f}] | "
                f"{c.wilcoxon_p_value:.4f} | **{c.outcome}** |"
            )
        lines.append("")

    lines.append("## Per-Day Replay Results")
    lines.append("")
    lines.append(
        "| Day | Seed | Variant | Orders | Assigned | Late Rate | Avg Late (s) | "
        "P95 Late (s) | Dist/Order (m) | Util | Orders/Rider-Hr | Mean Solve (ms) |"
    )
    lines.append("|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
    for r in report.day_results:
        lines.append(
            f"| {r.day_id} | {r.seed} | `{r.variant}` | {r.total_orders} | {r.assigned_orders} | "
            f"{r.late_order_rate:.4f} | {r.avg_lateness_s:.1f} | {r.p95_lateness_s:.1f} | "
            f"{r.distance_per_order_m:.1f} | {r.rider_utilization:.4f} | "
            f"{r.orders_per_rider_hour:.2f} | {r.mean_solve_time_ms:.1f} |"
        )
    lines.append("")
    return "\n".join(lines)


__all__ = [
    "BENCHMARK_VARIANTS",
    "BenchmarkConfig",
    "BenchmarkDayInput",
    "DayVariantMetrics",
    "PairedBenchmarkReport",
    "PairedMetricComparison",
    "VARIANT_FIXED_ZONE",
    "VARIANT_GREEDY",
    "VARIANT_ORTOOLS",
    "bootstrap_paired_ci",
    "compare_paired_metrics",
    "render_markdown_report",
    "replay_day_for_variant",
    "run_paired_benchmark",
    "wilcoxon_signed_rank",
]
