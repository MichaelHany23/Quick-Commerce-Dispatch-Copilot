"""Unit tests for deterministic demand forecast metrics and report contracts."""

from __future__ import annotations

import math

import pytest
from dispatchiq_core.errors import DomainValidationError
from dispatchiq_forecasting.metrics import (
    FoldModelMetrics,
    ForecastMetrics,
    ModelComparisonReport,
    compute_forecast_metrics,
    interval_coverage,
    mae,
    mase,
    pinball_loss,
    wape,
)


def test_wape_mae_and_mase_match_hand_calculated_values() -> None:
    actuals = [10.0, 20.0, 0.0]
    predictions = [8.0, 25.0, 0.0]

    # Absolute errors: 2 + 5 + 0 = 7; sum(|y|) = 30.
    assert wape(actuals, predictions) == pytest.approx(7.0 / 30.0)
    assert mae(actuals, predictions) == pytest.approx(7.0 / 3.0)

    # MAE = 7/3; with seasonal scale 3.5, MASE = (7/3) / 3.5 = 2/3.
    assert mase(actuals, predictions, seasonal_scale=3.5) == pytest.approx(2.0 / 3.0)


def test_wape_zero_denominator_is_explicit_and_never_nan_or_inf() -> None:
    assert wape([0.0, 0.0], [0.0, 0.0]) == 0.0
    with pytest.raises(DomainValidationError):
        wape([0.0, 0.0], [0.0, 1.0])


def test_interval_coverage_and_pinball_loss_match_hand_calculated_values() -> None:
    actuals = [1.0, 5.0, 10.0, 0.0]
    lower = [0.0, 4.0, 11.0, 0.0]
    upper = [2.0, 6.0, 12.0, 1.0]
    assert interval_coverage(actuals, lower, upper) == pytest.approx(0.75)

    # Quantile 0.1: (10, 8) -> 0.1*2 = 0.2; (4, 5) -> 0.9*1 = 0.9; mean = 0.55.
    assert pinball_loss([10.0, 4.0], [8.0, 5.0], quantile=0.1) == pytest.approx(0.55)
    # Quantile 0.9: (10, 8) -> 0.9*2 = 1.8; (4, 5) -> 0.1*1 = 0.1; mean = 0.95.
    assert pinball_loss([10.0, 4.0], [8.0, 5.0], quantile=0.9) == pytest.approx(0.95)


def test_metrics_reject_mismatched_lengths_non_finite_and_bad_scales() -> None:
    with pytest.raises(DomainValidationError):
        wape([1.0, 2.0], [1.0])
    with pytest.raises(DomainValidationError):
        mae([1.0, 2.0], [1.0])
    with pytest.raises(DomainValidationError):
        mae([1.0, math.nan], [1.0, 2.0])
    with pytest.raises(DomainValidationError):
        wape([1.0, 2.0], [1.0, math.inf])
    with pytest.raises(DomainValidationError):
        interval_coverage([1.0, 2.0], [0.0, 3.0], [2.0, 2.0])
    with pytest.raises(DomainValidationError):
        pinball_loss([1.0, 2.0], [1.0, 2.0], quantile=0.0)
    with pytest.raises(DomainValidationError):
        pinball_loss([1.0, 2.0], [1.0, 2.0], quantile=1.0)
    with pytest.raises(DomainValidationError):
        pinball_loss([1.0, 2.0], [1.0, 2.0], quantile=math.nan)

    for bad_scale in (0.0, -1.0, math.nan, math.inf):
        with pytest.raises(DomainValidationError):
            mase([1.0, 2.0], [1.0, 2.0], seasonal_scale=bad_scale)

    with pytest.raises(DomainValidationError):
        mae([], [])


def test_compute_forecast_metrics_aggregates_expected_fields() -> None:
    metrics = compute_forecast_metrics(
        [10.0, 20.0, 0.0],
        [8.0, 25.0, 0.0],
        [5.0, 15.0, 0.0],
        [9.0, 30.0, 1.0],
        seasonal_scale=5.0,
        lower_quantile=0.1,
        upper_quantile=0.9,
    )
    assert metrics.sample_count == 3
    assert metrics.wape == pytest.approx(7.0 / 30.0)
    assert metrics.mae == pytest.approx(7.0 / 3.0)
    assert metrics.mase == pytest.approx((7.0 / 3.0) / 5.0)
    assert metrics.interval_coverage == pytest.approx(2.0 / 3.0)
    assert metrics.lower_pinball_loss == pytest.approx(
        pinball_loss([10.0, 20.0, 0.0], [5.0, 15.0, 0.0], quantile=0.1)
    )
    assert metrics.upper_pinball_loss == pytest.approx(
        pinball_loss([10.0, 20.0, 0.0], [9.0, 30.0, 1.0], quantile=0.9)
    )
    assert metrics.pinball_loss == pytest.approx(
        (metrics.lower_pinball_loss + metrics.upper_pinball_loss) / 2.0
    )


def test_report_contract_rejects_inconsistent_promotion_flags() -> None:
    metrics = ForecastMetrics(
        sample_count=2,
        wape=0.2,
        mase=1.0,
        mae=1.0,
        interval_coverage=0.5,
        pinball_loss=0.5,
        lower_pinball_loss=0.4,
        upper_pinball_loss=0.6,
    )
    fold = FoldModelMetrics(fold_index=0, seasonal_naive=metrics, lightgbm=metrics)
    with pytest.raises(DomainValidationError):
        ModelComparisonReport(
            feature_version=1,
            data_hash="a" * 64,
            golden_hash="b" * 64,
            simulator_config_version=1,
            simulator_config_hash="c" * 64,
            random_seed=42,
            fold_metrics=(fold,),
            seasonal_naive_golden=metrics,
            lightgbm_golden=metrics,
            wape_improvement_pct=20.0,
            beats_baseline=True,
            meets_15pct_wape_target=True,
            promoted=False,
            decision_reason="Inconsistent but still invalid?",
        )
    with pytest.raises(DomainValidationError):
        ModelComparisonReport(
            feature_version=1,
            data_hash="a" * 64,
            golden_hash="b" * 64,
            simulator_config_version=1,
            simulator_config_hash="c" * 64,
            random_seed=42,
            fold_metrics=(fold,),
            seasonal_naive_golden=metrics,
            lightgbm_golden=metrics,
            wape_improvement_pct=5.0,
            beats_baseline=False,
            meets_15pct_wape_target=True,
            promoted=False,
            decision_reason="Cannot meet target without beating baseline.",
        )
    with pytest.raises(DomainValidationError):
        ModelComparisonReport(
            feature_version=1,
            data_hash="a" * 64,
            golden_hash="b" * 64,
            simulator_config_version=1,
            simulator_config_hash="c" * 64,
            random_seed=42,
            fold_metrics=(fold,),
            seasonal_naive_golden=metrics,
            lightgbm_golden=metrics,
            wape_improvement_pct=5.0,
            beats_baseline=True,
            meets_15pct_wape_target=False,
            promoted=True,
            decision_reason="Cannot promote without meeting target.",
        )
