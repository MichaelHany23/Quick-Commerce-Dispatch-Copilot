"""Deterministic seasonal-naive demand baseline with training-only residual intervals."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from numbers import Real
from typing import Any, Self

from dispatchiq_core.errors import DomainValidationError

from dispatchiq_forecasting.dataset import DatasetRow
from dispatchiq_forecasting.features import DemandFeatureRow


def _validate_quantile(value: Any, *, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, Real):
        raise DomainValidationError(
            f"{field_name} must be a finite number",
            details={"field": field_name, "value": value},
        )
    numeric = float(value)
    if not math.isfinite(numeric) or not 0.0 < numeric < 1.0:
        raise DomainValidationError(
            f"{field_name} must be finite and strictly between 0 and 1",
            details={"field": field_name, "value": value},
        )
    return numeric


def _empirical_quantile(sorted_values: Sequence[float], quantile: float) -> float:
    """Deterministic linear-interpolation empirical quantile on sorted values."""
    if not sorted_values:
        raise DomainValidationError("Cannot compute empirical quantile on empty residuals")
    if len(sorted_values) == 1:
        return sorted_values[0]
    position = (len(sorted_values) - 1) * quantile
    lower_index = int(math.floor(position))
    upper_index = int(math.ceil(position))
    fraction = position - lower_index
    lower_value = sorted_values[lower_index]
    upper_value = sorted_values[upper_index]
    return lower_value + (upper_value - lower_value) * fraction


def _validate_train_rows(train_rows: Sequence[DatasetRow]) -> tuple[DatasetRow, ...]:
    if isinstance(train_rows, str | bytes):
        raise DomainValidationError("train_rows must be a sequence of DatasetRow")
    try:
        rows = tuple(train_rows)
    except TypeError as exc:
        raise DomainValidationError("train_rows must be a sequence of DatasetRow") from exc
    if not rows:
        raise DomainValidationError("train_rows cannot be empty")
    for row in rows:
        if not isinstance(row, DatasetRow):
            raise DomainValidationError(
                f"train_rows must contain DatasetRow instances, got {type(row).__name__}"
            )
    return rows


@dataclass(frozen=True)
class DemandForecast:
    """Immutable non-negative demand forecast with ordered prediction intervals."""

    yhat: float
    yhat_lower: float
    yhat_upper: float

    def __post_init__(self) -> None:
        for field_name in ("yhat", "yhat_lower", "yhat_upper"):
            value = getattr(self, field_name)
            if isinstance(value, bool) or not isinstance(value, Real):
                raise DomainValidationError(
                    f"{field_name} must be a finite number",
                    details={"field": field_name, "value": value},
                )
            numeric = float(value)
            if not math.isfinite(numeric) or numeric < 0.0:
                raise DomainValidationError(
                    f"{field_name} must be finite and non-negative",
                    details={"field": field_name, "value": value},
                )
            object.__setattr__(self, field_name, numeric)
        if self.yhat_lower > self.yhat or self.yhat > self.yhat_upper:
            raise DomainValidationError(
                "Forecast interval must satisfy yhat_lower <= yhat <= yhat_upper",
                details={
                    "yhat_lower": self.yhat_lower,
                    "yhat": self.yhat,
                    "yhat_upper": self.yhat_upper,
                },
            )


def seasonal_naive_point_forecast(features: DemandFeatureRow) -> float:
    """Return the deterministic seasonal-naive point forecast from M01 lag features.

    Fallback order is strictly:
    ``lag_672_buckets`` -> ``lag_96_buckets`` -> ``rolling_mean_16`` ->
    ``rolling_mean_4`` -> ``lag_1_bucket`` -> ``0.0`` (only for a new zone or
    when all history is missing). No feature other than the row's strictly
    causal M01 history is consulted.
    """
    if not isinstance(features, DemandFeatureRow):
        raise DomainValidationError(f"Expected DemandFeatureRow, got {type(features).__name__}")

    candidates: tuple[float | int | None, ...] = (
        features.lag_672_buckets,
        features.lag_96_buckets,
        features.rolling_mean_16,
        features.rolling_mean_4,
        features.lag_1_bucket,
    )
    for candidate in candidates:
        if candidate is not None:
            value = float(candidate)
            if not math.isfinite(value) or value < 0.0:
                raise DomainValidationError(
                    "Seasonal-naive history feature must be finite and non-negative",
                    details={"value": candidate},
                )
            return value

    if features.is_new_zone or features.rolling_observed_count_16 == 0:
        return 0.0
    # All causal history is missing even though the zone is not marked new.
    return 0.0


def compute_seasonal_scale(train_rows: Sequence[DatasetRow]) -> float:
    """Compute a deterministic MASE scaling factor from training rows only.

    Prefers the in-sample seasonal difference implied by the longest available
    historical lag (672, then 96, then 1 bucket). If none produces a positive
    scale, falls back to the training mean absolute level, and finally to an
    explicit neutral unit scale of ``1.0`` for an all-zero training series.
    """
    rows = _validate_train_rows(train_rows)
    for attribute in ("lag_672_buckets", "lag_96_buckets", "lag_1_bucket"):
        differences: list[float] = []
        for row in rows:
            lag_value = getattr(row.features, attribute)
            if lag_value is not None:
                differences.append(abs(float(row.label_order_count) - float(lag_value)))
        if differences:
            scale = sum(differences) / len(differences)
            if scale > 0.0:
                return scale

    levels = [abs(float(row.label_order_count)) for row in rows]
    mean_level = sum(levels) / len(levels)
    if mean_level > 0.0:
        return mean_level
    return 1.0


class SeasonalNaiveForecaster:
    """Deterministic seasonal-naive benchmark with training-residual intervals."""

    def __init__(
        self,
        *,
        lower_quantile: float = 0.1,
        upper_quantile: float = 0.9,
    ) -> None:
        lower = _validate_quantile(lower_quantile, field_name="lower_quantile")
        upper = _validate_quantile(upper_quantile, field_name="upper_quantile")
        if lower >= upper:
            raise DomainValidationError(
                "lower_quantile must be strictly less than upper_quantile",
                details={"lower_quantile": lower, "upper_quantile": upper},
            )
        self.lower_quantile = lower
        self.upper_quantile = upper
        self._residual_lower: float | None = None
        self._residual_upper: float | None = None
        self._is_fitted = False

    @property
    def is_fitted(self) -> bool:
        """Whether residual interval calibration has been fitted."""
        return self._is_fitted

    @property
    def residual_lower(self) -> float:
        """Lower training-residual quantile offset."""
        if self._residual_lower is None:
            raise DomainValidationError("SeasonalNaiveForecaster must be fitted first")
        return self._residual_lower

    @property
    def residual_upper(self) -> float:
        """Upper training-residual quantile offset."""
        if self._residual_upper is None:
            raise DomainValidationError("SeasonalNaiveForecaster must be fitted first")
        return self._residual_upper

    def fit(self, train_rows: Sequence[DatasetRow]) -> Self:
        """Calibrate residual intervals using only the supplied training rows."""
        rows = _validate_train_rows(train_rows)
        residuals = [
            float(row.label_order_count) - seasonal_naive_point_forecast(row.features)
            for row in rows
        ]
        sorted_residuals = sorted(residuals)
        self._residual_lower = _empirical_quantile(sorted_residuals, self.lower_quantile)
        self._residual_upper = _empirical_quantile(sorted_residuals, self.upper_quantile)
        self._is_fitted = True
        return self

    def predict_features(self, features: DemandFeatureRow) -> DemandForecast:
        """Produce a non-negative point forecast and ordered interval for one feature row."""
        if not self._is_fitted:
            raise DomainValidationError("SeasonalNaiveForecaster must be fitted before prediction")
        point = seasonal_naive_point_forecast(features)
        lower = max(0.0, point + self.residual_lower)
        upper = max(0.0, point + self.residual_upper)
        lower = min(lower, point)
        upper = max(upper, point)
        return DemandForecast(yhat=point, yhat_lower=lower, yhat_upper=upper)

    def predict_row(self, row: DatasetRow) -> DemandForecast:
        """Produce a forecast for a DatasetRow using its M01 feature row."""
        if not isinstance(row, DatasetRow):
            raise DomainValidationError(f"Expected DatasetRow, got {type(row).__name__}")
        return self.predict_features(row.features)

    def predict_rows(self, rows: Sequence[DatasetRow]) -> tuple[DemandForecast, ...]:
        """Produce deterministic forecasts aligned with the supplied rows."""
        if isinstance(rows, str | bytes):
            raise DomainValidationError("rows must be a sequence of DatasetRow")
        try:
            materialized = tuple(rows)
        except TypeError as exc:
            raise DomainValidationError("rows must be a sequence of DatasetRow") from exc
        forecasts: list[DemandForecast] = []
        for row in materialized:
            if not isinstance(row, DatasetRow):
                raise DomainValidationError(
                    f"rows must contain DatasetRow instances, got {type(row).__name__}"
                )
            forecasts.append(self.predict_row(row))
        return tuple(forecasts)
