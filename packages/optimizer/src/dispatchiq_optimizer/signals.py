"""Feature-flagged forecast/travel-time/late-risk signal integration for planning (M05).

When ``ForecastSignalConfig.enabled`` is False (default) or when signals are missing,
stale, or fallback-only, ``apply_forecast_signals_to_problem`` returns the exact
original ``DispatchProblem`` unchanged so baseline dispatch behavior is preserved.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from uuid import UUID

from dispatchiq_core.errors import DomainValidationError
from dispatchiq_core.models import DispatchProblem, FreshnessStatus
from dispatchiq_core.ports import TravelTimeProvider

from dispatchiq_optimizer.benchmark import (
    VARIANT_ORTOOLS,
    BenchmarkConfig,
    BenchmarkDayInput,
    PairedMetricComparison,
    compare_paired_metrics,
    replay_day_for_variant,
)


@dataclass(frozen=True)
class ForecastSignalConfig:
    """Validated feature-flag configuration for optional ML signals in planning."""

    enabled: bool = False
    late_risk_priority_boost_threshold: float = 0.7
    allow_stale_signals: bool = False
    max_boosted_priority: int = 10

    def __post_init__(self) -> None:
        if not isinstance(self.enabled, bool):
            raise DomainValidationError("enabled must be a boolean")
        if not isinstance(self.allow_stale_signals, bool):
            raise DomainValidationError("allow_stale_signals must be a boolean")
        if not (0.0 <= self.late_risk_priority_boost_threshold <= 1.0):
            raise DomainValidationError("late_risk_priority_boost_threshold must lie in [0, 1]")
        if (
            isinstance(self.max_boosted_priority, bool)
            or not isinstance(self.max_boosted_priority, int)
            or self.max_boosted_priority < 1
        ):
            raise DomainValidationError("max_boosted_priority must be a positive integer")


@dataclass(frozen=True)
class SignalApplicationResult:
    """Traceable result of applying optional ML signals to a ``DispatchProblem``."""

    problem: DispatchProblem
    signals_applied: bool
    adjusted_arc_count: int
    boosted_order_ids: tuple[UUID, ...]
    fallback_reason: str | None = None


def _is_usable_freshness(status: FreshnessStatus, *, allow_stale: bool) -> bool:
    if status is FreshnessStatus.FRESH:
        return True
    return allow_stale and status is FreshnessStatus.STALE


def apply_forecast_signals_to_problem(
    problem: DispatchProblem,
    *,
    config: ForecastSignalConfig | None = None,
    leg_corrections: Mapping[tuple[int, int], tuple[int, FreshnessStatus]] | None = None,
    order_late_risks: Mapping[UUID, tuple[float, FreshnessStatus]] | None = None,
) -> SignalApplicationResult:
    """Optionally adjust travel-time arcs and order priorities behind ``config.enabled``.

    Preserves ``problem`` identically when disabled or when signals are absent/unusable.
    """
    resolved = config if config is not None else ForecastSignalConfig()
    if not resolved.enabled:
        return SignalApplicationResult(
            problem=problem,
            signals_applied=False,
            adjusted_arc_count=0,
            boosted_order_ids=(),
            fallback_reason="feature_flag_disabled",
        )

    if not leg_corrections and not order_late_risks:
        return SignalApplicationResult(
            problem=problem,
            signals_applied=False,
            adjusted_arc_count=0,
            boosted_order_ids=(),
            fallback_reason="signals_missing",
        )

    adjusted_arcs = 0
    new_matrix_rows = [list(row) for row in problem.travel_time_matrix_s]
    size = len(new_matrix_rows)
    if leg_corrections:
        for (i, j), (corrected_s, freshness) in leg_corrections.items():
            if not _is_usable_freshness(freshness, allow_stale=resolved.allow_stale_signals):
                continue
            if not (0 <= i < size and 0 <= j < size) or i == j:
                continue
            if new_matrix_rows[i][j] is None:
                continue
            if isinstance(corrected_s, bool) or not isinstance(corrected_s, int) or corrected_s < 0:
                raise DomainValidationError("Corrected travel time must be a non-negative integer")
            if new_matrix_rows[i][j] != corrected_s:
                new_matrix_rows[i][j] = corrected_s
                adjusted_arcs += 1

    boosted_ids: list[UUID] = []
    updated_orders = []
    if order_late_risks:
        for order in problem.orders:
            entry = order_late_risks.get(order.id)
            if entry is None:
                updated_orders.append(order)
                continue
            prob, freshness = entry
            if (
                _is_usable_freshness(freshness, allow_stale=resolved.allow_stale_signals)
                and prob >= resolved.late_risk_priority_boost_threshold
                and order.priority < resolved.max_boosted_priority
            ):
                updated_orders.append(
                    order.model_copy(
                        update={"priority": min(resolved.max_boosted_priority, order.priority + 1)}
                    )
                )
                boosted_ids.append(order.id)
            else:
                updated_orders.append(order)
    else:
        updated_orders = list(problem.orders)

    if adjusted_arcs == 0 and not boosted_ids:
        return SignalApplicationResult(
            problem=problem,
            signals_applied=False,
            adjusted_arc_count=0,
            boosted_order_ids=(),
            fallback_reason="no_usable_fresh_signals",
        )

    adjusted_problem = problem.model_copy(
        update={
            "travel_time_matrix_s": tuple(tuple(row) for row in new_matrix_rows),
            "orders": tuple(updated_orders),
        }
    )
    return SignalApplicationResult(
        problem=adjusted_problem,
        signals_applied=True,
        adjusted_arc_count=adjusted_arcs,
        boosted_order_ids=tuple(sorted(boosted_ids, key=str)),
        fallback_reason=None,
    )


@dataclass(frozen=True)
class SignalABReplayReport:
    """A/B comparison of identical days with ML signals disabled vs enabled."""

    sample_days: int
    comparisons: tuple[PairedMetricComparison, ...]


def run_signal_ab_replay(
    days: Sequence[BenchmarkDayInput],
    *,
    baseline_travel_provider: TravelTimeProvider,
    signal_travel_provider: TravelTimeProvider,
    config: BenchmarkConfig | None = None,
) -> SignalABReplayReport:
    """Replay identical days with baseline routing vs signal-adjusted routing."""
    if not days:
        raise DomainValidationError("days cannot be empty")
    resolved_cfg = config if config is not None else BenchmarkConfig()

    base_rows = [
        replay_day_for_variant(
            day,
            variant=VARIANT_ORTOOLS,
            travel_time_provider=baseline_travel_provider,
            config=resolved_cfg,
        )
        for day in days
    ]
    signal_rows = [
        replay_day_for_variant(
            day,
            variant=VARIANT_ORTOOLS,
            travel_time_provider=signal_travel_provider,
            config=resolved_cfg,
        )
        for day in days
    ]

    metrics_to_compare: tuple[tuple[str, bool], ...] = (
        ("late_order_rate", True),
        ("avg_lateness_s", True),
        ("distance_per_order_m", True),
        ("mean_solve_time_ms", True),
    )
    comparisons = tuple(
        compare_paired_metrics(
            [float(getattr(r, name)) for r in base_rows],
            [float(getattr(r, name)) for r in signal_rows],
            metric_name=name,
            lower_is_better=lower_is_better,
            bootstrap_resamples=resolved_cfg.bootstrap_resamples,
            confidence=resolved_cfg.confidence_level,
            alpha=resolved_cfg.alpha,
            seed=resolved_cfg.bootstrap_seed + idx,
        )
        for idx, (name, lower_is_better) in enumerate(metrics_to_compare)
    )
    return SignalABReplayReport(sample_days=len(days), comparisons=comparisons)


__all__ = [
    "ForecastSignalConfig",
    "SignalABReplayReport",
    "SignalApplicationResult",
    "apply_forecast_signals_to_problem",
    "run_signal_ab_replay",
]
