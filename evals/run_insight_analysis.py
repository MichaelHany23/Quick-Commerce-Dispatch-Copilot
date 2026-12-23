"""Deterministic M06 insight analysis and limitations report generator.

Runs a fast, deterministic synthetic-data analysis over the configured simulator,
replays dispatch variants for batching/utilization/sensitivity comparisons, fits
late-risk and demand forecast attribution models with LightGBM ``pred_contrib``
SHAP-style attributions, and renders ``docs/insight-report.md`` directly from
the generated ``insight_summary.json`` payload.

All measurements are synthetic simulator evidence, not real-world operational
or causal findings.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid5
from zoneinfo import ZoneInfo

import numpy as np
from dispatchiq_core.events import (
    AggregateType,
    EventEnvelope,
    EventType,
    OrderAcceptedPayload,
    OrderDeliveredPayload,
    OrderPickedUpPayload,
)
from dispatchiq_core.geo import H3_RESOLUTION, point_to_h3
from dispatchiq_core.models import (
    ActorRef,
    ActorType,
    Assignment,
    DispatchPlan,
    DispatchProblem,
    Order,
    OrderStatus,
    RiderStatus,
    Store,
)
from dispatchiq_core.ports import TravelTimeProvider
from dispatchiq_core.time import to_cairo_display
from dispatchiq_forecasting.dataset import DatasetRow
from dispatchiq_forecasting.features import (
    BUCKET_DELTA,
    BUCKET_MINUTES,
    CalendarWeatherContext,
    ZoneBucketObservation,
    aggregate_order_events_to_buckets,
    align_bucket_start_utc,
    build_feature_row,
)
from dispatchiq_forecasting.lgbm import (
    FEATURE_NAMES,
    LightGBMConfig,
    LightGBMDemandForecaster,
)
from dispatchiq_forecasting.travel_time_risk import (
    DECISION_FEATURE_NAMES,
    DecisionTimeLegFeatures,
    LateRiskModel,
    TravelTimeSample,
    encode_decision_time_features,
)
from dispatchiq_optimizer.baseline import nearest_available_rider
from dispatchiq_optimizer.benchmark import (
    VARIANT_GREEDY,
    VARIANT_ORTOOLS,
    BenchmarkConfig,
    BenchmarkDayInput,
    DayVariantMetrics,
)
from dispatchiq_optimizer.contracts import OrToolsSolverOptions
from dispatchiq_optimizer.fallback import FallbackLadderConfig, FallbackMode, SolverCallable
from dispatchiq_optimizer.ortools_solver import solve_vrptw
from dispatchiq_optimizer.rolling_horizon import (
    RollingHorizonConfig,
    RollingHorizonState,
    run_rolling_horizon_cycle,
)
from dispatchiq_simulator.config import SimulatorConfig, load_config
from dispatchiq_simulator.generate import GeneratedScenario, generate_scenario
from dispatchiq_worker.travel_time import InMemoryTravelTimeProvider

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_START_DAY = date(2026, 12, 1)
DEFAULT_OUTPUT_DIR = Path("evals/reports/insight")
DEFAULT_REPORT_PATH = REPO_ROOT / "docs" / "insight-report.md"
DEFAULT_DAYS = 5
DEFAULT_SEEDS = "1,2,3"
DEFAULT_SCALE = "small"
DEMAND_MULTIPLIERS: tuple[float, ...] = (0.8, 1.0, 1.2)
HIGH_WEATHER_FACTOR = 1.5
ANALYSIS_SOLVER_TIME_LIMIT_MS = 3000
ANALYSIS_ORTOOLS_FIRST_SOLUTION = "PATH_CHEAPEST_ARC"
ANALYSIS_ORTOOLS_LOCAL_SEARCH = "GREEDY_DESCENT"
ANALYSIS_REPLAN_INTERVAL_MINUTES = 15
ASSUMED_SPEED_MPS = 10
DEMAND_HORIZON_MINUTES = 60
LATE_MODEL_SEED = 42
DEMAND_MODEL_SEED = 42
DEFICIT_RATIO_THRESHOLD = 1.25
INSUFFICIENT_SAMPLES_MESSAGE = (
    "Synthetic fixture has too few distinct timestamps for a chronological three-way split"
)
EVENT_NAMESPACE = UUID("00000000-0000-0000-0000-000000000000")
REPRODUCTION_SCRIPT = "evals/run_insight_analysis.py"


class InsightAnalysisError(RuntimeError):
    """Raised when insight analysis inputs or model artifacts are invalid."""


def parse_seeds(raw: str) -> tuple[int, ...]:
    """Parse a comma-separated seed list, rejecting empty, negative, or duplicate seeds."""
    parts = [item.strip() for item in raw.split(",") if item.strip()]
    if not parts:
        raise ValueError("--seeds must contain at least one integer seed")
    try:
        seeds = tuple(int(part) for part in parts)
    except ValueError as exc:
        raise ValueError("--seeds must contain comma-separated integers") from exc
    if any(seed < 0 for seed in seeds):
        raise ValueError("All seeds must be non-negative integers")
    if len(set(seeds)) != len(seeds):
        raise ValueError("--seeds cannot contain duplicate seeds")
    return seeds


def _percentile(values: Sequence[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    rank = (pct / 100.0) * (len(ordered) - 1)
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return float(ordered[low])
    weight = rank - low
    return float(ordered[low] * (1.0 - weight) + ordered[high] * weight)


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _round_float(value: float, digits: int = 6) -> float:
    return round(float(value), digits)


def _cairo_dt(ts: datetime) -> datetime:
    return to_cairo_display(ts)


def _is_friday_cairo(ts: datetime) -> bool:
    return _cairo_dt(ts).weekday() == 4


def _ceil_bucket_utc(ts: datetime) -> datetime:
    aligned = align_bucket_start_utc(ts)
    if aligned == ts.astimezone(UTC):
        return aligned
    return aligned + BUCKET_DELTA


def _config_with_demand_multiplier(config: SimulatorConfig, multiplier: float) -> SimulatorConfig:
    scaled_orders = max(1, int(round(config.demand.orders_per_day * multiplier)))
    updated_demand = config.demand.model_copy(update={"orders_per_day": scaled_orders})
    return config.model_copy(update={"demand": updated_demand})


def _resolve_git_commit() -> str:
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=REPO_ROOT,
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    commit = completed.stdout.strip()
    return commit or "unknown"


def _canonical_json(payload: Mapping[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _analysis_hash(payload: Mapping[str, Any]) -> str:
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def _store_day_input(
    scenario: GeneratedScenario,
    store: Store,
) -> BenchmarkDayInput:
    riders = tuple(rider for rider in scenario.riders if rider.store_id == store.id)
    order_ids = {order.id for order in scenario.orders if order.store_id == store.id}
    events = tuple(event for event in scenario.events if event.aggregate_id in order_ids)
    return BenchmarkDayInput(
        day_id=scenario.day.isoformat(),
        seed=scenario.seed,
        store=store,
        riders=riders,
        events=events,
    )


@dataclass(frozen=True)
class ReplayOrderObservation:
    order_id: UUID
    rider_id: UUID
    lateness_s: float
    was_late: bool
    rider_active_orders: int
    planned_travel_s: int


@dataclass(frozen=True)
class AnalysisReplay:
    metrics: DayVariantMetrics
    orders: tuple[ReplayOrderObservation, ...]
    active_routes: int
    multi_order_routes: int
    max_orders_per_route: int


@dataclass(frozen=True)
class VariantRunSummary:
    day: date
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
    active_routes: int
    multi_order_routes: int
    max_orders_per_route: int
    orders_per_route: float
    multi_order_route_share: float


@dataclass(frozen=True)
class OrderRecord:
    order_id: UUID
    day: date
    seed: int
    store_id: UUID
    store_name: str
    created_at: datetime
    cairo_hour: int
    cairo_weekday: int
    is_friday: bool
    origin_zone_id: str
    zone_id: str
    weight_g: int
    ready_at: datetime
    promised_by: datetime
    base_travel_time_s: int
    estimated_travel_time_s: int
    planned_travel_s: int
    lateness_s: float | None
    was_late: bool
    unassigned: bool
    rider_active_orders: int | None


_ANALYSIS_ORTOOLS_OPTIONS = OrToolsSolverOptions(
    first_solution_strategy=ANALYSIS_ORTOOLS_FIRST_SOLUTION,
    local_search_metaheuristic=ANALYSIS_ORTOOLS_LOCAL_SEARCH,
)


def _solve_ortools_deterministic(problem: DispatchProblem) -> DispatchPlan:
    """Solve with fixed OR-Tools options that converge before the time limit.

    The optimizer's default ``GUIDED_LOCAL_SEARCH`` consumes its full wall-clock
    time limit, which made time-limited incumbents vary between identical M06 runs.
    ``GREEDY_DESCENT`` terminates at a deterministic local optimum under the fixed
    seed and comfortably precedes the configured 3000 ms limit on this fixture.
    """
    return solve_vrptw(problem, options=_ANALYSIS_ORTOOLS_OPTIONS)


def _solver_config_for_variant(
    variant: str,
) -> tuple[FallbackLadderConfig, SolverCallable | None, SolverCallable | None]:
    if variant == VARIANT_GREEDY:
        return (
            FallbackLadderConfig(mode=FallbackMode.GREEDY_ONLY),
            None,
            nearest_available_rider,
        )
    if variant == VARIANT_ORTOOLS:
        return (
            FallbackLadderConfig(mode=FallbackMode.ORTOOLS_WITH_FALLBACK),
            _solve_ortools_deterministic,
            nearest_available_rider,
        )
    raise InsightAnalysisError(f"Unsupported analysis variant: {variant!r}")


def _replay_day_analysis(
    day_input: BenchmarkDayInput,
    *,
    variant: str,
    travel_time_provider: TravelTimeProvider,
    config: BenchmarkConfig,
) -> AnalysisReplay:
    """Replay one store-day like O05 and retain order/batching details for M06."""
    fallback_cfg, primary_solver, heuristic_solver = _solver_config_for_variant(variant)
    rolling_cfg = RollingHorizonConfig(
        stability_penalty=config.stability_penalty,
        min_improvement_threshold=config.min_improvement_threshold,
        solver_time_limit_ms=config.solver_time_limit_ms,
        fallback_config=fallback_cfg,
    )
    store_events = sorted(
        (event for event in day_input.events if event.event_type is EventType.ORDER_CREATED),
        key=lambda event: (event.occurred_at, str(event.event_id)),
    )
    if not store_events:
        empty = DayVariantMetrics(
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
        return AnalysisReplay(
            metrics=empty,
            orders=(),
            active_routes=0,
            multi_order_routes=0,
            max_orders_per_route=0,
        )

    step = timedelta(minutes=config.replan_interval_minutes)
    first_ts = store_events[0].occurred_at
    last_ts = store_events[-1].occurred_at + step
    state = RollingHorizonState(store=day_input.store, riders=day_input.riders, orders=())
    event_idx = 0
    seq_counter = 0
    solve_times_ms: list[float] = []
    final_assignments: dict[UUID, Assignment] = {}
    seen_assigned_order_ids: set[UUID] = set()
    order_active_batch_load: dict[UUID, int] = {}
    route_sizes: list[int] = []
    total_travel_s = 0
    cycles_run = 0
    tick = first_ts + step
    while tick <= last_ts:
        batch: list[tuple[int, EventEnvelope]] = []
        while event_idx < len(store_events) and store_events[event_idx].occurred_at <= tick:
            seq_counter += 1
            batch.append((seq_counter, store_events[event_idx]))
            event_idx += 1

        if state.current_plan is not None:
            orders_by_id = {order.id: order for order in state.orders}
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
                                event_id=uuid5(
                                    EVENT_NAMESPACE,
                                    f"insight:{variant}:{day_input.day_id}:{order.id}:"
                                    f"{tick.isoformat()}:accept",
                                ),
                                event_type=EventType.ORDER_ACCEPTED,
                                aggregate_type=AggregateType.ORDER,
                                aggregate_id=order.id,
                                occurred_at=tick,
                                received_at=tick,
                                idempotency_key=f"insight:accept:{variant}:{order.id}",
                                actor=ActorRef(type=ActorType.WORKER, id="insight-analysis"),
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
                                event_id=uuid5(
                                    EVENT_NAMESPACE,
                                    f"insight:{variant}:{day_input.day_id}:{order.id}:"
                                    f"{tick.isoformat()}:pickup",
                                ),
                                event_type=EventType.ORDER_PICKED_UP,
                                aggregate_type=AggregateType.ORDER,
                                aggregate_id=order.id,
                                occurred_at=tick,
                                received_at=tick,
                                idempotency_key=f"insight:pickup:{variant}:{order.id}",
                                actor=ActorRef(type=ActorType.WORKER, id="insight-analysis"),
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
                                event_id=uuid5(
                                    EVENT_NAMESPACE,
                                    f"insight:{variant}:{day_input.day_id}:{order.id}:"
                                    f"{tick.isoformat()}:deliver",
                                ),
                                event_type=EventType.ORDER_DELIVERED,
                                aggregate_type=AggregateType.ORDER,
                                aggregate_id=order.id,
                                occurred_at=tick,
                                received_at=tick,
                                idempotency_key=f"insight:deliver:{variant}:{order.id}",
                                actor=ActorRef(type=ActorType.WORKER, id="insight-analysis"),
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
            newly_assigned_by_rider: dict[UUID, list[UUID]] = {}
            for assignment in result.published_plan.assignments:
                final_assignments[assignment.order_id] = assignment
                if assignment.order_id not in seen_assigned_order_ids:
                    seen_assigned_order_ids.add(assignment.order_id)
                    newly_assigned_by_rider.setdefault(assignment.rider_id, []).append(
                        assignment.order_id
                    )
            for order_ids in newly_assigned_by_rider.values():
                route_sizes.append(len(order_ids))
                several_active = max(0, len(order_ids) - 1)
                for order_id in order_ids:
                    order_active_batch_load[order_id] = several_active
        tick += step

    all_orders = {order.id: order for order in state.orders}
    total_orders = len(all_orders)
    assigned_orders = len(final_assignments)
    unassigned_orders = max(0, total_orders - assigned_orders)
    active_routes = len(route_sizes)
    multi_order_routes = sum(1 for size in route_sizes if size > 1)
    max_orders_per_route = max(route_sizes) if route_sizes else 0

    lateness_values: list[float] = []
    late_count = 0
    order_observations: list[ReplayOrderObservation] = []
    for order_id, assignment in final_assignments.items():
        order = all_orders.get(order_id)
        if order is None:
            continue
        late_s = max(0.0, (assignment.planned_delivery_at - order.promised_by).total_seconds())
        lateness_values.append(late_s)
        was_late = late_s > 0.0
        if was_late:
            late_count += 1
        planned_travel_s = max(
            0,
            int((assignment.planned_delivery_at - assignment.planned_pickup_at).total_seconds()),
        )
        order_observations.append(
            ReplayOrderObservation(
                order_id=order_id,
                rider_id=assignment.rider_id,
                lateness_s=late_s,
                was_late=was_late,
                rider_active_orders=order_active_batch_load.get(order_id, 0),
                planned_travel_s=planned_travel_s,
            )
        )
    order_observations.sort(key=lambda item: str(item.order_id))

    late_order_rate = (late_count / total_orders) if total_orders > 0 else 0.0
    avg_lateness_s = _mean(lateness_values)
    p95_lateness_s = _percentile(lateness_values, 95.0)
    total_distance_m = total_travel_s * config.assumed_speed_mps
    distance_per_order_m = (total_distance_m / assigned_orders) if assigned_orders > 0 else 0.0
    total_shift_s = sum(
        max(0.0, (rider.shift_end - rider.shift_start).total_seconds())
        for rider in day_input.riders
    )
    rider_utilization = min(1.0, total_travel_s / total_shift_s) if total_shift_s > 0.0 else 0.0
    orders_per_rider_hour = (
        assigned_orders / (total_shift_s / 3600.0) if total_shift_s > 0.0 else 0.0
    )
    mean_solve_time_ms = _mean(solve_times_ms)
    p95_solve_time_ms = _percentile(solve_times_ms, 95.0)
    metrics = DayVariantMetrics(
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
    return AnalysisReplay(
        metrics=metrics,
        orders=tuple(order_observations),
        active_routes=active_routes,
        multi_order_routes=multi_order_routes,
        max_orders_per_route=max_orders_per_route,
    )


def _variant_run_from_replay(
    day: date,
    seed: int,
    variant: str,
    replay: AnalysisReplay,
) -> VariantRunSummary:
    m = replay.metrics
    orders_per_route = m.assigned_orders / replay.active_routes if replay.active_routes else 0.0
    multi_order_route_share = (
        replay.multi_order_routes / replay.active_routes if replay.active_routes else 0.0
    )
    return VariantRunSummary(
        day=day,
        seed=seed,
        variant=variant,
        total_orders=m.total_orders,
        assigned_orders=m.assigned_orders,
        unassigned_orders=m.unassigned_orders,
        late_order_rate=m.late_order_rate,
        avg_lateness_s=m.avg_lateness_s,
        p95_lateness_s=m.p95_lateness_s,
        distance_per_order_m=m.distance_per_order_m,
        rider_utilization=m.rider_utilization,
        orders_per_rider_hour=m.orders_per_rider_hour,
        mean_solve_time_ms=m.mean_solve_time_ms,
        p95_solve_time_ms=m.p95_solve_time_ms,
        cycles_run=m.cycles_run,
        active_routes=replay.active_routes,
        multi_order_routes=replay.multi_order_routes,
        max_orders_per_route=replay.max_orders_per_route,
        orders_per_route=orders_per_route,
        multi_order_route_share=multi_order_route_share,
    )


_METRIC_FIELDS: tuple[str, ...] = (
    "late_order_rate",
    "avg_lateness_s",
    "p95_lateness_s",
    "unassigned_orders",
    "rider_utilization",
    "orders_per_rider_hour",
    "orders_per_route",
    "multi_order_route_share",
    "max_orders_per_route",
    "distance_per_order_m",
    "cycles_run",
)


def _metric_summary_by_seed(
    runs: Sequence[VariantRunSummary],
    metric_name: str,
) -> dict[str, Any]:
    values = [float(getattr(run, metric_name)) for run in runs]
    seeds = sorted({run.seed for run in runs})
    by_seed: list[dict[str, Any]] = []
    seed_means: list[float] = []
    for seed in seeds:
        seed_values = [float(getattr(run, metric_name)) for run in runs if run.seed == seed]
        seed_mean = _mean(seed_values)
        seed_means.append(seed_mean)
        by_seed.append(
            {
                "seed": seed,
                "value": _round_float(seed_mean),
                "sample_size_runs": len(seed_values),
            }
        )
    minimum = min(seed_means) if seed_means else 0.0
    maximum = max(seed_means) if seed_means else 0.0
    return {
        "mean": _round_float(_mean(values)),
        "min": _round_float(minimum),
        "max": _round_float(maximum),
        "range": _round_float(maximum - minimum),
        "by_seed": by_seed,
    }


def _summarize_variant_runs(
    runs: Sequence[VariantRunSummary],
    *,
    metric_names: Sequence[str] = _METRIC_FIELDS,
) -> dict[str, Any]:
    total_orders = sum(run.total_orders for run in runs)
    assigned_orders = sum(run.assigned_orders for run in runs)
    unassigned_orders = sum(run.unassigned_orders for run in runs)
    active_routes = sum(run.active_routes for run in runs)
    multi_order_routes = sum(run.multi_order_routes for run in runs)
    metrics: dict[str, Any] = {name: _metric_summary_by_seed(runs, name) for name in metric_names}
    if "orders_per_route" in metrics:
        metrics["orders_per_route"]["aggregate_ratio"] = _round_float(
            assigned_orders / active_routes if active_routes else 0.0
        )
    if "multi_order_route_share" in metrics:
        metrics["multi_order_route_share"]["aggregate_ratio"] = _round_float(
            multi_order_routes / active_routes if active_routes else 0.0
        )
    return {
        "sample_size_runs": len(runs),
        "seed_count": len({run.seed for run in runs}),
        "total_orders": total_orders,
        "assigned_orders": assigned_orders,
        "unassigned_orders_total": unassigned_orders,
        "active_routes_total": active_routes,
        "multi_order_routes_total": multi_order_routes,
        "max_orders_per_route": max((run.max_orders_per_route for run in runs), default=0),
        "metrics": metrics,
    }


def _generate_base_scenarios(
    config: SimulatorConfig,
    *,
    days: int,
    seeds: Sequence[int],
    scale: str,
    start_day: date,
) -> list[tuple[date, int, GeneratedScenario]]:
    scenarios: list[tuple[date, int, GeneratedScenario]] = []
    for day_offset in range(days):
        sim_day = start_day + timedelta(days=day_offset)
        for seed in seeds:
            scenario = generate_scenario(config, sim_day, seed=seed, scale=scale)
            scenarios.append((sim_day, seed, scenario))
    return scenarios


def _base_travel_time_s(config: SimulatorConfig, order: Order) -> int:
    local_hour = _cairo_dt(order.created_at).hour
    congestion = config.travel_time.congestion_by_hour[local_hour]
    return max(1, int(round(config.travel_time.base_travel_time_s * congestion)))


def _collect_order_records(
    scenarios: Sequence[tuple[date, int, GeneratedScenario]],
    *,
    config: SimulatorConfig,
    travel_provider: TravelTimeProvider,
    bench_config: BenchmarkConfig,
) -> tuple[list[OrderRecord], list[VariantRunSummary], list[VariantRunSummary]]:
    records: list[OrderRecord] = []
    primary_greedy_runs: list[VariantRunSummary] = []
    primary_ortools_runs: list[VariantRunSummary] = []
    for day, seed, scenario in scenarios:
        schedule_by_order = {
            item.order_id: item.estimated_travel_time_s for item in scenario.schedule_inputs
        }
        stores_by_id = {store.id: store for store in scenario.stores}
        primary_store = scenario.stores[0]
        for store_index, store in enumerate(scenario.stores):
            day_input = _store_day_input(scenario, store)
            replay = _replay_day_analysis(
                day_input,
                variant=VARIANT_GREEDY,
                travel_time_provider=travel_provider,
                config=bench_config,
            )
            if store_index == 0:
                primary_greedy_runs.append(
                    _variant_run_from_replay(day, seed, VARIANT_GREEDY, replay)
                )
            details_by_order = {item.order_id: item for item in replay.orders}
            for order in scenario.orders:
                if order.store_id != store.id:
                    continue
                local_created = _cairo_dt(order.created_at)
                detail = details_by_order.get(order.id)
                records.append(
                    OrderRecord(
                        order_id=order.id,
                        day=day,
                        seed=seed,
                        store_id=store.id,
                        store_name=stores_by_id[store.id].name,
                        created_at=order.created_at,
                        cairo_hour=local_created.hour,
                        cairo_weekday=local_created.weekday(),
                        is_friday=local_created.weekday() == 4,
                        origin_zone_id=point_to_h3(
                            latitude=store.location.latitude,
                            longitude=store.location.longitude,
                            resolution=H3_RESOLUTION,
                        ),
                        zone_id=point_to_h3(
                            latitude=order.customer_location.latitude,
                            longitude=order.customer_location.longitude,
                            resolution=H3_RESOLUTION,
                        ),
                        weight_g=order.weight_g,
                        ready_at=order.ready_at,
                        promised_by=order.promised_by,
                        base_travel_time_s=_base_travel_time_s(config, order),
                        estimated_travel_time_s=schedule_by_order[order.id],
                        planned_travel_s=(detail.planned_travel_s if detail is not None else 0),
                        lateness_s=detail.lateness_s if detail is not None else None,
                        was_late=detail.was_late if detail is not None else False,
                        unassigned=detail is None,
                        rider_active_orders=(
                            detail.rider_active_orders if detail is not None else None
                        ),
                    )
                )
        primary_input = _store_day_input(scenario, primary_store)
        ortools_replay = _replay_day_analysis(
            primary_input,
            variant=VARIANT_ORTOOLS,
            travel_time_provider=travel_provider,
            config=bench_config,
        )
        primary_ortools_runs.append(
            _variant_run_from_replay(day, seed, VARIANT_ORTOOLS, ortools_replay)
        )
    records.sort(key=lambda item: (item.day, item.seed, item.store_name, str(item.order_id)))
    return records, primary_greedy_runs, primary_ortools_runs


def _split_rows_chronologically(
    rows: Sequence[Any],
    *,
    timestamp_getter: Any,
    description: str,
) -> tuple[list[Any], list[Any], list[Any]]:
    if not rows:
        raise InsightAnalysisError(f"{description}: no samples available")
    ordered = sorted(rows, key=timestamp_getter)
    unique_times: list[Any] = []
    for row in ordered:
        ts = timestamp_getter(row)
        if not unique_times or unique_times[-1] != ts:
            unique_times.append(ts)
    if len(unique_times) < 3:
        raise InsightAnalysisError(f"{description}: {INSUFFICIENT_SAMPLES_MESSAGE}")
    n_unique = len(unique_times)
    first_cut = max(1, min(n_unique - 2, int(round(n_unique * 0.6))))
    second_cut = max(first_cut + 1, min(n_unique - 1, int(round(n_unique * 0.8))))
    train_times = set(unique_times[:first_cut])
    cal_times = set(unique_times[first_cut:second_cut])
    test_times = set(unique_times[second_cut:])
    train = [row for row in ordered if timestamp_getter(row) in train_times]
    cal = [row for row in ordered if timestamp_getter(row) in cal_times]
    test = [row for row in ordered if timestamp_getter(row) in test_times]
    if not train or not cal or not test:
        raise InsightAnalysisError(f"{description}: chronological split produced empty partition")
    return train, cal, test


def _pearson(x: Sequence[float], y: Sequence[float]) -> float:
    pairs = [
        (float(a), float(b))
        for a, b in zip(x, y, strict=True)
        if math.isfinite(float(a)) and math.isfinite(float(b))
    ]
    if len(pairs) < 2:
        return 0.0
    n = len(pairs)
    mean_x = sum(a for a, _ in pairs) / n
    mean_y = sum(b for _, b in pairs) / n
    var_x = sum((a - mean_x) ** 2 for a, _ in pairs)
    var_y = sum((b - mean_y) ** 2 for _, b in pairs)
    if var_x <= 0.0 or var_y <= 0.0:
        return 0.0
    cov = sum((a - mean_x) * (b - mean_y) for a, b in pairs)
    return max(-1.0, min(1.0, cov / math.sqrt(var_x * var_y)))


def _finite_count(values: Sequence[float]) -> int:
    return sum(1 for value in values if math.isfinite(float(value)))


def _get_booster(model: object, attribute: str) -> Any:
    booster = getattr(model, attribute, None)
    if booster is None:
        raise InsightAnalysisError(f"Fitted model has no booster attribute {attribute!r}")
    return booster


def _attribution_feature_table(
    *,
    feature_names: Sequence[str],
    matrix: np.ndarray[Any, np.dtype[np.float64]],
    labels: Sequence[float],
    booster: Any,
) -> list[dict[str, Any]]:
    raw_contrib: Any = booster.predict(matrix, pred_contrib=True)
    contributions = np.asarray(raw_contrib, dtype=np.float64)
    expected_shape = (matrix.shape[0], len(feature_names) + 1)
    if contributions.shape != expected_shape:
        raise InsightAnalysisError(
            f"pred_contrib returned shape {contributions.shape}, expected {expected_shape}"
        )
    if not np.all(np.isfinite(contributions)):
        raise InsightAnalysisError("pred_contrib returned non-finite attribution values")
    raw_gain: Any = booster.feature_importance(importance_type="gain")
    gains = np.asarray(raw_gain, dtype=np.float64)
    if gains.shape != (len(feature_names),):
        raise InsightAnalysisError(
            f"feature_importance returned shape {gains.shape}, expected ({len(feature_names)},)"
        )
    total_gain = float(np.sum(gains))
    feature_rows: list[dict[str, Any]] = []
    for index, name in enumerate(feature_names):
        column = matrix[:, index]
        feature_values = [float(value) for value in column]
        gain = float(gains[index])
        feature_rows.append(
            {
                "feature": name,
                "gain": _round_float(gain),
                "gain_share": _round_float(gain / total_gain if total_gain > 0.0 else 0.0),
                "mean_abs_shap": _round_float(float(np.mean(np.abs(contributions[:, index])))),
                "mean_signed_shap": _round_float(float(np.mean(contributions[:, index]))),
                "correlation_with_label": _round_float(_pearson(feature_values, labels)),
                "finite_sample_size": _finite_count(feature_values),
            }
        )
    feature_rows.sort(key=lambda item: (-float(item["gain"]), str(item["feature"])))
    return feature_rows


def _build_late_risk_attribution(
    records: Sequence[OrderRecord],
    *,
    config: SimulatorConfig,
) -> dict[str, Any]:
    samples: list[TravelTimeSample] = []
    weather_factor = config.travel_time.weather_factor if config.weather_holiday.enabled else None
    for record in records:
        if record.unassigned or record.lateness_s is None:
            continue
        decision_time = record.created_at.astimezone(UTC)
        local_decision = _cairo_dt(decision_time)
        promised_slack_s = int((record.promised_by - record.ready_at).total_seconds()) - int(
            record.estimated_travel_time_s
        )
        features = DecisionTimeLegFeatures(
            decision_time=decision_time,
            origin_zone_id=record.origin_zone_id,
            dest_zone_id=record.zone_id,
            base_travel_time_s=record.estimated_travel_time_s,
            promised_slack_s=promised_slack_s,
            order_weight_g=record.weight_g,
            rider_active_orders=record.rider_active_orders or 0,
            cairo_hour=local_decision.hour,
            cairo_day_of_week=local_decision.weekday(),
            is_friday=local_decision.weekday() == 4,
            weather_factor=weather_factor,
        )
        actual_travel_s = record.planned_travel_s
        if actual_travel_s <= 0:
            actual_travel_s = max(1, int(record.estimated_travel_time_s))
        samples.append(
            TravelTimeSample(
                features=features,
                actual_travel_time_s=actual_travel_s,
                was_late=record.was_late,
            )
        )
    if not samples:
        raise InsightAnalysisError(
            "No assigned greedy-replay samples available for late-risk model"
        )
    train, cal, test = _split_rows_chronologically(
        samples,
        timestamp_getter=lambda row: row.features.decision_time,
        description="late-risk attribution",
    )
    train_samples = tuple(train)
    cal_samples = tuple(cal)
    test_samples = tuple(test)
    model = LateRiskModel(
        random_seed=LATE_MODEL_SEED,
        n_estimators=40,
        learning_rate=0.1,
        num_leaves=15,
        min_child_samples=5,
        n_jobs=1,
        calibration_bins=10,
    ).fit(train_samples, cal_samples)
    calibration = model.evaluate(test_samples)
    zone_ids = sorted(
        {
            zone_id
            for row in (*train_samples, *cal_samples)
            for zone_id in (row.features.origin_zone_id, row.features.dest_zone_id)
        }
    )
    zone_codes = {zone_id: index for index, zone_id in enumerate(zone_ids)}
    test_features = tuple(row.features for row in test_samples)
    test_matrix = encode_decision_time_features(test_features, zone_codes=zone_codes)
    test_labels = [1.0 if row.was_late else 0.0 for row in test_samples]
    booster = _get_booster(model, "_model")
    feature_rows = _attribution_feature_table(
        feature_names=DECISION_FEATURE_NAMES,
        matrix=test_matrix,
        labels=test_labels,
        booster=booster,
    )
    top_feature = feature_rows[0] if feature_rows else None
    top_summary = (
        f"Highest gain feature: `{top_feature['feature']}` "
        f"(gain share {float(top_feature['gain_share']):.3f}, mean |SHAP| "
        f"{float(top_feature['mean_abs_shap']):.4f}, Pearson r "
        f"{float(top_feature['correlation_with_label']):+.3f})."
        if top_feature is not None
        else "No feature importance rows were produced."
    )
    return {
        "model": "LateRiskModel",
        "attribution_method": "LightGBM pred_contrib=True (SHAP-style additive log-odds)",
        "feature_names": list(DECISION_FEATURE_NAMES),
        "sample_sizes": {
            "total_assigned_samples": len(samples),
            "train": len(train_samples),
            "calibration": len(cal_samples),
            "test": len(test_samples),
            "test_late_orders": int(sum(test_labels)),
            "test_late_rate": _round_float(_mean(test_labels)),
        },
        "calibration_metrics": {
            "brier_score": _round_float(calibration.brier_score),
            "ece": _round_float(calibration.ece),
            "chosen_threshold": _round_float(calibration.chosen_threshold),
            "expected_cost_at_threshold": _round_float(calibration.expected_cost_at_threshold),
            "false_negative_cost": calibration.false_negative_cost,
            "false_positive_cost": calibration.false_positive_cost,
        },
        "top_feature_summary": top_summary,
        "features": feature_rows,
    }


def _build_demand_rows(
    scenarios: Sequence[tuple[date, int, GeneratedScenario]],
    *,
    config: SimulatorConfig,
) -> tuple[list[DatasetRow], list[str]]:
    timezone = ZoneInfo(config.geography.timezone)
    rows: list[DatasetRow] = []
    source_run_ids: list[str] = []
    horizon = DEMAND_HORIZON_MINUTES
    offset = timedelta(minutes=horizon - BUCKET_MINUTES)
    weather_factor = config.travel_time.weather_factor if config.weather_holiday.enabled else None
    for day, _seed, scenario in scenarios:
        source_run_ids.append(str(scenario.run_id))
        open_local = datetime.combine(day, config.stores.opens_at, tzinfo=timezone)
        close_local = datetime.combine(day, config.stores.closes_at, tzinfo=timezone)
        start_utc = align_bucket_start_utc(open_local.astimezone(UTC))
        end_utc = _ceil_bucket_utc(close_local.astimezone(UTC))
        observations = aggregate_order_events_to_buckets(
            scenario.events,
            start_utc=start_utc,
            end_utc=end_utc,
        )
        by_zone: dict[str, list[ZoneBucketObservation]] = {}
        for observation in observations:
            by_zone.setdefault(observation.zone_id, []).append(observation)
        for zone_id in sorted(by_zone):
            zone_obs = sorted(by_zone[zone_id], key=lambda item: item.bucket_start)
            for target in zone_obs:
                as_of = target.bucket_start - offset
                history = tuple(item for item in zone_obs if item.bucket_start < as_of)
                context = CalendarWeatherContext(
                    bucket_start=as_of,
                    is_friday_cairo=_is_friday_cairo(as_of),
                    is_ramadan=None,
                    weather_factor=weather_factor,
                )
                features = build_feature_row(
                    history,
                    zone_id=zone_id,
                    as_of=as_of,
                    horizon_minutes=horizon,
                    h3_resolution=H3_RESOLUTION,
                    context=context,
                )
                rows.append(
                    DatasetRow(
                        features=features,
                        label_bucket_start=target.bucket_start,
                        label_order_count=target.order_count,
                    )
                )
    return rows, source_run_ids


def _build_demand_attribution(
    scenarios: Sequence[tuple[date, int, GeneratedScenario]],
    *,
    config: SimulatorConfig,
) -> dict[str, Any]:
    rows, source_run_ids = _build_demand_rows(scenarios, config=config)
    train, cal, test = _split_rows_chronologically(
        rows,
        timestamp_getter=lambda row: row.features.as_of,
        description="demand-forecaster attribution",
    )
    train_rows = tuple(train)
    cal_rows = tuple(cal)
    test_rows = tuple(test)
    model = LightGBMDemandForecaster(
        LightGBMConfig(
            random_seed=DEMAND_MODEL_SEED,
            n_estimators=40,
            learning_rate=0.1,
            num_leaves=15,
            min_child_samples=5,
            n_jobs=1,
        )
    ).fit(train_rows)
    test_matrix = model.encode_features(test_rows)
    test_labels = [float(row.label_order_count) for row in test_rows]
    predictions = model.predict_rows(test_rows)
    mae = _mean(
        [
            abs(forecast.yhat - float(row.label_order_count))
            for row, forecast in zip(test_rows, predictions, strict=True)
        ]
    )
    booster = _get_booster(model, "_point_model")
    feature_rows = _attribution_feature_table(
        feature_names=FEATURE_NAMES,
        matrix=test_matrix,
        labels=test_labels,
        booster=booster,
    )
    top_feature = feature_rows[0] if feature_rows else None
    top_summary = (
        f"Highest gain feature: `{top_feature['feature']}` "
        f"(gain share {float(top_feature['gain_share']):.3f}, mean |SHAP| "
        f"{float(top_feature['mean_abs_shap']):.4f}, Pearson r "
        f"{float(top_feature['correlation_with_label']):+.3f})."
        if top_feature is not None
        else "No feature importance rows were produced."
    )
    return {
        "model": "LightGBMDemandForecaster (point head)",
        "attribution_method": "LightGBM pred_contrib=True (SHAP-style additive score)",
        "feature_names": list(FEATURE_NAMES),
        "sample_sizes": {
            "total_rows": len(rows),
            "train": len(train_rows),
            "calibration_holdout": len(cal_rows),
            "test": len(test_rows),
            "source_scenarios": len(source_run_ids),
            "horizon_minutes": DEMAND_HORIZON_MINUTES,
        },
        "test_mae_orders": _round_float(mae),
        "top_feature_summary": top_summary,
        "features": feature_rows,
    }


def _summarize_day_type_group(records: Sequence[OrderRecord]) -> dict[str, Any]:
    assigned = [
        record for record in records if not record.unassigned and record.lateness_s is not None
    ]
    late = [record for record in assigned if record.was_late]
    lateness_values = [
        float(record.lateness_s) for record in assigned if record.lateness_s is not None
    ]
    runs = {(record.day, record.seed) for record in records}
    return {
        "sample_size_runs": len(runs),
        "orders": len(records),
        "orders_per_run": _round_float(len(records) / len(runs) if runs else 0.0),
        "assigned_sample_size": len(assigned),
        "late_orders": len(late),
        "late_order_rate": _round_float(len(late) / len(assigned) if assigned else 0.0),
        "avg_lateness_s": _round_float(_mean(lateness_values)),
        "p95_lateness_s": _round_float(_percentile(lateness_values, 95.0)),
        "unassigned_orders": len(records) - len(assigned),
        "unassigned_order_rate": _round_float(
            (len(records) - len(assigned)) / len(records) if records else 0.0
        ),
    }


def _summarize_friday(records: Sequence[OrderRecord]) -> dict[str, Any]:
    friday = [record for record in records if record.is_friday]
    non_friday = [record for record in records if not record.is_friday]
    return {
        "definition": "Cairo local weekday == Friday (weekday 4) from order.created_at",
        "friday": _summarize_day_type_group(friday),
        "non_friday": _summarize_day_type_group(non_friday),
    }


def _weather_group_stats(
    records: Sequence[OrderRecord],
    *,
    travel_multiplier: float,
) -> dict[str, Any]:
    travel_values: list[float] = []
    proxy_late_flags: list[float] = []
    proxy_lateness_values: list[float] = []
    for record in records:
        estimated = max(
            1,
            int(round(record.estimated_travel_time_s * travel_multiplier)),
        )
        travel_values.append(float(estimated))
        late_s = max(
            0.0,
            (record.ready_at + timedelta(seconds=estimated) - record.promised_by).total_seconds(),
        )
        proxy_lateness_values.append(late_s)
        proxy_late_flags.append(1.0 if late_s > 0.0 else 0.0)
    return {
        "sample_size_orders": len(records),
        "mean_estimated_travel_time_s": _round_float(_mean(travel_values)),
        "p95_estimated_travel_time_s": _round_float(_percentile(travel_values, 95.0)),
        "schedule_proxy_late_orders": int(sum(proxy_late_flags)),
        "schedule_proxy_late_rate": _round_float(_mean(proxy_late_flags)),
        "avg_proxy_lateness_s": _round_float(_mean(proxy_lateness_values)),
        "p95_proxy_lateness_s": _round_float(_percentile(proxy_lateness_values, 95.0)),
    }


def _summarize_weather(
    records: Sequence[OrderRecord],
    *,
    config: SimulatorConfig,
) -> dict[str, Any]:
    normal_factor = config.travel_time.weather_factor
    high_factor = HIGH_WEATHER_FACTOR
    ratio = high_factor / normal_factor
    return {
        "normal_weather_factor": normal_factor,
        "high_weather_factor": high_factor,
        "method": (
            "Paired schedule-input sensitivity: identical simulated orders are re-evaluated "
            "by scaling simulator estimated travel time by high_weather_factor / "
            "normal_weather_factor; schedule proxy lateness is max(0, ready_at + "
            "estimated_travel_time_s - promised_by). Dispatch replay uses the deterministic "
            "in-memory travel provider and does not consume this weather factor."
        ),
        "normal": _weather_group_stats(records, travel_multiplier=1.0),
        "high": _weather_group_stats(records, travel_multiplier=ratio),
    }


def _summarize_hourly(
    records: Sequence[OrderRecord],
    scenarios: Sequence[tuple[date, int, GeneratedScenario]],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    total_store_runs = sum(len(scenario.stores) for _, _, scenario in scenarios)
    rider_slots = [0] * 24
    available_slots = [0] * 24
    for _day, _seed, scenario in scenarios:
        for rider in scenario.riders:
            local_start = _cairo_dt(rider.shift_start)
            local_end = _cairo_dt(rider.shift_end)
            for hour in range(24):
                if local_start.hour <= hour < local_end.hour:
                    rider_slots[hour] += 1
                    if rider.status is RiderStatus.AVAILABLE:
                        available_slots[hour] += 1
    total_slots = sum(rider_slots)
    total_available = sum(available_slots)
    total_orders = len(records)
    assigned_all = [
        record for record in records if not record.unassigned and record.lateness_s is not None
    ]
    total_late = sum(1 for record in assigned_all if record.was_late)
    overall_late_rate = total_late / len(assigned_all) if assigned_all else 0.0
    overall_orders_per_available = total_orders / total_available if total_available > 0 else None
    hourly_rows: list[dict[str, Any]] = []
    for hour in range(24):
        hour_records = [record for record in records if record.cairo_hour == hour]
        assigned = [
            record
            for record in hour_records
            if not record.unassigned and record.lateness_s is not None
        ]
        late_count = sum(1 for record in assigned if record.was_late)
        lateness_values = [
            float(record.lateness_s) for record in assigned if record.lateness_s is not None
        ]
        orders = len(hour_records)
        available = available_slots[hour]
        scheduled = rider_slots[hour]
        late_rate = (late_count / len(assigned)) if assigned else None
        orders_per_available = orders / available if available > 0 else None
        demand_share = (orders / total_orders) if total_orders > 0 else 0.0
        supply_share = (available / total_available) if total_available > 0 else 0.0
        hourly_rows.append(
            {
                "cairo_hour": hour,
                "cairo_hour_label": f"{hour:02d}:00-{hour + 1:02d}:00",
                "order_count": orders,
                "scenario_run_sample_size": len(
                    {(record.day, record.seed) for record in hour_records}
                ),
                "store_run_sample_size": len(
                    {(record.day, record.seed, record.store_id) for record in hour_records}
                ),
                "all_store_run_sample_size": total_store_runs,
                "assigned_sample_size": len(assigned),
                "late_orders": late_count,
                "late_order_rate": (_round_float(late_rate) if late_rate is not None else None),
                "avg_lateness_s": (
                    _round_float(_mean(lateness_values)) if lateness_values else None
                ),
                "p95_lateness_s": (
                    _round_float(_percentile(lateness_values, 95.0)) if lateness_values else None
                ),
                "unassigned_orders": orders - len(assigned),
                "scheduled_rider_slots": scheduled,
                "available_rider_slots": available,
                "avg_scheduled_riders_per_store_hour": _round_float(
                    scheduled / total_store_runs if total_store_runs else 0.0
                ),
                "avg_available_riders_per_store_hour": _round_float(
                    available / total_store_runs if total_store_runs else 0.0
                ),
                "orders_per_available_rider": (
                    _round_float(orders_per_available) if orders_per_available is not None else None
                ),
                "demand_share": _round_float(demand_share),
                "supply_share": _round_float(supply_share),
                "is_peak_deficit": False,
            }
        )
    for row in hourly_rows:
        orders = int(row["order_count"])
        available = int(row["available_rider_slots"])
        late_rate_raw = row["late_order_rate"]
        late_rate = float(late_rate_raw) if late_rate_raw is not None else 0.0
        demand_share = float(row["demand_share"])
        supply_share = float(row["supply_share"])
        orders_per_available_raw = row["orders_per_available_rider"]
        orders_per_available = (
            float(orders_per_available_raw) if orders_per_available_raw is not None else None
        )
        demand_pressure = demand_share > supply_share and late_rate > overall_late_rate
        overloaded = (
            orders_per_available is not None
            and overall_orders_per_available is not None
            and orders_per_available > overall_orders_per_available * DEFICIT_RATIO_THRESHOLD
        )
        row["is_peak_deficit"] = orders > 0 and (available == 0 or demand_pressure or overloaded)
    overall_context = {
        "total_store_run_sample_size": total_store_runs,
        "total_orders": total_orders,
        "total_assigned_sample_size": len(assigned_all),
        "overall_late_order_rate": _round_float(overall_late_rate),
        "total_scheduled_rider_slots": total_slots,
        "total_available_rider_slots": total_available,
        "overall_orders_per_available_slot": (
            _round_float(overall_orders_per_available)
            if overall_orders_per_available is not None
            else None
        ),
        "deficit_rule": (
            "Deficit if orders > 0 and (available coverage is zero, or late rate exceeds the "
            "overall assigned-order late rate with demand share above available supply share, "
            "or orders per available rider-hour exceeds overall orders per available rider-hour "
            f"by >= {DEFICIT_RATIO_THRESHOLD:.2f}x)."
        ),
    }
    return hourly_rows, overall_context


def _summarize_stores(records: Sequence[OrderRecord]) -> list[dict[str, Any]]:
    stores: dict[tuple[str, str], list[OrderRecord]] = {}
    for record in records:
        stores.setdefault((str(record.store_id), record.store_name), []).append(record)
    rows: list[dict[str, Any]] = []
    for (store_id, store_name), store_records in sorted(
        stores.items(), key=lambda item: item[0][1]
    ):
        assigned = [
            record
            for record in store_records
            if not record.unassigned and record.lateness_s is not None
        ]
        late = [record for record in assigned if record.was_late]
        lateness_values = [
            float(record.lateness_s) for record in assigned if record.lateness_s is not None
        ]
        rows.append(
            {
                "store_id": store_id,
                "store_name": store_name,
                "sample_size_scenario_runs": len(
                    {(record.day, record.seed) for record in store_records}
                ),
                "orders": len(store_records),
                "assigned_sample_size": len(assigned),
                "late_orders": len(late),
                "late_order_rate": _round_float(len(late) / len(assigned) if assigned else 0.0),
                "avg_lateness_s": _round_float(_mean(lateness_values)),
                "p95_lateness_s": _round_float(_percentile(lateness_values, 95.0)),
                "unassigned_orders": len(store_records) - len(assigned),
            }
        )
    return rows


def _build_placement_and_shifts(
    records: Sequence[OrderRecord],
    hourly_rows: Sequence[dict[str, Any]],
    hourly_context: Mapping[str, Any],
    *,
    scenarios: Sequence[tuple[date, int, GeneratedScenario]],
) -> dict[str, Any]:
    stores = _summarize_stores(records)
    zone_counts: dict[str, int] = {}
    for record in records:
        zone_counts[record.zone_id] = zone_counts.get(record.zone_id, 0) + 1
    total_orders = len(records)
    store_zones = {
        point_to_h3(
            latitude=store.location.latitude,
            longitude=store.location.longitude,
            resolution=H3_RESOLUTION,
        )
        for _, _, scenario in scenarios
        for store in scenario.stores
    }
    top_zones: list[dict[str, Any]] = [
        {
            "zone_id": zone_id,
            "order_count": count,
            "order_share": _round_float(count / total_orders if total_orders else 0.0),
            "has_current_synthetic_store_zone": zone_id in store_zones,
        }
        for zone_id, count in sorted(zone_counts.items(), key=lambda item: (-item[1], item[0]))[:5]
    ]
    deficits = [row for row in hourly_rows if bool(row["is_peak_deficit"])]
    deficits.sort(
        key=lambda row: (
            -float(row["order_count"]),
            -float(row["late_order_rate"] or 0.0),
            int(row["cairo_hour"]),
        )
    )
    surplus_candidates = [
        row
        for row in hourly_rows
        if not bool(row["is_peak_deficit"])
        and int(row["available_rider_slots"]) > 0
        and int(row["order_count"]) > 0
        and float(row["supply_share"]) > float(row["demand_share"])
    ]
    surplus_candidates.sort(
        key=lambda row: (
            -(float(row["supply_share"]) - float(row["demand_share"])),
            int(row["cairo_hour"]),
        )
    )
    total_scheduled = int(hourly_context["total_scheduled_rider_slots"])
    total_store_runs = int(hourly_context["total_store_run_sample_size"])
    scheduled_per_store = total_scheduled / total_store_runs if total_store_runs else 0.0
    recommendations: list[str] = []
    for row in deficits[:4]:
        late_rate = row["late_order_rate"]
        late_text = f"{100.0 * float(late_rate):.1f}%" if late_rate is not None else "n/a"
        orders_per_rider = row["orders_per_available_rider"]
        ratio_text = (
            f"{float(orders_per_rider):.2f} orders/available rider-hour"
            if orders_per_rider is not None
            else "no available rider coverage"
        )
        recommendations.append(
            f"Cairo {row['cairo_hour_label']}: {row['order_count']} orders observed "
            f"across {row['scenario_run_sample_size']} scenario runs "
            f"({row['assigned_sample_size']} assigned sample); late rate {late_text}, "
            f"avg available riders/store-hour "
            f"{float(row['avg_available_riders_per_store_hour']):.2f}, {ratio_text}. "
            "Evaluate adding/extending rider coverage in this deficit window."
        )
    if deficits and surplus_candidates:
        deficit = deficits[0]
        surplus = surplus_candidates[0]
        target_rider_hours = scheduled_per_store * float(deficit["demand_share"])
        current_rider_hours = float(deficit["avg_scheduled_riders_per_store_hour"])
        shortfall = max(0.0, target_rider_hours - current_rider_hours)
        recommendations.append(
            f"Shift reallocation candidate: move rider-hours from surplus Cairo "
            f"{surplus['cairo_hour_label']} (supply share "
            f"{100.0 * float(surplus['supply_share']):.1f}% vs demand share "
            f"{100.0 * float(surplus['demand_share']):.1f}%, n="
            f"{surplus['order_count']} orders) toward deficit Cairo "
            f"{deficit['cairo_hour_label']} (demand share "
            f"{100.0 * float(deficit['demand_share']):.1f}% vs supply share "
            f"{100.0 * float(deficit['supply_share']):.1f}%, n="
            f"{deficit['order_count']} orders); demand-proportional target is "
            f"{target_rider_hours:.1f} scheduled riders/store-hour vs "
            f"{current_rider_hours:.1f} observed, a {shortfall:.1f} rider-hour "
            "structural shortfall per store-hour. Validate with fixture replay before use."
        )
    if top_zones:
        top = top_zones[0]
        presence = (
            "a current synthetic store already falls in this zone"
            if bool(top["has_current_synthetic_store_zone"])
            else "no current synthetic store falls in this zone"
        )
        recommendations.append(
            f"Store placement candidate: H3 zone `{top['zone_id']}` has the largest sampled "
            f"demand ({top['order_count']} orders, "
            f"{100.0 * float(top['order_share']):.1f}% of {total_orders} sampled orders) "
            f"and {presence}. Treat as a scenario-replay hypothesis, not a causal saving."
        )
    return {
        "definition": (
            "Hourly deficit flags use greedy all-store order lateness joined to rider shift "
            "coverage from the synthetic scenarios; recommendations are data-backed candidates "
            "to validate by scenario replay and are not causal estimates."
        ),
        "hourly_sample_context": dict(hourly_context),
        "hourly": list(hourly_rows),
        "stores": stores,
        "top_demand_zones": top_zones,
        "deficit_windows": [
            {
                "cairo_hour": row["cairo_hour"],
                "cairo_hour_label": row["cairo_hour_label"],
                "order_count": row["order_count"],
                "assigned_sample_size": row["assigned_sample_size"],
                "late_order_rate": row["late_order_rate"],
                "p95_lateness_s": row["p95_lateness_s"],
                "avg_available_riders_per_store_hour": row["avg_available_riders_per_store_hour"],
                "orders_per_available_rider": row["orders_per_available_rider"],
                "scenario_run_sample_size": row["scenario_run_sample_size"],
            }
            for row in deficits
        ],
        "recommendations": recommendations,
    }


def _run_sensitivity(
    *,
    base_config: SimulatorConfig,
    base_scenarios: Sequence[tuple[date, int, GeneratedScenario]],
    base_greedy_runs: Sequence[VariantRunSummary],
    base_ortools_runs: Sequence[VariantRunSummary],
    days: int,
    seeds: Sequence[int],
    scale: str,
    start_day: date,
    travel_provider: TravelTimeProvider,
    bench_config: BenchmarkConfig,
) -> dict[str, Any]:
    sensitivity_metric_names: tuple[str, ...] = (
        "late_order_rate",
        "avg_lateness_s",
        "p95_lateness_s",
        "unassigned_orders",
        "rider_utilization",
        "orders_per_rider_hour",
    )
    levels: list[dict[str, Any]] = []
    for multiplier in DEMAND_MULTIPLIERS:
        if math.isclose(multiplier, 1.0, rel_tol=0.0, abs_tol=1e-12):
            level_config = base_config
            level_scenarios = list(base_scenarios)
            greedy_runs = list(base_greedy_runs)
            ortools_runs = list(base_ortools_runs)
        else:
            level_config = _config_with_demand_multiplier(base_config, multiplier)
            level_scenarios = _generate_base_scenarios(
                level_config,
                days=days,
                seeds=seeds,
                scale=scale,
                start_day=start_day,
            )
            greedy_runs = []
            ortools_runs = []
            for day, seed, scenario in level_scenarios:
                primary_store = scenario.stores[0]
                day_input = _store_day_input(scenario, primary_store)
                greedy_replay = _replay_day_analysis(
                    day_input,
                    variant=VARIANT_GREEDY,
                    travel_time_provider=travel_provider,
                    config=bench_config,
                )
                ortools_replay = _replay_day_analysis(
                    day_input,
                    variant=VARIANT_ORTOOLS,
                    travel_time_provider=travel_provider,
                    config=bench_config,
                )
                greedy_runs.append(
                    _variant_run_from_replay(day, seed, VARIANT_GREEDY, greedy_replay)
                )
                ortools_runs.append(
                    _variant_run_from_replay(day, seed, VARIANT_ORTOOLS, ortools_replay)
                )
        first_scenario = level_scenarios[0][2]
        levels.append(
            {
                "multiplier": multiplier,
                "config_hash": level_config.config_hash,
                "orders_per_day_config": level_config.demand.orders_per_day,
                "scenario_orders_per_run": len(first_scenario.orders),
                "scenario_runs": len(level_scenarios),
                "variants": {
                    VARIANT_GREEDY: _summarize_variant_runs(
                        greedy_runs, metric_names=sensitivity_metric_names
                    ),
                    VARIANT_ORTOOLS: _summarize_variant_runs(
                        ortools_runs, metric_names=sensitivity_metric_names
                    ),
                },
            }
        )
    return {
        "scope": (
            "Primary store per scenario (identical O05-style replay scope) at 0.8x, 1.0x, "
            "and 1.2x configured demand orders/day using identical simulator seeds; 1.0x reuses "
            "the base sensitivity runs."
        ),
        "demand_multipliers": list(DEMAND_MULTIPLIERS),
        "metric_uncertainty_definition": (
            "mean is over per-run values; min/max/range are across per-seed means; by_seed "
            "lists each seed mean and its run sample size."
        ),
        "levels": levels,
    }


def _summarize_order_records(records: Sequence[OrderRecord]) -> dict[str, Any]:
    assigned = [
        record for record in records if not record.unassigned and record.lateness_s is not None
    ]
    late = [record for record in assigned if record.was_late]
    lateness_values = [
        float(record.lateness_s) for record in assigned if record.lateness_s is not None
    ]
    return {
        "order_records": len(records),
        "assigned_sample_size": len(assigned),
        "late_orders": len(late),
        "late_order_rate": _round_float(len(late) / len(assigned) if assigned else 0.0),
        "avg_lateness_s": _round_float(_mean(lateness_values)),
        "p95_lateness_s": _round_float(_percentile(lateness_values, 95.0)),
        "unassigned_orders": len(records) - len(assigned),
        "unassigned_order_rate": _round_float(
            (len(records) - len(assigned)) / len(records) if records else 0.0
        ),
    }


def _build_batching_summary(
    greedy_runs: Sequence[VariantRunSummary],
    ortools_runs: Sequence[VariantRunSummary],
) -> dict[str, Any]:
    return {
        "scope": (
            "Primary synthetic store per scenario replayed on identical event logs and seeds "
            "for nearest_available_rider and ortools_rolling."
        ),
        "definitions": {
            "orders_per_route": (
                "Newly assigned orders divided by active rider-route buckets, where a bucket is "
                "one rider receiving at least one newly assigned order in a published plan cycle."
            ),
            "multi_order_route_share": (
                "Share of active rider-route buckets containing two or more newly assigned orders "
                "in the same published plan cycle."
            ),
            "max_orders_per_route": (
                "Largest number of newly assigned orders to one rider within one published plan "
                "cycle in a store-day replay."
            ),
            "rider_utilization": (
                "Sum of published-plan objective travel_time_s divided by configured rider shift "
                "seconds, capped at 1.0 (O05 metric)."
            ),
            "orders_per_rider_hour": (
                "Assigned orders divided by configured rider shift hours (O05 metric)."
            ),
        },
        "variants": {
            VARIANT_GREEDY: _summarize_variant_runs(greedy_runs),
            VARIANT_ORTOOLS: _summarize_variant_runs(ortools_runs),
        },
    }


def _build_reproduction_command(
    *,
    days: int,
    seeds: Sequence[int],
    scale: str,
    start_day: date,
) -> str:
    command = (
        f"uv run python {REPRODUCTION_SCRIPT} --days {days} "
        f"--seeds {','.join(str(seed) for seed in seeds)} --scale {scale}"
    )
    if start_day != DEFAULT_START_DAY:
        command += f" --start-day {start_day.isoformat()}"
    return command + " --write-doc"


def _build_limitations(
    *,
    scenarios: Sequence[tuple[date, int, GeneratedScenario]],
    records: Sequence[OrderRecord],
    days: int,
    seeds: Sequence[int],
    friday_runs: int,
    non_friday_runs: int,
) -> list[str]:
    return [
        (
            "All results are synthetic simulator evidence generated inside explicit "
            "Cairo-like fixture bounds; no real orders, riders, stores, weather, or customer "
            "data are represented, and results are not evidence of real operational performance."
        ),
        (
            "All correlations, feature attributions, Friday/weather comparisons, placement "
            "candidates, and shift recommendations are observational associations on synthetic "
            "replays. LightGBM gain and pred_contrib=True (SHAP-style) values explain model "
            "behavior on this fixture and do not establish causal effects or real-world savings."
        ),
        (
            f"Fixture size is small: {len(scenarios)} scenario runs across {days} day(s) and "
            f"{len(seeds)} seed(s), with {len(records)} total order records, {friday_runs} "
            f"Friday run(s), and {non_friday_runs} non-Friday run(s). Reported min/max/range "
            "values are spreads across seed means, not confidence intervals or hypothesis "
            "tests, and the limited number of simulated Friday dates constrains Friday "
            "inference."
        ),
        (
            "Weather sensitivity is a paired deterministic schedule-input sensitivity scaling "
            "simulator estimated travel time by high_weather_factor / normal_weather_factor "
            "(schedule proxy lateness = max(0, ready_at + estimated_travel_time_s - promised_by)). "
            "The deterministic in-memory travel provider used by dispatch replay does not consume "
            "weather_factor, so weather findings are not re-solved dispatch lateness outcomes."
        ),
        (
            "Demand forecast attribution fits LightGBMDemandForecaster on synthetic scenario "
            f"histories with a {DEMAND_HORIZON_MINUTES}-minute horizon; long lags such as "
            "96 and 672 buckets may be missing and are preserved as NaN, and per-zone bucket "
            "sample sizes are small."
        ),
        (
            "Batching, rider utilization, and +/-20% demand sensitivity compare the primary "
            "synthetic store per scenario (nearest_available_rider vs ortools_rolling). Order "
            "records used for Friday effects and placement/shift windows come from greedy "
            "nearest_available_rider replays across all synthetic stores."
        ),
        (
            "Placement and shift recommendations are data-backed hypotheses derived from sampled "
            "synthetic demand shares, order lateness, and configured shift coverage; they must be "
            "validated with controlled scenario replay and are not causal estimates or real "
            "staffing advice."
        ),
        (
            f"The ortools_rolling variant is run with fixed OR-Tools options "
            f"(first_solution_strategy={ANALYSIS_ORTOOLS_FIRST_SOLUTION}, "
            f"local_search_metaheuristic={ANALYSIS_ORTOOLS_LOCAL_SEARCH}, "
            f"time_limit_ms={ANALYSIS_SOLVER_TIME_LIMIT_MS}) so solver runs converge to a "
            "deterministic local optimum instead of varying with wall-clock cutoffs. This "
            "differs from the O05 default GUIDED_LOCAL_SEARCH setting; wall-clock timing "
            "metrics are excluded from the reproducible summary and analysis hash, and no "
            "solve-latency or production-performance claim is made."
        ),
    ]


def run_analysis(
    *,
    days: int = DEFAULT_DAYS,
    seeds: Sequence[int] = (1, 2, 3),
    scale: str = DEFAULT_SCALE,
    start_day: date = DEFAULT_START_DAY,
    config: SimulatorConfig | None = None,
    git_commit: str | None = None,
) -> dict[str, Any]:
    """Run the deterministic synthetic insight analysis and return its summary payload."""
    if isinstance(days, bool) or not isinstance(days, int) or days <= 0:
        raise ValueError("days must be a positive integer")
    seed_tuple = tuple(seeds)
    if not seed_tuple:
        raise ValueError("seeds must contain at least one integer")
    for seed in seed_tuple:
        if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
            raise ValueError("All seeds must be non-negative integers")
    if len(set(seed_tuple)) != len(seed_tuple):
        raise ValueError("seeds cannot contain duplicates")
    resolved_config = config if config is not None else load_config()
    if scale not in resolved_config.scales:
        raise ValueError(
            f"unknown scale {scale!r}; configured scales: "
            f"{', '.join(sorted(resolved_config.scales))}"
        )

    bench_config = BenchmarkConfig(
        replan_interval_minutes=ANALYSIS_REPLAN_INTERVAL_MINUTES,
        solver_time_limit_ms=ANALYSIS_SOLVER_TIME_LIMIT_MS,
        assumed_speed_mps=ASSUMED_SPEED_MPS,
    )
    bounds = resolved_config.geography.bounds.to_core_bounds()
    travel_provider = InMemoryTravelTimeProvider(
        bounds=bounds,
        speed_mps=ASSUMED_SPEED_MPS,
    )
    scenarios = _generate_base_scenarios(
        resolved_config,
        days=days,
        seeds=seed_tuple,
        scale=scale,
        start_day=start_day,
    )
    records, greedy_runs, ortools_runs = _collect_order_records(
        scenarios,
        config=resolved_config,
        travel_provider=travel_provider,
        bench_config=bench_config,
    )
    late_risk = _build_late_risk_attribution(records, config=resolved_config)
    demand_attribution = _build_demand_attribution(scenarios, config=resolved_config)
    friday = _summarize_friday(records)
    weather = _summarize_weather(records, config=resolved_config)
    hourly_rows, hourly_context = _summarize_hourly(records, scenarios)
    placement = _build_placement_and_shifts(
        records,
        hourly_rows,
        hourly_context,
        scenarios=scenarios,
    )
    batching = _build_batching_summary(greedy_runs, ortools_runs)
    sensitivity = _run_sensitivity(
        base_config=resolved_config,
        base_scenarios=scenarios,
        base_greedy_runs=greedy_runs,
        base_ortools_runs=ortools_runs,
        days=days,
        seeds=seed_tuple,
        scale=scale,
        start_day=start_day,
        travel_provider=travel_provider,
        bench_config=bench_config,
    )

    total_store_runs = sum(len(scenario.stores) for _, _, scenario in scenarios)
    friday_runs = sum(1 for day, _seed, _scenario in scenarios if day.weekday() == 4)
    non_friday_runs = len(scenarios) - friday_runs
    order_record_summary = _summarize_order_records(records)
    friday_days = sorted(
        {day.isoformat() for day, _seed, _scenario in scenarios if day.weekday() == 4}
    )
    sample_sizes = {
        "scenario_runs": len(scenarios),
        "days": days,
        "seeds": len(seed_tuple),
        "stores_per_scenario": len(scenarios[0][2].stores),
        "store_day_replays_greedy": total_store_runs,
        "friday_scenario_runs": friday_runs,
        "non_friday_scenario_runs": non_friday_runs,
        "friday_days": friday_days,
        **order_record_summary,
    }
    analysis_config = {
        "benchmark_config": bench_config.to_dict(),
        "demand_multipliers": list(DEMAND_MULTIPLIERS),
        "high_weather_factor": HIGH_WEATHER_FACTOR,
        "demand_horizon_minutes": DEMAND_HORIZON_MINUTES,
        "deficit_ratio_threshold": DEFICIT_RATIO_THRESHOLD,
        "late_model": {
            "random_seed": LATE_MODEL_SEED,
            "n_estimators": 40,
            "learning_rate": 0.1,
            "num_leaves": 15,
            "min_child_samples": 5,
            "n_jobs": 1,
            "calibration_bins": 10,
            "false_negative_cost": 5.0,
            "false_positive_cost": 1.0,
        },
        "demand_model": {
            "random_seed": DEMAND_MODEL_SEED,
            "n_estimators": 40,
            "learning_rate": 0.1,
            "num_leaves": 15,
            "min_child_samples": 5,
            "n_jobs": 1,
            "point_objective": "regression_l2",
        },
        "ortools_analysis_options": {
            "first_solution_strategy": ANALYSIS_ORTOOLS_FIRST_SOLUTION,
            "local_search_metaheuristic": ANALYSIS_ORTOOLS_LOCAL_SEARCH,
            "time_limit_ms": ANALYSIS_SOLVER_TIME_LIMIT_MS,
            "reason": (
                "Converges before the time limit with a fixed seed for deterministic M06 "
                "replay; differs from the O05 default GUIDED_LOCAL_SEARCH setting."
            ),
        },
        "attribution_method": (
            "LightGBM pred_contrib=True (SHAP-style additive feature contributions) and "
            "LightGBM gain feature_importance plus Pearson correlation with test labels"
        ),
        "chronological_split": (
            "Unique timestamps sorted ascending; first 60% train, next 20% calibration/holdout, "
            "last 20% test; no timestamp crosses a split boundary."
        ),
        "order_record_scope": (
            "All synthetic stores per scenario replayed with nearest_available_rider greedy "
            "for lateness, Friday, hourly, placement, and shift analysis."
        ),
        "variant_scope": (
            "Primary synthetic store per scenario for nearest_available_rider vs "
            "ortools_rolling batching/utilization and +/-20% demand sensitivity."
        ),
    }
    limitations = _build_limitations(
        scenarios=scenarios,
        records=records,
        days=days,
        seeds=seed_tuple,
        friday_runs=friday_runs,
        non_friday_runs=non_friday_runs,
    )
    core_summary: dict[str, Any] = {
        "schema_version": 1,
        "task_id": "M06",
        "title": "DispatchIQ Insight Analysis and Limitations Report",
        "git_commit": git_commit if git_commit is not None else _resolve_git_commit(),
        "simulator_config_hash": resolved_config.config_hash,
        "simulator_config_version": resolved_config.config_version,
        "days": days,
        "seeds": list(seed_tuple),
        "scale": scale,
        "start_day": start_day.isoformat(),
        "reproduction_command": _build_reproduction_command(
            days=days,
            seeds=seed_tuple,
            scale=scale,
            start_day=start_day,
        ),
        "analysis_config": analysis_config,
        "sample_sizes": sample_sizes,
        "lateness_drivers": {
            "data_basis": (
                "Greedy nearest_available_rider replay across all synthetic stores. "
                "actual_travel_time_s is planned delivery minus planned pickup seconds; "
                "was_late is planned_delivery_at > promised_by. Decision-time features use "
                "simulator estimated_travel_time_s and configured order/slack fields."
            ),
            "late_risk_model": late_risk,
            "demand_forecaster": demand_attribution,
        },
        "batching_and_utilization": batching,
        "friday_and_weather": {
            "friday": friday,
            "weather": weather,
        },
        "placement_and_shifts": placement,
        "demand_sensitivity": sensitivity,
        "limitations": limitations,
    }
    core_summary["analysis_hash"] = _analysis_hash(core_summary)
    return {
        **core_summary,
        "generated_at_utc": datetime.now(UTC).isoformat(),
    }


def _fmt(value: Any, digits: int = 4) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def _format_by_seed(by_seed: Sequence[Mapping[str, Any]], digits: int = 4) -> str:
    return "; ".join(
        f"{item['seed']}: {_fmt(item['value'], digits)} (n={item['sample_size_runs']})"
        for item in by_seed
    )


def _md_cell(value: Any) -> str:
    return str(value).replace("|", "\\|")


def _md_table(headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> str:
    output = [
        "| " + " | ".join(_md_cell(header) for header in headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in rows:
        output.append("| " + " | ".join(_md_cell(cell) for cell in row) + " |")
    return "\n".join(output)


def _render_feature_table(
    features: Sequence[Mapping[str, Any]],
    label_column: str,
) -> str:
    rows = [
        [
            f"`{row['feature']}`",
            _fmt(row["gain"], 4),
            _fmt(row["gain_share"], 4),
            _fmt(row["mean_abs_shap"], 6),
            _fmt(row["mean_signed_shap"], 6),
            _fmt(row["correlation_with_label"], 4),
            _fmt(row["finite_sample_size"], 0),
        ]
        for row in features
    ]
    return _md_table(
        [
            "Feature",
            "LightGBM gain",
            "Gain share",
            "Mean |SHAP|",
            "Mean signed SHAP",
            label_column,
            "Finite n",
        ],
        rows,
    )


def render_markdown(summary: Mapping[str, Any]) -> str:
    """Render docs/insight-report.md solely from the computed summary payload."""
    config = summary["analysis_config"]
    bench = config["benchmark_config"]
    samples = summary["sample_sizes"]
    lateness = summary["lateness_drivers"]
    late_model = lateness["late_risk_model"]
    demand_model = lateness["demand_forecaster"]
    batching = summary["batching_and_utilization"]
    friday = summary["friday_and_weather"]["friday"]
    weather = summary["friday_and_weather"]["weather"]
    placement = summary["placement_and_shifts"]
    sensitivity = summary["demand_sensitivity"]

    lines: list[str] = [
        "# DispatchIQ Insight Analysis and Limitations Report (M06)",
        "",
        "> **Synthetic-Data & Non-Causal Limitations:** All numbers in this report come from "
        "deterministic synthetic simulator runs inside explicit Cairo-like fixture bounds. No "
        "real order, rider, store, weather, or customer data is represented. Correlations, "
        "LightGBM gain / `pred_contrib=True` SHAP-style attributions, Friday/weather comparisons, "
        "placement candidates, and shift recommendations are observational associations on a "
        "small synthetic fixture, not causal effects, not statistical confidence intervals, and "
        "not evidence of real-world operational performance or savings. Validate any candidate "
        "action with controlled scenario replay before use.",
        "",
        "## Reproduction & Traceability",
        "",
        "Run from the repository root:",
        "",
        "```bash",
        str(summary["reproduction_command"]),
        "```",
        "",
        _md_table(
            ["Metadata", "Value"],
            [
                ["Task ID", f"`{summary['task_id']}`"],
                ["Git commit", f"`{summary['git_commit']}`"],
                ["Simulator config hash", f"`{summary['simulator_config_hash']}`"],
                ["Simulator config version", _fmt(summary["simulator_config_version"], 0)],
                ["Analysis hash (SHA-256)", f"`{summary['analysis_hash']}`"],
                ["Days", _fmt(summary["days"], 0)],
                ["Seeds", ", ".join(str(seed) for seed in summary["seeds"])],
                ["Scale", f"`{summary['scale']}`"],
                ["Start day", f"`{summary['start_day']}`"],
                ["Generated at (UTC)", f"`{summary['generated_at_utc']}`"],
                ["Report JSON", "`insight_summary.json` (all report numbers are rendered from it)"],
            ],
        ),
        "",
        "The analysis hash covers the deterministic computed payload (metadata, config, seeds, "
        "sample sizes, tables, and limitations); the wall-clock `generated_at_utc` field is "
        "excluded. Solver timing metrics are not included in the summary.",
        "",
        "### Analysis & Benchmark Configuration",
        "",
        _md_table(
            ["Setting", "Value"],
            [
                ["Replan interval (min)", _fmt(bench["replan_interval_minutes"], 0)],
                ["Solver time limit (ms)", _fmt(bench["solver_time_limit_ms"], 0)],
                [
                    "OR-Tools first-solution strategy",
                    f"`{config['ortools_analysis_options']['first_solution_strategy']}`",
                ],
                [
                    "OR-Tools local-search metaheuristic",
                    f"`{config['ortools_analysis_options']['local_search_metaheuristic']}`",
                ],
                ["Assumed speed (m/s)", _fmt(bench["assumed_speed_mps"], 0)],
                ["Stability penalty", _fmt(bench["stability_penalty"], 0)],
                ["Min improvement threshold", _fmt(bench["min_improvement_threshold"], 0)],
                [
                    "Demand sensitivity multipliers",
                    ", ".join(_fmt(multiplier, 2) for multiplier in config["demand_multipliers"]),
                ],
                ["High weather factor", _fmt(config["high_weather_factor"], 2)],
                ["Demand forecast horizon (min)", _fmt(config["demand_horizon_minutes"], 0)],
                ["Deficit ratio threshold", _fmt(config["deficit_ratio_threshold"], 2)],
                ["Attribution method", str(config["attribution_method"])],
                ["Chronological split", str(config["chronological_split"])],
                ["Order-record scope", str(config["order_record_scope"])],
                ["Variant scope", str(config["variant_scope"])],
            ],
        ),
        "",
        "### Sample Sizes",
        "",
        _md_table(
            ["Sample", "Count"],
            [
                ["Scenario runs (days × seeds)", _fmt(samples["scenario_runs"], 0)],
                ["Days", _fmt(samples["days"], 0)],
                ["Seeds", _fmt(samples["seeds"], 0)],
                ["Stores per scenario", _fmt(samples["stores_per_scenario"], 0)],
                ["Greedy store-day replays", _fmt(samples["store_day_replays_greedy"], 0)],
                ["Friday scenario runs", _fmt(samples["friday_scenario_runs"], 0)],
                ["Non-Friday scenario runs", _fmt(samples["non_friday_scenario_runs"], 0)],
                ["Friday dates", ", ".join(samples["friday_days"]) or "none"],
                ["Order records", _fmt(samples["order_records"], 0)],
                ["Assigned order sample", _fmt(samples["assigned_sample_size"], 0)],
                ["Late orders", _fmt(samples["late_orders"], 0)],
                ["Overall late-order rate (assigned)", _fmt(samples["late_order_rate"], 4)],
                ["Average lateness (s)", _fmt(samples["avg_lateness_s"], 2)],
                ["P95 lateness (s)", _fmt(samples["p95_lateness_s"], 2)],
                ["Unassigned orders", _fmt(samples["unassigned_orders"], 0)],
                ["Unassigned order rate", _fmt(samples["unassigned_order_rate"], 4)],
            ],
        ),
        "",
        "## 1. Lateness Drivers & Feature Attribution",
        "",
        str(lateness["data_basis"]),
        "",
        "### LateRiskModel",
        "",
        f"- **Attribution method:** {late_model['attribution_method']}",
        f"- **Top feature summary:** {late_model['top_feature_summary']}",
        "",
        _md_table(
            ["Late-risk sample split", "Rows"],
            [
                [
                    "Total assigned samples",
                    _fmt(late_model["sample_sizes"]["total_assigned_samples"], 0),
                ],
                ["Train", _fmt(late_model["sample_sizes"]["train"], 0)],
                ["Calibration", _fmt(late_model["sample_sizes"]["calibration"], 0)],
                ["Test", _fmt(late_model["sample_sizes"]["test"], 0)],
                ["Test late orders", _fmt(late_model["sample_sizes"]["test_late_orders"], 0)],
                ["Test late rate", _fmt(late_model["sample_sizes"]["test_late_rate"], 4)],
            ],
        ),
        "",
        _md_table(
            ["Test calibration metric", "Value"],
            [
                ["Brier score", _fmt(late_model["calibration_metrics"]["brier_score"], 4)],
                ["ECE", _fmt(late_model["calibration_metrics"]["ece"], 4)],
                [
                    "Chosen threshold",
                    _fmt(late_model["calibration_metrics"]["chosen_threshold"], 4),
                ],
                [
                    "Expected cost at threshold",
                    _fmt(late_model["calibration_metrics"]["expected_cost_at_threshold"], 4),
                ],
                [
                    "False-negative cost",
                    _fmt(late_model["calibration_metrics"]["false_negative_cost"], 2),
                ],
                [
                    "False-positive cost",
                    _fmt(late_model["calibration_metrics"]["false_positive_cost"], 2),
                ],
            ],
        ),
        "",
        _render_feature_table(late_model["features"], "Pearson r with late label"),
        "",
        "### LightGBMDemandForecaster (Point Head)",
        "",
        f"- **Attribution method:** {demand_model['attribution_method']}",
        f"- **Top feature summary:** {demand_model['top_feature_summary']}",
        f"- **Test MAE (orders per zone-bucket):** {_fmt(demand_model['test_mae_orders'], 4)}",
        "",
        _md_table(
            ["Demand-forecaster sample split", "Rows / values"],
            [
                ["Total rows", _fmt(demand_model["sample_sizes"]["total_rows"], 0)],
                ["Train", _fmt(demand_model["sample_sizes"]["train"], 0)],
                [
                    "Calibration holdout",
                    _fmt(demand_model["sample_sizes"]["calibration_holdout"], 0),
                ],
                ["Test", _fmt(demand_model["sample_sizes"]["test"], 0)],
                ["Source scenarios", _fmt(demand_model["sample_sizes"]["source_scenarios"], 0)],
                ["Horizon (min)", _fmt(demand_model["sample_sizes"]["horizon_minutes"], 0)],
            ],
        ),
        "",
        _render_feature_table(demand_model["features"], "Pearson r with order count"),
        "",
        "## 2. Batching & Rider Utilization",
        "",
        str(batching["scope"]),
        "",
        "Metric definitions:",
        "",
        "\n".join(
            f"- **{name}:** {description}"
            for name, description in sorted(batching["definitions"].items())
        ),
        "",
    ]

    batching_variants = batching["variants"]
    greedy_summary = batching_variants[VARIANT_GREEDY]
    ortools_summary = batching_variants[VARIANT_ORTOOLS]
    lines.extend(
        [
            _md_table(
                ["Variant sample", VARIANT_GREEDY, VARIANT_ORTOOLS],
                [
                    [
                        "Sample runs",
                        _fmt(greedy_summary["sample_size_runs"], 0),
                        _fmt(ortools_summary["sample_size_runs"], 0),
                    ],
                    [
                        "Seed count",
                        _fmt(greedy_summary["seed_count"], 0),
                        _fmt(ortools_summary["seed_count"], 0),
                    ],
                    [
                        "Total orders",
                        _fmt(greedy_summary["total_orders"], 0),
                        _fmt(ortools_summary["total_orders"], 0),
                    ],
                    [
                        "Assigned orders",
                        _fmt(greedy_summary["assigned_orders"], 0),
                        _fmt(ortools_summary["assigned_orders"], 0),
                    ],
                    [
                        "Unassigned orders (total)",
                        _fmt(greedy_summary["unassigned_orders_total"], 0),
                        _fmt(ortools_summary["unassigned_orders_total"], 0),
                    ],
                    [
                        "Active rider-route buckets",
                        _fmt(greedy_summary["active_routes_total"], 0),
                        _fmt(ortools_summary["active_routes_total"], 0),
                    ],
                    [
                        "Multi-order route buckets",
                        _fmt(greedy_summary["multi_order_routes_total"], 0),
                        _fmt(ortools_summary["multi_order_routes_total"], 0),
                    ],
                    [
                        "Max orders per route",
                        _fmt(greedy_summary["max_orders_per_route"], 0),
                        _fmt(ortools_summary["max_orders_per_route"], 0),
                    ],
                ],
            ),
            "",
        ]
    )
    comparison_metrics = (
        "late_order_rate",
        "avg_lateness_s",
        "p95_lateness_s",
        "unassigned_orders",
        "rider_utilization",
        "orders_per_rider_hour",
        "orders_per_route",
        "multi_order_route_share",
        "max_orders_per_route",
        "distance_per_order_m",
    )
    comparison_rows: list[list[Any]] = []
    for metric_name in comparison_metrics:
        greedy_metric = greedy_summary["metrics"][metric_name]
        ortools_metric = ortools_summary["metrics"][metric_name]
        comparison_rows.append(
            [
                f"`{metric_name}`",
                _fmt(greedy_metric["mean"], 4),
                f"{_fmt(greedy_metric['min'], 4)} – {_fmt(greedy_metric['max'], 4)}",
                _fmt(greedy_metric["range"], 4),
                _fmt(ortools_metric["mean"], 4),
                f"{_fmt(ortools_metric['min'], 4)} – {_fmt(ortools_metric['max'], 4)}",
                _fmt(ortools_metric["range"], 4),
            ]
        )
    lines.extend(
        [
            _md_table(
                [
                    "Metric",
                    f"{VARIANT_GREEDY} mean",
                    f"{VARIANT_GREEDY} min – max",
                    f"{VARIANT_GREEDY} range",
                    f"{VARIANT_ORTOOLS} mean",
                    f"{VARIANT_ORTOOLS} min – max",
                    f"{VARIANT_ORTOOLS} range",
                ],
                comparison_rows,
            ),
            "",
            "Mean is over store-day replay runs; min/max/range are across per-seed means (see "
            "`insight_summary.json` for per-seed values and run sample sizes).",
            "",
            "## 3. Friday & Weather Effects",
            "",
            "### Cairo Friday vs. Non-Friday",
            "",
            f"Definition: {friday['definition']}. Volume is orders per scenario run; late-order "
            "rate and lateness are computed over assigned order samples.",
            "",
            _md_table(
                [
                    "Day group",
                    "Scenario runs",
                    "Orders",
                    "Orders/run",
                    "Assigned n",
                    "Late orders",
                    "Late rate",
                    "Avg lateness s",
                    "P95 lateness s",
                    "Unassigned rate",
                ],
                [
                    [
                        label,
                        _fmt(group["sample_size_runs"], 0),
                        _fmt(group["orders"], 0),
                        _fmt(group["orders_per_run"], 4),
                        _fmt(group["assigned_sample_size"], 0),
                        _fmt(group["late_orders"], 0),
                        _fmt(group["late_order_rate"], 4),
                        _fmt(group["avg_lateness_s"], 2),
                        _fmt(group["p95_lateness_s"], 2),
                        _fmt(group["unassigned_order_rate"], 4),
                    ]
                    for label, group in (
                        ("Friday", friday["friday"]),
                        ("Non-Friday", friday["non_friday"]),
                    )
                ],
            ),
            "",
            "### Weather Factor Sensitivity",
            "",
            str(weather["method"]),
            "",
            _md_table(
                [
                    "Weather level",
                    "weather_factor",
                    "Sample orders",
                    "Mean estimated travel s",
                    "P95 estimated travel s",
                    "Proxy late orders",
                    "Proxy late rate",
                    "Avg proxy lateness s",
                    "P95 proxy lateness s",
                ],
                [
                    [
                        label,
                        _fmt(factor, 2),
                        _fmt(weather[key]["sample_size_orders"], 0),
                        _fmt(weather[key]["mean_estimated_travel_time_s"], 2),
                        _fmt(weather[key]["p95_estimated_travel_time_s"], 2),
                        _fmt(weather[key]["schedule_proxy_late_orders"], 0),
                        _fmt(weather[key]["schedule_proxy_late_rate"], 4),
                        _fmt(weather[key]["avg_proxy_lateness_s"], 2),
                        _fmt(weather[key]["p95_proxy_lateness_s"], 2),
                    ]
                    for label, key, factor in (
                        (
                            "Normal",
                            "normal",
                            weather["normal_weather_factor"],
                        ),
                        ("High", "high", weather["high_weather_factor"]),
                    )
                ],
            ),
            "",
        ]
    )

    hourly_context = placement["hourly_sample_context"]
    lines.extend(
        [
            "## 4. Store/Rider Placement & Shift Recommendations",
            "",
            str(placement["definition"]),
            "",
            f"- **Deficit rule:** {hourly_context['deficit_rule']}",
            "- **Total store-run sample size:** "
            f"{_fmt(hourly_context['total_store_run_sample_size'], 0)}",
            f"- **Total orders:** {_fmt(hourly_context['total_orders'], 0)}",
            f"- **Total assigned sample:** {_fmt(hourly_context['total_assigned_sample_size'], 0)}",
            "- **Overall assigned-order late rate:** "
            f"{_fmt(hourly_context['overall_late_order_rate'], 4)}",
            f"- **Scheduled rider slots (across all scenario runs):** "
            f"{_fmt(hourly_context['total_scheduled_rider_slots'], 0)}",
            f"- **Available rider slots (across all scenario runs):** "
            f"{_fmt(hourly_context['total_available_rider_slots'], 0)}",
            f"- **Overall orders per available rider-hour slot:** "
            f"{_fmt(hourly_context['overall_orders_per_available_slot'], 4)}",
            "",
            "### Cairo Hourly Demand, Lateness & Rider Coverage",
            "",
            _md_table(
                [
                    "Cairo hour",
                    "Orders",
                    "Scenario run n",
                    "Store-run n",
                    "Assigned n",
                    "Late rate",
                    "P95 lateness s",
                    "Scheduled rider slots",
                    "Available rider slots",
                    "Avg available riders/store-hour",
                    "Orders/available rider-hour",
                    "Deficit",
                ],
                [
                    [
                        row["cairo_hour_label"],
                        _fmt(row["order_count"], 0),
                        _fmt(row["scenario_run_sample_size"], 0),
                        _fmt(row["store_run_sample_size"], 0),
                        _fmt(row["assigned_sample_size"], 0),
                        _fmt(row["late_order_rate"], 4),
                        _fmt(row["p95_lateness_s"], 2),
                        _fmt(row["scheduled_rider_slots"], 0),
                        _fmt(row["available_rider_slots"], 0),
                        _fmt(row["avg_available_riders_per_store_hour"], 4),
                        _fmt(row["orders_per_available_rider"], 4),
                        "yes" if row["is_peak_deficit"] else "no",
                    ]
                    for row in placement["hourly"]
                ],
            ),
            "",
            "### Peak-Hour Deficit Windows",
            "",
            _md_table(
                [
                    "Cairo hour",
                    "Orders",
                    "Scenario run n",
                    "Assigned n",
                    "Late rate",
                    "P95 lateness s",
                    "Avg available riders/store-hour",
                    "Orders/available rider-hour",
                ],
                [
                    [
                        row["cairo_hour_label"],
                        _fmt(row["order_count"], 0),
                        _fmt(row["scenario_run_sample_size"], 0),
                        _fmt(row["assigned_sample_size"], 0),
                        _fmt(row["late_order_rate"], 4),
                        _fmt(row["p95_lateness_s"], 2),
                        _fmt(row["avg_available_riders_per_store_hour"], 4),
                        _fmt(row["orders_per_available_rider"], 4),
                    ]
                    for row in placement["deficit_windows"]
                ]
                or [["none flagged", "0", "0", "0", "n/a", "n/a", "n/a", "n/a"]],
            ),
            "",
            "### Synthetic Store Performance (Greedy Replay)",
            "",
            _md_table(
                [
                    "Store",
                    "Scenario run n",
                    "Orders",
                    "Assigned n",
                    "Late orders",
                    "Late rate",
                    "Avg lateness s",
                    "P95 lateness s",
                    "Unassigned",
                ],
                [
                    [
                        f"{row['store_name']} (`{row['store_id']}`)",
                        _fmt(row["sample_size_scenario_runs"], 0),
                        _fmt(row["orders"], 0),
                        _fmt(row["assigned_sample_size"], 0),
                        _fmt(row["late_orders"], 0),
                        _fmt(row["late_order_rate"], 4),
                        _fmt(row["avg_lateness_s"], 2),
                        _fmt(row["p95_lateness_s"], 2),
                        _fmt(row["unassigned_orders"], 0),
                    ]
                    for row in placement["stores"]
                ],
            ),
            "",
            "### Top Demand Zones (H3 Resolution 8)",
            "",
            _md_table(
                [
                    "Zone ID",
                    "Orders",
                    "Order share",
                    "Current synthetic store in zone",
                ],
                [
                    [
                        f"`{row['zone_id']}`",
                        _fmt(row["order_count"], 0),
                        _fmt(row["order_share"], 4),
                        "yes" if row["has_current_synthetic_store_zone"] else "no",
                    ]
                    for row in placement["top_demand_zones"]
                ]
                or [["none", "0", "0", "n/a"]],
            ),
            "",
            "### Data-Backed Candidate Recommendations",
            "",
            "\n".join(f"- {recommendation}" for recommendation in placement["recommendations"])
            or "- No candidate recommendations were flagged by the configured thresholds.",
            "",
            "## 5. ±20% Demand Sensitivity",
            "",
            str(sensitivity["scope"]),
            "",
            str(sensitivity["metric_uncertainty_definition"]),
            "",
            _md_table(
                [
                    "Demand multiplier",
                    "Config hash",
                    "Orders/day config",
                    "Scenario orders/run",
                    "Scenario runs",
                ],
                [
                    [
                        f"{_fmt(level['multiplier'], 2)}x",
                        f"`{level['config_hash']}`",
                        _fmt(level["orders_per_day_config"], 0),
                        _fmt(level["scenario_orders_per_run"], 0),
                        _fmt(level["scenario_runs"], 0),
                    ]
                    for level in sensitivity["levels"]
                ],
            ),
            "",
        ]
    )
    sensitivity_metric_names = (
        "late_order_rate",
        "avg_lateness_s",
        "p95_lateness_s",
        "unassigned_orders",
        "rider_utilization",
        "orders_per_rider_hour",
    )
    sensitivity_rows: list[list[Any]] = []
    for level in sensitivity["levels"]:
        for variant in (VARIANT_GREEDY, VARIANT_ORTOOLS):
            variant_block = level["variants"][variant]
            for metric_name in sensitivity_metric_names:
                metric = variant_block["metrics"][metric_name]
                sensitivity_rows.append(
                    [
                        f"{_fmt(level['multiplier'], 2)}x",
                        variant,
                        f"`{metric_name}`",
                        _fmt(metric["mean"], 4),
                        _fmt(metric["min"], 4),
                        _fmt(metric["max"], 4),
                        _fmt(metric["range"], 4),
                        _format_by_seed(metric["by_seed"]),
                        _fmt(variant_block["sample_size_runs"], 0),
                    ]
                )
    lines.extend(
        [
            _md_table(
                [
                    "Demand multiplier",
                    "Variant",
                    "Metric",
                    "Mean",
                    "Min",
                    "Max",
                    "Range",
                    "By seed (mean, n)",
                    "Runs",
                ],
                sensitivity_rows,
            ),
            "",
            "## 6. Limitations & Non-Causal Interpretation",
            "",
            "\n".join(f"- {item}" for item in summary["limitations"]),
            "",
            "---",
            "",
            "Generated directly from `insight_summary.json`; do not hand-edit report numbers. "
            "Re-run the reproduction command above to regenerate both artifacts.",
            "",
        ]
    )
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run deterministic M06 synthetic insight analysis and render the report."
    )
    parser.add_argument(
        "--days",
        type=int,
        default=DEFAULT_DAYS,
        help="Number of consecutive simulated calendar days (default: 5).",
    )
    parser.add_argument(
        "--seeds",
        type=str,
        default=DEFAULT_SEEDS,
        help="Comma-separated simulator seeds (default: 1,2,3).",
    )
    parser.add_argument(
        "--scale",
        choices=("small", "medium", "large"),
        default=DEFAULT_SCALE,
        help="Simulator scale profile (default: small).",
    )
    parser.add_argument(
        "--start-day",
        type=date.fromisoformat,
        default=DEFAULT_START_DAY,
        help="First simulated day YYYY-MM-DD (default: 2026-12-01).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="Directory where insight_summary.json is written (default: evals/reports/insight).",
    )
    parser.add_argument(
        "--write-doc",
        action="store_true",
        help="Also render docs/insight-report.md directly from the computed summary.",
    )
    parser.add_argument(
        "--doc-path",
        type=Path,
        default=DEFAULT_REPORT_PATH,
        help="Markdown report path when --write-doc is set (default: docs/insight-report.md).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.days <= 0:
        raise ValueError("--days must be positive")
    seeds = parse_seeds(args.seeds)
    summary = run_analysis(
        days=args.days,
        seeds=seeds,
        scale=args.scale,
        start_day=args.start_day,
    )
    output_dir: Path = args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    summary_path = output_dir / "insight_summary.json"
    summary_path.write_text(
        json.dumps(summary, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    if args.write_doc:
        doc_path: Path = args.doc_path
        doc_path.parent.mkdir(parents=True, exist_ok=True)
        doc_path.write_text(render_markdown(summary), encoding="utf-8")
    print(
        f"Insight analysis complete: analysis_hash={summary['analysis_hash']} "
        f"summary={summary_path}" + (f" report={args.doc_path}" if args.write_doc else "")
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
