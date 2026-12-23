"""Deterministic demand forecast metrics and comparison report contracts."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from numbers import Real
from typing import Any

from dispatchiq_core.errors import DomainValidationError

_HEX_LOWER_CHARS = frozenset("0123456789abcdef")


def _as_finite_float_list(values: Sequence[float], *, field_name: str) -> list[float]:
    """Validate a non-empty numeric sequence and return finite Python floats."""
    if isinstance(values, str | bytes):
        raise DomainValidationError(
            f"{field_name} must be a numeric sequence",
            details={"field": field_name},
        )
    try:
        raw_values = list(values)
    except TypeError as exc:
        raise DomainValidationError(
            f"{field_name} must be a numeric sequence",
            details={"field": field_name},
        ) from exc

    if not raw_values:
        raise DomainValidationError(
            f"{field_name} cannot be empty",
            details={"field": field_name},
        )

    converted: list[float] = []
    for index, value in enumerate(raw_values):
        if isinstance(value, bool) or not isinstance(value, Real):
            raise DomainValidationError(
                f"{field_name} must contain only finite numbers",
                details={"field": field_name, "index": index, "value": value},
            )
        numeric = float(value)
        if not math.isfinite(numeric):
            raise DomainValidationError(
                f"{field_name} must contain only finite numbers",
                details={"field": field_name, "index": index},
            )
        converted.append(numeric)
    return converted


def _require_aligned_series(
    values: Sequence[Sequence[float]],
    *,
    field_names: tuple[str, ...],
) -> tuple[list[float], ...]:
    converted = tuple(
        _as_finite_float_list(series, field_name=name)
        for series, name in zip(values, field_names, strict=True)
    )
    lengths = {len(series) for series in converted}
    if len(lengths) != 1:
        raise DomainValidationError(
            "Aligned metric inputs must have identical lengths",
            details={
                name: len(series) for name, series in zip(field_names, converted, strict=True)
            },
        )
    return converted


def _require_finite(value: Any, *, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, Real):
        raise DomainValidationError(
            f"{field_name} must be a finite number",
            details={"field": field_name, "value": value},
        )
    numeric = float(value)
    if not math.isfinite(numeric):
        raise DomainValidationError(
            f"{field_name} must be finite",
            details={"field": field_name},
        )
    return numeric


def _require_quantile(value: Any, *, field_name: str = "quantile") -> float:
    numeric = _require_finite(value, field_name=field_name)
    if not 0.0 < numeric < 1.0:
        raise DomainValidationError(
            f"{field_name} must be strictly between 0 and 1",
            details={"field": field_name, "value": numeric},
        )
    return numeric


def _require_strict_int(value: Any, *, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise DomainValidationError(
            f"{field_name} must be an integer",
            details={"field": field_name, "value": value},
        )
    return int(value)


def _require_bool(value: Any, *, field_name: str) -> bool:
    if not isinstance(value, bool):
        raise DomainValidationError(
            f"{field_name} must be a boolean",
            details={"field": field_name, "value": value},
        )
    return value


def _validate_sha256_hex(value: Any, *, field_name: str) -> str:
    if (
        not isinstance(value, str)
        or len(value) != 64
        or any(char not in _HEX_LOWER_CHARS for char in value)
    ):
        raise DomainValidationError(
            f"{field_name} must be a 64-character lowercase hexadecimal SHA-256 digest",
            details={"field": field_name, "value": value},
        )
    return value


def wape(actuals: Sequence[float], predictions: Sequence[float]) -> float:
    """Compute Weighted Absolute Percentage Error: sum(|y - yhat|) / sum(|y|).

    When ``sum(|y|) == 0`` the metric is defined as ``0.0`` only if every error is
    also exactly zero (a perfect zero-demand forecast). Otherwise the metric is
    undefined and raises :class:`DomainValidationError` instead of returning NaN/Inf.
    """
    actual_values, predicted_values = _require_aligned_series(
        (actuals, predictions), field_names=("actuals", "predictions")
    )
    denominator = sum(abs(value) for value in actual_values)
    numerator = sum(
        abs(actual - predicted)
        for actual, predicted in zip(actual_values, predicted_values, strict=True)
    )
    if denominator == 0.0:
        if numerator == 0.0:
            return 0.0
        raise DomainValidationError(
            "WAPE is undefined when sum(|actuals|) is zero and errors are non-zero",
            details={"absolute_error_sum": numerator, "actual_sum": denominator},
        )
    return numerator / denominator


def mae(actuals: Sequence[float], predictions: Sequence[float]) -> float:
    """Compute Mean Absolute Error over aligned actual/prediction series."""
    actual_values, predicted_values = _require_aligned_series(
        (actuals, predictions), field_names=("actuals", "predictions")
    )
    total = sum(
        abs(actual - predicted)
        for actual, predicted in zip(actual_values, predicted_values, strict=True)
    )
    return total / len(actual_values)


def mase(
    actuals: Sequence[float],
    predictions: Sequence[float],
    *,
    seasonal_scale: float,
) -> float:
    """Compute Mean Absolute Scaled Error with an explicit positive seasonal scale."""
    scale = _require_finite(seasonal_scale, field_name="seasonal_scale")
    if scale <= 0.0:
        raise DomainValidationError(
            "seasonal_scale must be strictly positive",
            details={"seasonal_scale": scale},
        )
    return mae(actuals, predictions) / scale


def interval_coverage(
    actuals: Sequence[float],
    lower: Sequence[float],
    upper: Sequence[float],
) -> float:
    """Compute empirical prediction-interval coverage with inclusive bounds."""
    actual_values, lower_values, upper_values = _require_aligned_series(
        (actuals, lower, upper),
        field_names=("actuals", "lower", "upper"),
    )
    covered = 0
    for index, (actual, low, high) in enumerate(
        zip(actual_values, lower_values, upper_values, strict=True)
    ):
        if low > high:
            raise DomainValidationError(
                "Prediction interval lower bound cannot exceed upper bound",
                details={"index": index, "lower": low, "upper": high},
            )
        if low <= actual <= high:
            covered += 1
    return covered / len(actual_values)


def pinball_loss(
    actuals: Sequence[float],
    predictions: Sequence[float],
    *,
    quantile: float,
) -> float:
    """Compute mean pinball (quantile) loss for a quantile in (0, 1)."""
    checked_quantile = _require_quantile(quantile, field_name="quantile")
    actual_values, predicted_values = _require_aligned_series(
        (actuals, predictions), field_names=("actuals", "predictions")
    )
    losses: list[float] = []
    for actual, predicted in zip(actual_values, predicted_values, strict=True):
        residual = actual - predicted
        if residual >= 0.0:
            losses.append(checked_quantile * residual)
        else:
            losses.append((checked_quantile - 1.0) * residual)
    return sum(losses) / len(losses)


@dataclass(frozen=True)
class ForecastMetrics:
    """Immutable evaluation metrics for one model on one evaluation split."""

    sample_count: int
    wape: float
    mase: float
    mae: float
    interval_coverage: float
    pinball_loss: float
    lower_pinball_loss: float
    upper_pinball_loss: float

    def __post_init__(self) -> None:
        sample_count = _require_strict_int(self.sample_count, field_name="sample_count")
        if sample_count <= 0:
            raise DomainValidationError(
                "sample_count must be positive",
                details={"sample_count": sample_count},
            )

        for field_name in (
            "wape",
            "mase",
            "mae",
            "interval_coverage",
            "pinball_loss",
            "lower_pinball_loss",
            "upper_pinball_loss",
        ):
            numeric = _require_finite(getattr(self, field_name), field_name=field_name)
            if numeric < 0.0:
                raise DomainValidationError(
                    f"{field_name} must be non-negative",
                    details={"field": field_name, "value": numeric},
                )
            object.__setattr__(self, field_name, numeric)

        if self.interval_coverage > 1.0:
            raise DomainValidationError(
                "interval_coverage must be between 0 and 1",
                details={"interval_coverage": self.interval_coverage},
            )


@dataclass(frozen=True)
class FoldModelMetrics:
    """Per-fold metrics for both the seasonal-naive baseline and LightGBM."""

    fold_index: int
    seasonal_naive: ForecastMetrics
    lightgbm: ForecastMetrics

    def __post_init__(self) -> None:
        fold_index = _require_strict_int(self.fold_index, field_name="fold_index")
        if fold_index < 0:
            raise DomainValidationError(
                "fold_index must be non-negative",
                details={"fold_index": fold_index},
            )
        if not isinstance(self.seasonal_naive, ForecastMetrics):
            raise DomainValidationError("seasonal_naive must be a ForecastMetrics instance")
        if not isinstance(self.lightgbm, ForecastMetrics):
            raise DomainValidationError("lightgbm must be a ForecastMetrics instance")


@dataclass(frozen=True)
class ModelComparisonReport:
    """Complete, reproducible comparison report with an explicit promotion decision."""

    feature_version: int
    data_hash: str
    golden_hash: str
    simulator_config_version: int
    simulator_config_hash: str
    random_seed: int
    fold_metrics: tuple[FoldModelMetrics, ...]
    seasonal_naive_golden: ForecastMetrics
    lightgbm_golden: ForecastMetrics
    wape_improvement_pct: float
    beats_baseline: bool
    meets_15pct_wape_target: bool
    promoted: bool
    decision_reason: str

    def __post_init__(self) -> None:
        _require_strict_int(self.feature_version, field_name="feature_version")
        _validate_sha256_hex(self.data_hash, field_name="data_hash")
        _validate_sha256_hex(self.golden_hash, field_name="golden_hash")
        _require_strict_int(self.simulator_config_version, field_name="simulator_config_version")
        _validate_sha256_hex(self.simulator_config_hash, field_name="simulator_config_hash")
        random_seed = _require_strict_int(self.random_seed, field_name="random_seed")
        if random_seed < 0:
            raise DomainValidationError(
                "random_seed must be non-negative",
                details={"random_seed": random_seed},
            )

        folds = tuple(self.fold_metrics)
        object.__setattr__(self, "fold_metrics", folds)
        if not folds:
            raise DomainValidationError("fold_metrics cannot be empty")
        for fold in folds:
            if not isinstance(fold, FoldModelMetrics):
                raise DomainValidationError("fold_metrics must contain FoldModelMetrics")
        if not isinstance(self.seasonal_naive_golden, ForecastMetrics):
            raise DomainValidationError("seasonal_naive_golden must be a ForecastMetrics instance")
        if not isinstance(self.lightgbm_golden, ForecastMetrics):
            raise DomainValidationError("lightgbm_golden must be a ForecastMetrics instance")

        object.__setattr__(
            self,
            "wape_improvement_pct",
            _require_finite(self.wape_improvement_pct, field_name="wape_improvement_pct"),
        )
        beats_baseline = _require_bool(self.beats_baseline, field_name="beats_baseline")
        meets_target = _require_bool(
            self.meets_15pct_wape_target, field_name="meets_15pct_wape_target"
        )
        promoted = _require_bool(self.promoted, field_name="promoted")
        if meets_target and not beats_baseline:
            raise DomainValidationError(
                "meets_15pct_wape_target cannot be True when beats_baseline is False"
            )
        if promoted != (beats_baseline and meets_target):
            raise DomainValidationError(
                "promoted must equal (beats_baseline and meets_15pct_wape_target)"
            )
        if not isinstance(self.decision_reason, str) or not self.decision_reason.strip():
            raise DomainValidationError("decision_reason must be a non-empty string")

    @property
    def golden_seasonal_naive(self) -> ForecastMetrics:
        """Alias for golden-holdout seasonal-naive metrics."""
        return self.seasonal_naive_golden

    @property
    def golden_lightgbm(self) -> ForecastMetrics:
        """Alias for golden-holdout LightGBM metrics."""
        return self.lightgbm_golden

    @property
    def seasonal_naive_fold_metrics(self) -> tuple[ForecastMetrics, ...]:
        """Seasonal-naive metrics aligned with ``fold_metrics``."""
        return tuple(fold.seasonal_naive for fold in self.fold_metrics)

    @property
    def lightgbm_fold_metrics(self) -> tuple[ForecastMetrics, ...]:
        """LightGBM metrics aligned with ``fold_metrics``."""
        return tuple(fold.lightgbm for fold in self.fold_metrics)


def compute_forecast_metrics(
    actuals: Sequence[float],
    predictions: Sequence[float],
    lower: Sequence[float],
    upper: Sequence[float],
    *,
    seasonal_scale: float,
    lower_quantile: float = 0.1,
    upper_quantile: float = 0.9,
) -> ForecastMetrics:
    """Compute the complete point and interval metric bundle for one evaluation split."""
    lower_q = _require_quantile(lower_quantile, field_name="lower_quantile")
    upper_q = _require_quantile(upper_quantile, field_name="upper_quantile")
    if lower_q >= upper_q:
        raise DomainValidationError(
            "lower_quantile must be strictly less than upper_quantile",
            details={"lower_quantile": lower_q, "upper_quantile": upper_q},
        )

    sample_count = len(_as_finite_float_list(actuals, field_name="actuals"))
    lower_loss = pinball_loss(actuals, lower, quantile=lower_q)
    upper_loss = pinball_loss(actuals, upper, quantile=upper_q)
    return ForecastMetrics(
        sample_count=sample_count,
        wape=wape(actuals, predictions),
        mase=mase(actuals, predictions, seasonal_scale=seasonal_scale),
        mae=mae(actuals, predictions),
        interval_coverage=interval_coverage(actuals, lower, upper),
        pinball_loss=(lower_loss + upper_loss) / 2.0,
        lower_pinball_loss=lower_loss,
        upper_pinball_loss=upper_loss,
    )
