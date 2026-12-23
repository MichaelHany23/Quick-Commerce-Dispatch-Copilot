"""Tests for M02 seasonal-naive baseline, LightGBM model, and evaluation gate."""

from __future__ import annotations

import math
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import pytest
from dispatchiq_core.errors import DomainValidationError
from dispatchiq_core.geo import H3_RESOLUTION, point_to_h3
from dispatchiq_forecasting.baselines import (
    DemandForecast,
    SeasonalNaiveForecaster,
    seasonal_naive_point_forecast,
)
from dispatchiq_forecasting.dataset import (
    DatasetRow,
    ForecastDatasetBundle,
    SplitConfig,
    build_rolling_origin_dataset,
)
from dispatchiq_forecasting.features import (
    BUCKET_DELTA,
    FEATURE_SCHEMA_VERSION,
    DemandFeatureRow,
    ZoneBucketObservation,
    build_feature_row,
)
from dispatchiq_forecasting.lgbm import (
    FEATURE_NAMES,
    LightGBMConfig,
    LightGBMDemandForecaster,
    collect_pre_golden_rows,
    encode_feature_matrix,
    evaluate_demand_models,
)

ZONE_A = point_to_h3(30.0444, 31.2357, resolution=H3_RESOLUTION)
ZONE_B = point_to_h3(30.0626, 31.2497, resolution=H3_RESOLUTION)
SIM_HASH = "a" * 64


def _default_split_config() -> SplitConfig:
    return SplitConfig(
        min_train_buckets=64,
        val_window_buckets=32,
        golden_holdout_buckets=32,
        step_buckets=32,
        simulator_config_version=1,
        simulator_config_hash=SIM_HASH,
        num_rolling_folds=4,
        horizons_minutes=(15, 60, 120, 240),
    )


def _synthetic_observations(
    num_buckets: int, *, noisy: bool = False
) -> tuple[ZoneBucketObservation, ...]:
    start_utc = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
    observations: list[ZoneBucketObservation] = []
    for step in range(num_buckets):
        bucket_start = start_utc + step * BUCKET_DELTA
        cairo_minutes = (step * 15 + 120) % 1440
        cairo_hour = cairo_minutes / 60.0
        day_variation = 1.5 if (step // 96) % 2 == 0 else 0.5
        for zone_index, zone_id in enumerate((ZONE_A, ZONE_B)):
            smooth = (
                4.0
                + 3.5 * math.sin(2.0 * math.pi * (cairo_hour - 7.0) / 24.0)
                + 2.0 * math.cos(2.0 * math.pi * (cairo_hour - 19.0) / 12.0)
                + day_variation
                + 1.5 * zone_index
            )
            if noisy:
                pseudo_noise = (((step * 37 + zone_index * 53) % 19) - 9) * 1.7
                smooth += pseudo_noise
            order_count = max(0, int(round(smooth)))
            observations.append(
                ZoneBucketObservation(
                    zone_id=zone_id,
                    h3_resolution=H3_RESOLUTION,
                    bucket_start=bucket_start,
                    order_count=order_count,
                    total_weight_g=order_count * 1000,
                    is_observed=True,
                )
            )
    return tuple(observations)


def _learnable_bundle() -> ForecastDatasetBundle:
    # Required: 64 + 3*32 + 32 + 32 = 224 buckets; provide 3 days = 288 buckets.
    return build_rolling_origin_dataset(
        _synthetic_observations(288),
        config=_default_split_config(),
    )


def _noisy_bundle() -> ForecastDatasetBundle:
    return build_rolling_origin_dataset(
        _synthetic_observations(288, noisy=True),
        config=_default_split_config(),
    )


def _zero_train_then_spike_bundle() -> ForecastDatasetBundle:
    # Exactly 224 buckets so golden_start is bucket index 192.
    start_utc = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
    observations: list[ZoneBucketObservation] = []
    for step in range(224):
        bucket_start = start_utc + step * BUCKET_DELTA
        order_count = 0 if step < 192 else 12
        for zone_id in (ZONE_A, ZONE_B):
            observations.append(
                ZoneBucketObservation(
                    zone_id=zone_id,
                    h3_resolution=H3_RESOLUTION,
                    bucket_start=bucket_start,
                    order_count=order_count,
                    total_weight_g=order_count * 1000,
                    is_observed=True,
                )
            )
    return build_rolling_origin_dataset(tuple(observations), config=_default_split_config())


def _small_config(**overrides: Any) -> LightGBMConfig:
    values: dict[str, Any] = {
        "random_seed": 7,
        "n_estimators": 40,
        "learning_rate": 0.1,
        "num_leaves": 15,
        "min_child_samples": 2,
        "n_jobs": 1,
        "lower_quantile": 0.1,
        "upper_quantile": 0.9,
    }
    values.update(overrides)
    return LightGBMConfig(**values)


def _make_feature(**overrides: Any) -> DemandFeatureRow:
    as_of = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)
    defaults: dict[str, Any] = {
        "feature_version": FEATURE_SCHEMA_VERSION,
        "zone_id": ZONE_A,
        "h3_resolution": H3_RESOLUTION,
        "as_of": as_of,
        "target_bucket_start": as_of,
        "horizon_minutes": 15,
        "cairo_hour": 14,
        "cairo_minute": 0,
        "cairo_day_of_week": 6,
        "is_friday": False,
        "hour_sin": 0.0,
        "hour_cos": 1.0,
        "is_new_zone": False,
        "missing_lag_count": 4,
        "lag_1_bucket": None,
        "lag_4_buckets": None,
        "lag_96_buckets": None,
        "lag_672_buckets": None,
        "rolling_mean_4": None,
        "rolling_mean_16": None,
        "rolling_observed_count_16": 0,
        "is_ramadan": None,
        "weather_factor": None,
    }
    defaults.update(overrides)
    defaults["missing_lag_count"] = sum(
        1
        for field_name in (
            "lag_1_bucket",
            "lag_4_buckets",
            "lag_96_buckets",
            "lag_672_buckets",
        )
        if defaults[field_name] is None
    )
    return DemandFeatureRow(**defaults)


def _make_dataset_row(features: DemandFeatureRow, label: int) -> DatasetRow:
    return DatasetRow(
        features=features,
        label_bucket_start=features.target_bucket_start,
        label_order_count=label,
    )


def test_seasonal_naive_uses_exact_lag_fallback_order_and_new_zone_default() -> None:
    full = _make_feature(
        lag_672_buckets=17,
        lag_96_buckets=11,
        rolling_mean_16=9.0,
        rolling_mean_4=8.0,
        lag_1_bucket=7,
        rolling_observed_count_16=1,
    )
    assert seasonal_naive_point_forecast(full) == 17.0

    without_672 = _make_feature(
        lag_96_buckets=11,
        rolling_mean_16=9.0,
        rolling_mean_4=8.0,
        lag_1_bucket=7,
        rolling_observed_count_16=1,
    )
    assert seasonal_naive_point_forecast(without_672) == 11.0

    without_seasonal = _make_feature(
        rolling_mean_16=9.0,
        rolling_mean_4=8.0,
        lag_1_bucket=7,
        rolling_observed_count_16=1,
    )
    assert seasonal_naive_point_forecast(without_seasonal) == 9.0

    without_mean16 = _make_feature(rolling_mean_4=8.0, lag_1_bucket=7)
    assert seasonal_naive_point_forecast(without_mean16) == 8.0

    only_lag1 = _make_feature(lag_1_bucket=7)
    assert seasonal_naive_point_forecast(only_lag1) == 7.0

    all_missing = _make_feature()
    assert seasonal_naive_point_forecast(all_missing) == 0.0

    new_zone = _make_feature(is_new_zone=True)
    assert seasonal_naive_point_forecast(new_zone) == 0.0


def test_seasonal_naive_intervals_calibrate_only_on_training_residuals() -> None:
    training_rows = tuple(
        _make_dataset_row(_make_feature(lag_672_buckets=5), label) for label in (3, 5, 7, 9)
    )
    forecaster = SeasonalNaiveForecaster(lower_quantile=0.1, upper_quantile=0.9).fit(training_rows)
    assert forecaster.is_fitted is True

    prediction = forecaster.predict_features(_make_feature(lag_672_buckets=5))
    assert isinstance(prediction, DemandForecast)
    assert prediction.yhat == pytest.approx(5.0)
    assert prediction.yhat_lower == pytest.approx(5.0 + forecaster.residual_lower)
    assert prediction.yhat_upper == pytest.approx(5.0 + forecaster.residual_upper)
    assert 0.0 <= prediction.yhat_lower <= prediction.yhat <= prediction.yhat_upper

    new_zone_prediction = forecaster.predict_features(_make_feature(is_new_zone=True))
    assert new_zone_prediction.yhat == 0.0
    assert 0.0 <= new_zone_prediction.yhat_lower <= 0.0 <= new_zone_prediction.yhat_upper

    # Fitting twice on the same training rows is exactly deterministic.
    second = SeasonalNaiveForecaster(lower_quantile=0.1, upper_quantile=0.9).fit(training_rows)
    assert second.predict_features(_make_feature(lag_672_buckets=5)) == prediction


def test_feature_encoding_preserves_none_lags_and_context_as_nan_not_zero() -> None:
    features = build_feature_row(
        (),
        zone_id=ZONE_A,
        as_of=datetime(2026, 12, 13, 12, 0, tzinfo=UTC),
        horizon_minutes=15,
    )
    assert features.is_new_zone is True
    matrix = encode_feature_matrix((features,))
    assert matrix.shape == (1, len(FEATURE_NAMES))

    for name in (
        "lag_1_bucket",
        "lag_4_buckets",
        "lag_96_buckets",
        "lag_672_buckets",
        "rolling_mean_4",
        "rolling_mean_16",
        "is_ramadan",
        "weather_factor",
    ):
        value = matrix[0, FEATURE_NAMES.index(name)]
        assert math.isnan(value), f"{name} was coerced to {value} instead of NaN"

    # Present numeric values remain finite where expected.
    assert matrix[0, FEATURE_NAMES.index("cairo_day_of_week")] == 6.0  # Sunday in Cairo
    assert matrix[0, FEATURE_NAMES.index("horizon_minutes")] == 15.0
    assert matrix[0, FEATURE_NAMES.index("is_new_zone")] == 1.0


def test_lightgbm_config_validation_enforces_deterministic_cpu_settings() -> None:
    with pytest.raises(DomainValidationError):
        LightGBMConfig(n_jobs=2)
    with pytest.raises(DomainValidationError):
        LightGBMConfig(n_estimators=0)
    with pytest.raises(DomainValidationError):
        LightGBMConfig(learning_rate=0.0)
    with pytest.raises(DomainValidationError):
        LightGBMConfig(num_leaves=1)
    with pytest.raises(DomainValidationError):
        LightGBMConfig(random_seed=-1)
    with pytest.raises(DomainValidationError):
        LightGBMConfig(lower_quantile=0.9, upper_quantile=0.1)


def test_evaluate_demand_models_is_deterministic_and_intervals_are_ordered() -> None:
    bundle = _learnable_bundle()
    config = _small_config(random_seed=123)

    first_report = evaluate_demand_models(bundle, config=config)
    second_report = evaluate_demand_models(bundle, config=config)
    assert first_report == second_report

    assert len(first_report.fold_metrics) == 4
    assert first_report.random_seed == 123
    assert first_report.feature_version == bundle.feature_version
    assert first_report.data_hash == bundle.data_hash
    assert first_report.golden_hash == bundle.golden_hash
    assert first_report.simulator_config_version == 1
    assert first_report.simulator_config_hash == SIM_HASH

    pre_golden_rows = collect_pre_golden_rows(bundle)
    assert pre_golden_rows
    assert all(row.label_bucket_start < bundle.golden_start_utc for row in pre_golden_rows)
    assert all(row.features.as_of < bundle.golden_start_utc for row in pre_golden_rows)

    golden_lgbm = LightGBMDemandForecaster(config).fit(pre_golden_rows)
    golden_predictions = golden_lgbm.predict_rows(bundle.golden_holdout_rows)
    golden_baseline = SeasonalNaiveForecaster(
        lower_quantile=config.lower_quantile,
        upper_quantile=config.upper_quantile,
    ).fit(pre_golden_rows)
    golden_baseline_predictions = golden_baseline.predict_rows(bundle.golden_holdout_rows)
    assert len(golden_predictions) == len(bundle.golden_holdout_rows)
    for prediction in (*golden_predictions, *golden_baseline_predictions):
        assert 0.0 <= prediction.yhat_lower <= prediction.yhat <= prediction.yhat_upper

    for fold in bundle.folds:
        fold_lgbm = LightGBMDemandForecaster(config).fit(fold.train_rows)
        fold_baseline = SeasonalNaiveForecaster().fit(fold.train_rows)
        for prediction in fold_lgbm.predict_rows(fold.val_rows):
            assert 0.0 <= prediction.yhat_lower <= prediction.yhat <= prediction.yhat_upper
        for prediction in fold_baseline.predict_rows(fold.val_rows):
            assert 0.0 <= prediction.yhat_lower <= prediction.yhat <= prediction.yhat_upper

    # Encoding after fit uses the deterministic learned zone mapping and keeps NaN lags.
    encoded = golden_lgbm.encode_features(bundle.golden_holdout_rows)
    assert encoded.shape == (len(bundle.golden_holdout_rows), len(FEATURE_NAMES))


def test_promotion_gate_is_honest_and_lightgbm_beats_baseline_on_learnable_data() -> None:
    bundle = _learnable_bundle()
    report = evaluate_demand_models(bundle, config=_small_config(random_seed=31))

    naive_wape = report.seasonal_naive_golden.wape
    lgbm_wape = report.lightgbm_golden.wape
    assert naive_wape > 0.0
    expected_improvement = (naive_wape - lgbm_wape) / naive_wape * 100.0

    assert report.wape_improvement_pct == pytest.approx(expected_improvement)
    assert report.beats_baseline is (lgbm_wape < naive_wape)
    assert report.meets_15pct_wape_target is (expected_improvement >= 15.0)
    assert report.promoted is (report.beats_baseline and report.meets_15pct_wape_target)
    assert report.meets_15pct_wape_target is True
    assert report.promoted is True
    assert "Promoted" in report.decision_reason


def test_failing_zero_baseline_and_noisy_weak_model_complete_without_promotion() -> None:
    zero_bundle = _zero_train_then_spike_bundle()
    zero_report = evaluate_demand_models(
        zero_bundle,
        config=_small_config(random_seed=5, n_estimators=5),
    )
    assert zero_report.seasonal_naive_golden.wape == pytest.approx(1.0)
    assert zero_report.lightgbm_golden.wape == pytest.approx(1.0)
    assert zero_report.beats_baseline is False
    assert zero_report.meets_15pct_wape_target is False
    assert zero_report.promoted is False
    assert "Not promoted" in zero_report.decision_reason
    assert len(zero_report.fold_metrics) == 4

    noisy_bundle = _noisy_bundle()
    weak_report = evaluate_demand_models(
        noisy_bundle,
        config=_small_config(
            random_seed=5,
            n_estimators=1,
            learning_rate=1e-6,
            num_leaves=2,
            min_child_samples=1,
        ),
    )
    assert weak_report.promoted is False
    assert "Not promoted" in weak_report.decision_reason
    assert weak_report.beats_baseline is False
    assert len(weak_report.fold_metrics) == 4


def test_mutating_golden_labels_changes_only_golden_metrics_not_predictions() -> None:
    bundle = _learnable_bundle()
    config = _small_config(random_seed=9)
    pre_golden_rows = collect_pre_golden_rows(bundle)

    baseline = SeasonalNaiveForecaster().fit(pre_golden_rows)
    model = LightGBMDemandForecaster(config).fit(pre_golden_rows)
    original_predictions = model.predict_rows(bundle.golden_holdout_rows)
    original_baseline_predictions = baseline.predict_rows(bundle.golden_holdout_rows)

    mutated_golden_rows = tuple(
        replace(row, label_order_count=row.label_order_count + 7)
        for row in bundle.golden_holdout_rows
    )
    mutated_bundle = replace(
        bundle,
        golden_holdout_rows=mutated_golden_rows,
        golden_hash="f" * 64,
    )

    # Same features -> identical model predictions; only labels changed.
    assert model.predict_rows(mutated_golden_rows) == original_predictions
    assert baseline.predict_rows(mutated_golden_rows) == original_baseline_predictions

    original_report = evaluate_demand_models(bundle, config=config)
    mutated_report = evaluate_demand_models(mutated_bundle, config=config)

    assert original_report.fold_metrics == mutated_report.fold_metrics
    assert original_report.data_hash == mutated_report.data_hash
    assert original_report.golden_hash != mutated_report.golden_hash
    assert original_report.seasonal_naive_golden != mutated_report.seasonal_naive_golden
    assert original_report.lightgbm_golden != mutated_report.lightgbm_golden

    # Golden rows themselves are never part of the pre-golden training set.
    golden_keys = {
        (
            row.features.zone_id,
            row.features.as_of,
            row.features.target_bucket_start,
            row.features.horizon_minutes,
        )
        for row in bundle.golden_holdout_rows
    }
    pre_golden_keys = {
        (
            row.features.zone_id,
            row.features.as_of,
            row.features.target_bucket_start,
            row.features.horizon_minutes,
        )
        for row in pre_golden_rows
    }
    assert golden_keys.isdisjoint(pre_golden_keys)
