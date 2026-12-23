"""CPU-only global LightGBM demand forecaster and golden-holdout comparison pipeline."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from numbers import Real
from typing import Any, Self

import lightgbm as lgb
import numpy as np
from dispatchiq_core.errors import DomainValidationError
from numpy.typing import NDArray

from dispatchiq_forecasting.baselines import (
    DemandForecast,
    SeasonalNaiveForecaster,
    compute_seasonal_scale,
)
from dispatchiq_forecasting.dataset import DatasetRow, ForecastDatasetBundle
from dispatchiq_forecasting.features import DemandFeatureRow
from dispatchiq_forecasting.metrics import (
    FoldModelMetrics,
    ForecastMetrics,
    ModelComparisonReport,
    compute_forecast_metrics,
)

FEATURE_NAMES: tuple[str, ...] = (
    "cairo_hour",
    "cairo_minute",
    "cairo_day_of_week",
    "is_friday",
    "hour_sin",
    "hour_cos",
    "is_new_zone",
    "missing_lag_count",
    "lag_1_bucket",
    "lag_4_buckets",
    "lag_96_buckets",
    "lag_672_buckets",
    "rolling_mean_4",
    "rolling_mean_16",
    "rolling_observed_count_16",
    "is_ramadan",
    "weather_factor",
    "horizon_minutes",
    "zone_code",
)

_POINT_OBJECTIVE = "regression_l1"
_QUANTILE_OBJECTIVE = "quantile"


def _require_strict_int(value: Any, *, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise DomainValidationError(
            f"{field_name} must be an integer",
            details={"field": field_name, "value": value},
        )
    return int(value)


def _require_positive_int(value: Any, *, field_name: str) -> int:
    checked = _require_strict_int(value, field_name=field_name)
    if checked <= 0:
        raise DomainValidationError(
            f"{field_name} must be positive",
            details={"field": field_name, "value": checked},
        )
    return checked


def _require_finite_float(value: Any, *, field_name: str) -> float:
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


def _require_quantile(value: Any, *, field_name: str) -> float:
    numeric = _require_finite_float(value, field_name=field_name)
    if not 0.0 < numeric < 1.0:
        raise DomainValidationError(
            f"{field_name} must be strictly between 0 and 1",
            details={"field": field_name, "value": numeric},
        )
    return numeric


@dataclass(frozen=True)
class LightGBMConfig:
    """Validated deterministic CPU-only LightGBM configuration."""

    random_seed: int = 42
    n_estimators: int = 200
    learning_rate: float = 0.05
    num_leaves: int = 31
    min_child_samples: int = 20
    n_jobs: int = 1
    lower_quantile: float = 0.1
    upper_quantile: float = 0.9

    def __post_init__(self) -> None:
        seed = _require_strict_int(self.random_seed, field_name="random_seed")
        if seed < 0:
            raise DomainValidationError(
                "random_seed must be non-negative",
                details={"random_seed": seed},
            )
        _require_positive_int(self.n_estimators, field_name="n_estimators")
        learning_rate = _require_finite_float(self.learning_rate, field_name="learning_rate")
        if learning_rate <= 0.0:
            raise DomainValidationError("learning_rate must be positive")
        num_leaves = _require_strict_int(self.num_leaves, field_name="num_leaves")
        if num_leaves < 2:
            raise DomainValidationError(
                "num_leaves must be at least 2",
                details={"num_leaves": num_leaves},
            )
        _require_positive_int(self.min_child_samples, field_name="min_child_samples")
        n_jobs = _require_strict_int(self.n_jobs, field_name="n_jobs")
        if n_jobs != 1:
            raise DomainValidationError(
                "n_jobs must be 1 for deterministic CPU execution",
                details={"n_jobs": n_jobs},
            )
        lower = _require_quantile(self.lower_quantile, field_name="lower_quantile")
        upper = _require_quantile(self.upper_quantile, field_name="upper_quantile")
        if lower >= upper:
            raise DomainValidationError(
                "lower_quantile must be strictly less than upper_quantile",
                details={"lower_quantile": lower, "upper_quantile": upper},
            )


def _optional_float(value: int | float | bool | None) -> float:
    if value is None:
        return math.nan
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    return float(value)


def encode_feature_matrix(
    features: Sequence[DemandFeatureRow],
    *,
    zone_codes: Mapping[str, int] | None = None,
) -> NDArray[np.float64]:
    """Encode M01 demand features deterministically for LightGBM.

    ``None`` historical lag/mean/context values are preserved as ``NaN`` so
    LightGBM handles genuine missingness. They are never coerced to ``0.0``.
    """
    if isinstance(features, str | bytes):
        raise DomainValidationError("features must be a sequence of DemandFeatureRow")
    try:
        rows = tuple(features)
    except TypeError as exc:
        raise DomainValidationError("features must be a sequence of DemandFeatureRow") from exc

    matrix: list[list[float]] = []
    for feature in rows:
        if not isinstance(feature, DemandFeatureRow):
            raise DomainValidationError(
                f"features must contain DemandFeatureRow instances, got {type(feature).__name__}"
            )
        zone_code = -1.0 if zone_codes is None else float(zone_codes.get(feature.zone_id, -1))
        matrix.append(
            [
                float(feature.cairo_hour),
                float(feature.cairo_minute),
                float(feature.cairo_day_of_week),
                1.0 if feature.is_friday else 0.0,
                float(feature.hour_sin),
                float(feature.hour_cos),
                1.0 if feature.is_new_zone else 0.0,
                float(feature.missing_lag_count),
                _optional_float(feature.lag_1_bucket),
                _optional_float(feature.lag_4_buckets),
                _optional_float(feature.lag_96_buckets),
                _optional_float(feature.lag_672_buckets),
                _optional_float(feature.rolling_mean_4),
                _optional_float(feature.rolling_mean_16),
                float(feature.rolling_observed_count_16),
                _optional_float(feature.is_ramadan),
                _optional_float(feature.weather_factor),
                float(feature.horizon_minutes),
                zone_code,
            ]
        )
    return np.asarray(matrix, dtype=np.float64)


def _validate_rows(rows: Sequence[DatasetRow], *, field_name: str) -> tuple[DatasetRow, ...]:
    if isinstance(rows, str | bytes):
        raise DomainValidationError(f"{field_name} must be a sequence of DatasetRow")
    try:
        materialized = tuple(rows)
    except TypeError as exc:
        raise DomainValidationError(f"{field_name} must be a sequence of DatasetRow") from exc
    for row in materialized:
        if not isinstance(row, DatasetRow):
            raise DomainValidationError(
                f"{field_name} must contain DatasetRow instances, got {type(row).__name__}"
            )
    return materialized


def _train_booster(
    matrix: NDArray[np.float64],
    labels: NDArray[np.float64],
    *,
    config: LightGBMConfig,
    objective: str,
    quantile: float | None = None,
) -> Any:
    parameters: dict[str, Any] = {
        "objective": objective,
        "learning_rate": config.learning_rate,
        "num_leaves": config.num_leaves,
        "min_data_in_leaf": config.min_child_samples,
        "num_threads": config.n_jobs,
        "seed": config.random_seed,
        "bagging_seed": config.random_seed,
        "feature_fraction_seed": config.random_seed,
        "data_random_seed": config.random_seed,
        "deterministic": True,
        "force_row_wise": True,
        "verbosity": -1,
    }
    if quantile is not None:
        parameters["alpha"] = quantile
    dataset = lgb.Dataset(matrix, label=labels, free_raw_data=True)
    return lgb.train(parameters, dataset, num_boost_round=config.n_estimators)


class LightGBMDemandForecaster:
    """Global CPU-only LightGBM demand model with point and quantile heads."""

    def __init__(self, config: LightGBMConfig | None = None) -> None:
        resolved_config = config if config is not None else LightGBMConfig()
        if not isinstance(resolved_config, LightGBMConfig):
            raise DomainValidationError("config must be a LightGBMConfig instance")
        self.config = resolved_config
        self._zone_codes: dict[str, int] | None = None
        self._point_model: Any | None = None
        self._lower_model: Any | None = None
        self._upper_model: Any | None = None
        self._is_fitted = False

    @property
    def is_fitted(self) -> bool:
        """Whether the point and quantile boosters have been trained."""
        return self._is_fitted

    def encode_features(self, rows: Sequence[DatasetRow]) -> NDArray[np.float64]:
        """Encode dataset rows using the zone mapping learned during ``fit``."""
        if not self._is_fitted or self._zone_codes is None:
            raise DomainValidationError("LightGBMDemandForecaster must be fitted before encoding")
        materialized = _validate_rows(rows, field_name="rows")
        return encode_feature_matrix(
            tuple(row.features for row in materialized),
            zone_codes=self._zone_codes,
        )

    def fit(self, train_rows: Sequence[DatasetRow]) -> Self:
        """Train point and quantile boosters strictly on the supplied rows."""
        rows = _validate_rows(train_rows, field_name="train_rows")
        if not rows:
            raise DomainValidationError("train_rows cannot be empty")

        zone_ids = sorted({row.features.zone_id for row in rows})
        zone_codes = {zone_id: index for index, zone_id in enumerate(zone_ids)}
        matrix = encode_feature_matrix(
            tuple(row.features for row in rows),
            zone_codes=zone_codes,
        )
        labels = np.asarray([row.label_order_count for row in rows], dtype=np.float64)

        self._point_model = _train_booster(
            matrix,
            labels,
            config=self.config,
            objective=_POINT_OBJECTIVE,
        )
        self._lower_model = _train_booster(
            matrix,
            labels,
            config=self.config,
            objective=_QUANTILE_OBJECTIVE,
            quantile=self.config.lower_quantile,
        )
        self._upper_model = _train_booster(
            matrix,
            labels,
            config=self.config,
            objective=_QUANTILE_OBJECTIVE,
            quantile=self.config.upper_quantile,
        )
        self._zone_codes = zone_codes
        self._is_fitted = True
        return self

    def _require_fitted(self) -> tuple[Any, Any, Any, dict[str, int]]:
        if (
            not self._is_fitted
            or self._point_model is None
            or self._lower_model is None
            or self._upper_model is None
            or self._zone_codes is None
        ):
            raise DomainValidationError("LightGBMDemandForecaster must be fitted before prediction")
        return self._point_model, self._lower_model, self._upper_model, self._zone_codes

    def predict_features(
        self,
        features: Sequence[DemandFeatureRow],
    ) -> tuple[DemandForecast, ...]:
        """Predict non-negative ordered intervals for demand feature rows."""
        point_model, lower_model, upper_model, zone_codes = self._require_fitted()
        if isinstance(features, str | bytes):
            raise DomainValidationError("features must be a sequence of DemandFeatureRow")
        try:
            materialized = tuple(features)
        except TypeError as exc:
            raise DomainValidationError("features must be a sequence of DemandFeatureRow") from exc
        if not materialized:
            return ()
        matrix = encode_feature_matrix(materialized, zone_codes=zone_codes)
        raw_point = np.asarray(point_model.predict(matrix), dtype=np.float64)
        raw_lower = np.asarray(lower_model.predict(matrix), dtype=np.float64)
        raw_upper = np.asarray(upper_model.predict(matrix), dtype=np.float64)

        point = np.clip(raw_point, 0.0, None)
        lower = np.clip(raw_lower, 0.0, None)
        upper = np.clip(raw_upper, 0.0, None)
        lower = np.minimum(lower, point)
        upper = np.maximum(upper, point)

        return tuple(
            DemandForecast(
                yhat=float(point[index]),
                yhat_lower=float(lower[index]),
                yhat_upper=float(upper[index]),
            )
            for index in range(len(materialized))
        )

    def predict_rows(self, rows: Sequence[DatasetRow]) -> tuple[DemandForecast, ...]:
        """Predict deterministic forecasts aligned with the supplied dataset rows."""
        materialized = _validate_rows(rows, field_name="rows")
        return self.predict_features(tuple(row.features for row in materialized))

    def predict_row(self, row: DatasetRow) -> DemandForecast:
        """Predict a forecast for a single dataset row."""
        if not isinstance(row, DatasetRow):
            raise DomainValidationError(f"Expected DatasetRow, got {type(row).__name__}")
        forecasts = self.predict_features((row.features,))
        return forecasts[0]


def collect_pre_golden_rows(bundle: ForecastDatasetBundle) -> tuple[DatasetRow, ...]:
    """Collect every unique row strictly before the golden holdout window.

    Rows are sourced only from the rolling folds (train and validation), and
    are filtered to ``label_bucket_start < golden_start_utc`` and
    ``features.as_of < golden_start_utc`` so golden rows are never used.
    """
    if not isinstance(bundle, ForecastDatasetBundle):
        raise DomainValidationError("bundle must be a ForecastDatasetBundle instance")

    by_key: dict[tuple[str, datetime, datetime, int], DatasetRow] = {}
    for fold in bundle.folds:
        for row in (*fold.train_rows, *fold.val_rows):
            if row.label_bucket_start >= bundle.golden_start_utc:
                continue
            if row.features.as_of >= bundle.golden_start_utc:
                continue
            key = (
                row.features.zone_id,
                row.features.as_of,
                row.features.target_bucket_start,
                row.features.horizon_minutes,
            )
            existing = by_key.get(key)
            if existing is not None and existing != row:
                raise DomainValidationError(
                    "Conflicting pre-golden rows share the same zone/as_of/horizon key",
                    details={
                        "zone_id": row.features.zone_id,
                        "as_of": row.features.as_of.isoformat(),
                        "horizon_minutes": row.features.horizon_minutes,
                    },
                )
            by_key[key] = row

    rows = sorted(
        by_key.values(),
        key=lambda item: (
            item.features.as_of,
            item.features.zone_id,
            item.features.horizon_minutes,
        ),
    )
    if not rows:
        raise DomainValidationError("Bundle contains no pre-golden training rows")
    return tuple(rows)


def _metrics_for_predictions(
    rows: Sequence[DatasetRow],
    predictions: Sequence[DemandForecast],
    *,
    seasonal_scale: float,
    lower_quantile: float,
    upper_quantile: float,
) -> ForecastMetrics:
    actuals = [float(row.label_order_count) for row in rows]
    point = [forecast.yhat for forecast in predictions]
    lower = [forecast.yhat_lower for forecast in predictions]
    upper = [forecast.yhat_upper for forecast in predictions]
    return compute_forecast_metrics(
        actuals,
        point,
        lower,
        upper,
        seasonal_scale=seasonal_scale,
        lower_quantile=lower_quantile,
        upper_quantile=upper_quantile,
    )


def evaluate_demand_models(
    bundle: ForecastDatasetBundle,
    *,
    config: LightGBMConfig,
) -> ModelComparisonReport:
    """Evaluate seasonal-naive and LightGBM on identical fold and golden rows.

    Every model is trained only on its fold's ``train_rows`` for rolling-origin
    evaluation and on strictly pre-golden rows for the fixed golden holdout.
    Failures to beat the baseline or reach the 15% WAPE improvement target are
    reported honestly with ``promoted=False`` rather than raising.
    """
    if not isinstance(bundle, ForecastDatasetBundle):
        raise DomainValidationError("bundle must be a ForecastDatasetBundle instance")
    if not isinstance(config, LightGBMConfig):
        raise DomainValidationError("config must be a LightGBMConfig instance")
    if not bundle.golden_holdout_rows:
        raise DomainValidationError("bundle.golden_holdout_rows cannot be empty")

    fold_metrics: list[FoldModelMetrics] = []
    for fold in bundle.folds:
        seasonal_scale = compute_seasonal_scale(fold.train_rows)
        baseline = SeasonalNaiveForecaster(
            lower_quantile=config.lower_quantile,
            upper_quantile=config.upper_quantile,
        ).fit(fold.train_rows)
        baseline_predictions = baseline.predict_rows(fold.val_rows)
        baseline_metrics = _metrics_for_predictions(
            fold.val_rows,
            baseline_predictions,
            seasonal_scale=seasonal_scale,
            lower_quantile=config.lower_quantile,
            upper_quantile=config.upper_quantile,
        )

        model = LightGBMDemandForecaster(config).fit(fold.train_rows)
        model_predictions = model.predict_rows(fold.val_rows)
        model_metrics = _metrics_for_predictions(
            fold.val_rows,
            model_predictions,
            seasonal_scale=seasonal_scale,
            lower_quantile=config.lower_quantile,
            upper_quantile=config.upper_quantile,
        )
        fold_metrics.append(
            FoldModelMetrics(
                fold_index=fold.fold_index,
                seasonal_naive=baseline_metrics,
                lightgbm=model_metrics,
            )
        )

    pre_golden_rows = collect_pre_golden_rows(bundle)
    golden_scale = compute_seasonal_scale(pre_golden_rows)
    golden_rows = bundle.golden_holdout_rows

    baseline_golden_model = SeasonalNaiveForecaster(
        lower_quantile=config.lower_quantile,
        upper_quantile=config.upper_quantile,
    ).fit(pre_golden_rows)
    baseline_golden_predictions = baseline_golden_model.predict_rows(golden_rows)
    baseline_golden_metrics = _metrics_for_predictions(
        golden_rows,
        baseline_golden_predictions,
        seasonal_scale=golden_scale,
        lower_quantile=config.lower_quantile,
        upper_quantile=config.upper_quantile,
    )

    lgbm_golden_model = LightGBMDemandForecaster(config).fit(pre_golden_rows)
    lgbm_golden_predictions = lgbm_golden_model.predict_rows(golden_rows)
    lgbm_golden_metrics = _metrics_for_predictions(
        golden_rows,
        lgbm_golden_predictions,
        seasonal_scale=golden_scale,
        lower_quantile=config.lower_quantile,
        upper_quantile=config.upper_quantile,
    )

    naive_wape = baseline_golden_metrics.wape
    lgbm_wape = lgbm_golden_metrics.wape
    if naive_wape == 0.0:
        wape_improvement_pct = 0.0
        beats_baseline = False
        meets_target = False
        decision_reason = (
            "Not promoted: seasonal-naive golden-holdout WAPE is 0.0, so no positive "
            "relative WAPE improvement can be demonstrated."
        )
    else:
        wape_improvement_pct = (naive_wape - lgbm_wape) / naive_wape * 100.0
        beats_baseline = lgbm_wape < naive_wape
        meets_target = wape_improvement_pct >= 15.0
        if beats_baseline and meets_target:
            decision_reason = (
                f"Promoted: LightGBM reduced golden-holdout WAPE by "
                f"{wape_improvement_pct:.2f}% vs seasonal-naive, meeting the >= 15% target."
            )
        elif not beats_baseline:
            decision_reason = (
                f"Not promoted: LightGBM golden-holdout WAPE ({lgbm_wape:.6f}) did not beat "
                f"seasonal-naive ({naive_wape:.6f}); improvement "
                f"{wape_improvement_pct:.2f}%."
            )
        else:
            decision_reason = (
                f"Not promoted: LightGBM beat seasonal-naive golden-holdout WAPE by "
                f"{wape_improvement_pct:.2f}%, below the required >= 15% target."
            )

    promoted = beats_baseline and meets_target
    return ModelComparisonReport(
        feature_version=bundle.feature_version,
        data_hash=bundle.data_hash,
        golden_hash=bundle.golden_hash,
        simulator_config_version=bundle.split_config.simulator_config_version,
        simulator_config_hash=bundle.split_config.simulator_config_hash,
        random_seed=config.random_seed,
        fold_metrics=tuple(fold_metrics),
        seasonal_naive_golden=baseline_golden_metrics,
        lightgbm_golden=lgbm_golden_metrics,
        wape_improvement_pct=wape_improvement_pct,
        beats_baseline=beats_baseline,
        meets_15pct_wape_target=meets_target,
        promoted=promoted,
        decision_reason=decision_reason,
    )
