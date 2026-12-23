"""Tests for M03 travel-time correction and calibrated late-risk models."""

from __future__ import annotations

import math
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone

import h3  # type: ignore[import-untyped]
import numpy as np
import pytest
from dispatchiq_core.errors import DomainValidationError
from dispatchiq_core.geo import H3_RESOLUTION, point_to_h3
from dispatchiq_core.models import FreshnessStatus
from dispatchiq_forecasting.travel_time_risk import (
    DECISION_FEATURE_NAMES,
    THRESHOLD_GRID,
    CalibrationSummary,
    DecisionTimeLegFeatures,
    LateRiskModel,
    LateRiskPrediction,
    TravelTimeCorrectionModel,
    TravelTimeCorrectionPrediction,
    TravelTimeSample,
    encode_decision_time_features,
    predict_late_risk_safe,
    predict_travel_time_safe,
)

ZONE_A = point_to_h3(30.0444, 31.2357, resolution=H3_RESOLUTION)
ZONE_B = point_to_h3(30.0626, 31.2497, resolution=H3_RESOLUTION)
ZONE_C = point_to_h3(30.0210, 31.2640, resolution=H3_RESOLUTION)
# A valid H3 cell at a different resolution must be rejected by zone validation.
WRONG_RESOLUTION_ZONE = h3.latlng_to_cell(30.0444, 31.2357, H3_RESOLUTION - 1)
ZONE_PAIRS: tuple[tuple[str, str], ...] = (
    (ZONE_A, ZONE_B),
    (ZONE_B, ZONE_C),
    (ZONE_C, ZONE_A),
    (ZONE_A, ZONE_C),
)
START_UTC = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)


def _decide_time_features(**overrides: object) -> DecisionTimeLegFeatures:
    defaults: dict[str, object] = {
        "decision_time": datetime(2026, 12, 13, 12, 0, tzinfo=UTC),
        "origin_zone_id": ZONE_A,
        "dest_zone_id": ZONE_B,
        "base_travel_time_s": 600,
        "promised_slack_s": 60,
        "order_weight_g": 1200,
        "rider_active_orders": 1,
        "cairo_hour": 14,
        "cairo_day_of_week": 6,
        "is_friday": False,
        "weather_factor": 0.0,
    }
    defaults.update(overrides)
    return DecisionTimeLegFeatures(**defaults)  # type: ignore[arg-type]


def _synthetic_samples() -> tuple[TravelTimeSample, ...]:
    """Deterministic 320-leg fixture with decision-time-driven residual and lateness."""
    samples: list[TravelTimeSample] = []
    for index in range(320):
        decision_time = START_UTC + timedelta(minutes=12 * index)
        origin, dest = ZONE_PAIRS[index % len(ZONE_PAIRS)]
        base = 420 + (index % 6) * 90
        slack = -60 + ((index * 7) % 11) * 45
        hour = (index * 3) % 24
        day_of_week = (index // 24) % 7
        is_friday = day_of_week == 4
        if index % 11 == 0:
            weather: float | None = 1.0
        elif index % 5 == 0:
            weather = 0.45
        elif index % 17 == 0:
            weather = None
        else:
            weather = 0.0

        features = DecisionTimeLegFeatures(
            decision_time=decision_time,
            origin_zone_id=origin,
            dest_zone_id=dest,
            base_travel_time_s=base,
            promised_slack_s=slack,
            order_weight_g=700 + (index % 7) * 150,
            rider_active_orders=index % 4,
            cairo_hour=hour,
            cairo_day_of_week=day_of_week,
            is_friday=is_friday,
            weather_factor=weather,
        )
        early_peak = math.exp(-(((hour - 8.0) / 2.0) ** 2))
        evening_peak = math.exp(-(((hour - 18.0) / 2.0) ** 2))
        residual_signal = (
            10.0
            + 110.0 * (early_peak + evening_peak)
            + 35.0 * (0.0 if weather is None else weather)
            + (70.0 if is_friday else 0.0)
            + 0.05 * (base - 420)
        )
        noise = (((index * 53 + 17) % 41) - 20) * 3.0
        residual_s = int(round(residual_signal + noise))
        actual = max(0, base + residual_s)
        samples.append(
            TravelTimeSample(
                features=features,
                actual_travel_time_s=actual,
                was_late=actual > base + slack,
            )
        )
    return tuple(samples)


def _splits() -> tuple[
    tuple[TravelTimeSample, ...],
    tuple[TravelTimeSample, ...],
    tuple[TravelTimeSample, ...],
]:
    samples = _synthetic_samples()
    return samples[:200], samples[200:260], samples[260:]


def _travel_model(random_seed: int = 17) -> TravelTimeCorrectionModel:
    return TravelTimeCorrectionModel(
        random_seed=random_seed,
        n_estimators=40,
        learning_rate=0.1,
        num_leaves=15,
        min_child_samples=5,
        n_jobs=1,
    )


def _late_risk_model(
    *,
    random_seed: int = 17,
    false_negative_cost: float = 5.0,
    false_positive_cost: float = 1.0,
) -> LateRiskModel:
    return LateRiskModel(
        random_seed=random_seed,
        n_estimators=40,
        learning_rate=0.1,
        num_leaves=15,
        min_child_samples=5,
        n_jobs=1,
        false_negative_cost=false_negative_cost,
        false_positive_cost=false_positive_cost,
        calibration_bins=10,
    )


def test_decision_time_features_validate_zones_datetimes_and_ranges() -> None:
    valid = _decide_time_features()
    assert valid.decision_time == datetime(2026, 12, 13, 12, 0, tzinfo=UTC)

    # Aware non-UTC datetimes are normalized to UTC.
    plus_two = timezone(timedelta(hours=2))
    normalized = _decide_time_features(decision_time=datetime(2026, 12, 13, 14, 0, tzinfo=plus_two))
    assert normalized.decision_time == datetime(2026, 12, 13, 12, 0, tzinfo=UTC)
    assert normalized.decision_time.tzinfo == UTC

    invalid_overrides: tuple[dict[str, object], ...] = (
        {"decision_time": datetime(2026, 12, 13, 12, 0)},
        {"origin_zone_id": "not-an-h3-cell"},
        {"dest_zone_id": ""},
        {"dest_zone_id": WRONG_RESOLUTION_ZONE},
        {"base_travel_time_s": -1},
        {"order_weight_g": 0},
        {"rider_active_orders": -1},
        {"cairo_hour": 24},
        {"cairo_day_of_week": 7},
        {"is_friday": True},
        {"weather_factor": -0.1},
        {"weather_factor": math.nan},
        {"weather_factor": math.inf},
    )
    for overrides in invalid_overrides:
        with pytest.raises(DomainValidationError):
            _decide_time_features(**overrides)

    # Friday must match day 4 and be accepted when consistent.
    friday = _decide_time_features(cairo_day_of_week=4, is_friday=True)
    assert friday.is_friday is True

    with pytest.raises(DomainValidationError):
        TravelTimeSample(features=valid, actual_travel_time_s=-1, was_late=False)
    with pytest.raises(DomainValidationError):
        TravelTimeSample(
            features=valid,
            actual_travel_time_s=1,
            was_late=1,  # type: ignore[arg-type]
        )


def test_encode_decision_time_features_preserves_missing_weather_as_nan() -> None:
    missing = _decide_time_features(weather_factor=None)
    matrix = encode_decision_time_features((missing,))
    assert matrix.shape == (1, len(DECISION_FEATURE_NAMES))
    weather_value = matrix[0, DECISION_FEATURE_NAMES.index("weather_factor")]
    assert math.isnan(weather_value)
    assert not math.isclose(weather_value, 0.0, abs_tol=1e-12)
    assert matrix[0, DECISION_FEATURE_NAMES.index("base_travel_time_s")] == 600.0
    assert matrix[0, DECISION_FEATURE_NAMES.index("cairo_day_of_week")] == 6.0
    assert matrix[0, DECISION_FEATURE_NAMES.index("is_friday")] == 0.0

    with pytest.raises(DomainValidationError):
        encode_decision_time_features("not-a-sequence")  # type: ignore[arg-type]
    with pytest.raises(DomainValidationError):
        encode_decision_time_features((object(),))  # type: ignore[arg-type]


def test_chronological_split_enforcement_rejects_overlapping_timestamps() -> None:
    train, cal, test = _splits()

    # Train and cal overlap when the last training timestamp is in cal.
    with pytest.raises(DomainValidationError):
        _late_risk_model().fit(train, (train[-1], *cal))
    with pytest.raises(DomainValidationError):
        _late_risk_model().fit((train[0], cal[0]), cal)

    model = _late_risk_model().fit(train, cal)
    # Evaluation rows must be strictly later than all calibration timestamps.
    with pytest.raises(DomainValidationError):
        model.evaluate((cal[-1], *test))
    with pytest.raises(DomainValidationError):
        model.evaluate(cal)
    with pytest.raises(DomainValidationError):
        _late_risk_model().fit_evaluate(train, cal, (cal[-1], *test))

    with pytest.raises(DomainValidationError):
        TravelTimeCorrectionModel().fit(())
    with pytest.raises(DomainValidationError):
        _late_risk_model().fit(cal, train)


def test_travel_time_correction_is_deterministic_ordered_and_fresh() -> None:
    train, _, test = _splits()

    first = _travel_model().fit(train)
    second = _travel_model().fit(train)
    assert first.is_fitted is True

    first_predictions = tuple(first.predict(row.features) for row in test)
    second_predictions = tuple(second.predict(row.features) for row in test)
    assert first_predictions == second_predictions

    p50_hits = 0
    p90_hits = 0
    for row, prediction in zip(test, first_predictions, strict=True):
        assert prediction.freshness_status == FreshnessStatus.FRESH
        assert prediction.fallback_reason is None
        assert prediction.base_travel_time_s == row.features.base_travel_time_s
        assert 0 <= prediction.corrected_p50_s <= prediction.corrected_p90_s
        if row.actual_travel_time_s <= prediction.corrected_p50_s:
            p50_hits += 1
        if row.actual_travel_time_s <= prediction.corrected_p90_s:
            p90_hits += 1

    p50_coverage = p50_hits / len(test)
    p90_coverage = p90_hits / len(test)
    assert p90_coverage >= p50_coverage
    assert p90_coverage > 0.5


def test_late_risk_probabilities_are_calibrated_and_metrics_are_accurate() -> None:
    train, cal, test = _splits()
    model = _late_risk_model(random_seed=23).fit(train, cal)
    assert model.is_fitted is True

    test_predictions = [model.predict(row.features) for row in test]
    for prediction in test_predictions:
        assert 0.0 <= prediction.raw_probability <= 1.0
        assert 0.0 <= prediction.calibrated_probability <= 1.0
        assert 0.0 <= prediction.threshold <= 1.0
        assert prediction.threshold == pytest.approx(model.chosen_threshold)
        assert prediction.is_high_risk is (
            prediction.calibrated_probability >= prediction.threshold
        )
        assert prediction.freshness_status == FreshnessStatus.FRESH
        assert prediction.fallback_reason is None

    summary = model.evaluate(test)
    assert 0.0 <= summary.brier_score <= 1.0
    assert 0.0 <= summary.ece <= 1.0
    assert 0.0 <= summary.chosen_threshold <= 1.0
    assert summary.chosen_threshold == pytest.approx(model.chosen_threshold)
    assert summary.false_negative_cost == pytest.approx(5.0)
    assert summary.false_positive_cost == pytest.approx(1.0)

    probabilities = np.asarray(
        [prediction.calibrated_probability for prediction in test_predictions],
        dtype=np.float64,
    )
    labels = np.asarray([1.0 if row.was_late else 0.0 for row in test], dtype=np.float64)
    expected_brier = float(np.mean((probabilities - labels) ** 2))
    assert summary.brier_score == pytest.approx(expected_brier)

    # Independently rebuild 10-bin reliability summary and ECE.
    bin_values: list[list[tuple[float, float]]] = [[] for _ in range(10)]
    for probability, label in zip(probabilities, labels, strict=True):
        bin_index = min(9, max(0, int(math.floor(float(probability) * 10.0))))
        bin_values[bin_index].append((float(probability), float(label)))
    expected_ece = 0.0
    expected_bins: list[tuple[float, float, int]] = []
    for values in bin_values:
        if not values:
            continue
        count = len(values)
        mean_pred = sum(item[0] for item in values) / count
        empirical_rate = sum(item[1] for item in values) / count
        expected_bins.append((mean_pred, empirical_rate, count))
        expected_ece += (count / len(test)) * abs(mean_pred - empirical_rate)

    assert summary.ece == pytest.approx(expected_ece)
    assert len(summary.reliability_bins) == len(expected_bins)
    assert sum(count for _, _, count in summary.reliability_bins) == len(test)
    for actual_bin, expected_bin in zip(summary.reliability_bins, expected_bins, strict=True):
        assert actual_bin[0] == pytest.approx(expected_bin[0])
        assert actual_bin[1] == pytest.approx(expected_bin[1])
        assert actual_bin[2] == expected_bin[2]

    predicted_positive = probabilities >= summary.chosen_threshold
    false_negatives = int(np.sum((labels == 1.0) & (~predicted_positive)))
    false_positives = int(np.sum((labels == 0.0) & predicted_positive))
    expected_cost = float(
        summary.false_negative_cost * false_negatives
        + summary.false_positive_cost * false_positives
    )
    assert summary.expected_cost_at_threshold == pytest.approx(expected_cost)

    repeated = _late_risk_model(random_seed=23).fit(train, cal).evaluate(test)
    assert repeated == summary
    assert tuple(model.predict(row.features) for row in test) == tuple(test_predictions)


def test_cost_threshold_shifts_lower_for_higher_false_negative_cost() -> None:
    train, cal, test = _splits()
    high_fn = _late_risk_model(
        random_seed=19, false_negative_cost=20.0, false_positive_cost=1.0
    ).fit(train, cal)
    high_fp = _late_risk_model(
        random_seed=19, false_negative_cost=1.0, false_positive_cost=20.0
    ).fit(train, cal)

    assert high_fn.chosen_threshold < high_fp.chosen_threshold
    assert high_fn.chosen_threshold in THRESHOLD_GRID
    assert high_fp.chosen_threshold in THRESHOLD_GRID

    # Each threshold should be cost-optimal (within the grid) on the cal split.
    cal_probabilities = np.asarray(
        [high_fn.predict(row.features).calibrated_probability for row in cal],
        dtype=np.float64,
    )
    cal_labels = np.asarray([1.0 if row.was_late else 0.0 for row in cal], dtype=np.float64)
    best_cost = math.inf
    for threshold in THRESHOLD_GRID:
        predicted_positive = cal_probabilities >= threshold
        cost = 20.0 * int(np.sum((cal_labels == 1.0) & (~predicted_positive))) + 1.0 * int(
            np.sum((cal_labels == 0.0) & predicted_positive)
        )
        best_cost = min(best_cost, cost)
    chosen_positive = cal_probabilities >= high_fn.chosen_threshold
    chosen_cost = 20.0 * int(np.sum((cal_labels == 1.0) & (~chosen_positive))) + 1.0 * int(
        np.sum((cal_labels == 0.0) & chosen_positive)
    )
    assert chosen_cost == pytest.approx(best_cost)

    # Summaries remain valid for both cost configurations.
    assert high_fn.evaluate(test).chosen_threshold == pytest.approx(high_fn.chosen_threshold)
    assert high_fp.evaluate(test).chosen_threshold == pytest.approx(high_fp.chosen_threshold)


def test_future_test_label_mutation_never_changes_predictions_or_threshold() -> None:
    train, cal, test = _splits()
    travel_model = _travel_model(random_seed=11).fit(train)
    risk_model = _late_risk_model(random_seed=11).fit(train, cal)

    original_travel = tuple(travel_model.predict(row.features) for row in test)
    original_risk = tuple(risk_model.predict(row.features) for row in test)
    original_summary = risk_model.evaluate(test)

    mutated_test = tuple(
        replace(
            row,
            actual_travel_time_s=row.actual_travel_time_s + 900,
            was_late=not row.was_late,
        )
        for row in test
    )
    assert mutated_test != test

    assert tuple(travel_model.predict(row.features) for row in mutated_test) == original_travel
    assert tuple(risk_model.predict(row.features) for row in mutated_test) == original_risk
    assert risk_model.chosen_threshold == pytest.approx(original_summary.chosen_threshold)
    mutated_summary = risk_model.evaluate(mutated_test)
    assert mutated_summary.chosen_threshold == pytest.approx(original_summary.chosen_threshold)


def test_safe_travel_time_fallback_on_missing_unfitted_and_corrupt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    features = _decide_time_features(base_travel_time_s=750, promised_slack_s=-30)

    missing = predict_travel_time_safe(None, features)
    assert missing.freshness_status == FreshnessStatus.BASELINE_FALLBACK
    assert missing.fallback_reason is not None and missing.fallback_reason.strip()
    assert missing.base_travel_time_s == 750
    assert missing.corrected_p50_s == 750
    assert missing.corrected_p90_s == 750

    unfitted = TravelTimeCorrectionModel()
    unfitted_prediction = predict_travel_time_safe(unfitted, features)
    assert unfitted_prediction.freshness_status == FreshnessStatus.BASELINE_FALLBACK
    assert unfitted_prediction.fallback_reason is not None
    assert unfitted_prediction.corrected_p50_s == 750
    assert unfitted_prediction.corrected_p90_s == 750

    train, _, _ = _splits()
    fitted = _travel_model().fit(train)
    fresh = fitted.predict(features)
    assert fresh.freshness_status == FreshnessStatus.FRESH
    assert fresh.fallback_reason is None

    def _corrupt_predict(_features: DecisionTimeLegFeatures) -> TravelTimeCorrectionPrediction:
        raise RuntimeError("corrupt booster payload")

    monkeypatch.setattr(fitted, "predict", _corrupt_predict)
    corrupt = fitted.predict_safe(features)
    assert corrupt.freshness_status == FreshnessStatus.BASELINE_FALLBACK
    assert corrupt.fallback_reason is not None
    assert "corrupt" in corrupt.fallback_reason
    assert corrupt.base_travel_time_s == 750
    assert corrupt.corrected_p50_s == 750
    assert corrupt.corrected_p90_s == 750

    # Module-level helper accepts an explicit None with the same contract.
    assert predict_travel_time_safe(None, features) == missing


def test_safe_late_risk_fallback_on_missing_unfitted_and_corrupt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    late_leg = _decide_time_features(promised_slack_s=0)
    on_time_leg = _decide_time_features(promised_slack_s=120)

    for model in (None, LateRiskModel()):
        late_prediction = predict_late_risk_safe(model, late_leg)
        assert late_prediction.freshness_status == FreshnessStatus.BASELINE_FALLBACK
        assert late_prediction.fallback_reason is not None
        assert late_prediction.raw_probability == 1.0
        assert late_prediction.calibrated_probability == 1.0
        assert late_prediction.is_high_risk is True

        safe_prediction = predict_late_risk_safe(model, on_time_leg)
        assert safe_prediction.freshness_status == FreshnessStatus.BASELINE_FALLBACK
        assert safe_prediction.fallback_reason is not None
        assert safe_prediction.raw_probability == 0.0
        assert safe_prediction.calibrated_probability == 0.0
        assert safe_prediction.is_high_risk is False

        # Negative slack is also late by rule.
        negative_slack = predict_late_risk_safe(model, _decide_time_features(promised_slack_s=-15))
        assert negative_slack.calibrated_probability == 1.0
        assert negative_slack.is_high_risk is True

    train, cal, _ = _splits()
    fitted = _late_risk_model().fit(train, cal)
    fresh = fitted.predict(on_time_leg)
    assert fresh.freshness_status == FreshnessStatus.FRESH
    assert fresh.fallback_reason is None

    def _corrupt_predict(_features: DecisionTimeLegFeatures) -> LateRiskPrediction:
        raise RuntimeError("corrupt classifier payload")

    monkeypatch.setattr(fitted, "predict", _corrupt_predict)
    corrupt_late = fitted.predict_safe(late_leg)
    assert corrupt_late.freshness_status == FreshnessStatus.BASELINE_FALLBACK
    assert corrupt_late.fallback_reason is not None
    assert "corrupt" in corrupt_late.fallback_reason
    assert corrupt_late.calibrated_probability == 1.0
    assert corrupt_late.is_high_risk is True

    corrupt_safe = predict_late_risk_safe(fitted, on_time_leg)
    assert corrupt_safe.freshness_status == FreshnessStatus.BASELINE_FALLBACK
    assert corrupt_safe.fallback_reason is not None
    assert corrupt_safe.calibrated_probability == 0.0
    assert corrupt_safe.is_high_risk is False


def test_prediction_and_model_contract_validation() -> None:
    with pytest.raises(DomainValidationError):
        TravelTimeCorrectionPrediction(
            base_travel_time_s=600,
            corrected_p50_s=700,
            corrected_p90_s=650,
            freshness_status=FreshnessStatus.FRESH,
        )
    with pytest.raises(DomainValidationError):
        TravelTimeCorrectionPrediction(
            base_travel_time_s=600,
            corrected_p50_s=650,
            corrected_p90_s=700,
            freshness_status=FreshnessStatus.BASELINE_FALLBACK,
            fallback_reason="model_missing",
        )
    with pytest.raises(DomainValidationError):
        TravelTimeCorrectionPrediction(
            base_travel_time_s=600,
            corrected_p50_s=600,
            corrected_p90_s=600,
            freshness_status=FreshnessStatus.FRESH,
            fallback_reason="must be absent when fresh",
        )
    with pytest.raises(DomainValidationError):
        LateRiskPrediction(
            raw_probability=0.2,
            calibrated_probability=0.2,
            is_high_risk=True,
            threshold=0.5,
            freshness_status=FreshnessStatus.FRESH,
        )
    with pytest.raises(DomainValidationError):
        LateRiskPrediction(
            raw_probability=0.2,
            calibrated_probability=1.2,
            is_high_risk=False,
            threshold=0.5,
            freshness_status=FreshnessStatus.FRESH,
        )
    with pytest.raises(DomainValidationError):
        CalibrationSummary(
            brier_score=0.2,
            ece=0.1,
            reliability_bins=((0.3, 0.4, 0),),
            chosen_threshold=0.5,
            expected_cost_at_threshold=1.0,
            false_negative_cost=5.0,
            false_positive_cost=1.0,
        )
    with pytest.raises(DomainValidationError):
        CalibrationSummary(
            brier_score=0.2,
            ece=0.1,
            reliability_bins=(),
            chosen_threshold=0.5,
            expected_cost_at_threshold=-1.0,
            false_negative_cost=5.0,
            false_positive_cost=1.0,
        )

    with pytest.raises(DomainValidationError):
        TravelTimeCorrectionModel(n_jobs=2)
    with pytest.raises(DomainValidationError):
        LateRiskModel(n_estimators=0)
    with pytest.raises(DomainValidationError):
        LateRiskModel(false_negative_cost=0.0)
    with pytest.raises(DomainValidationError):
        LateRiskModel(false_positive_cost=0.0)
    with pytest.raises(DomainValidationError):
        LateRiskModel(calibration_bins=0)
    with pytest.raises(DomainValidationError):
        TravelTimeCorrectionModel().predict(_decide_time_features())
    with pytest.raises(DomainValidationError):
        LateRiskModel().predict(_decide_time_features())
    with pytest.raises(DomainValidationError):
        LateRiskModel().evaluate(_splits()[2])
    with pytest.raises(DomainValidationError):
        predict_travel_time_safe("not-a-model", _decide_time_features())  # type: ignore[arg-type]
    with pytest.raises(DomainValidationError):
        predict_late_risk_safe(object(), _decide_time_features())  # type: ignore[arg-type]
