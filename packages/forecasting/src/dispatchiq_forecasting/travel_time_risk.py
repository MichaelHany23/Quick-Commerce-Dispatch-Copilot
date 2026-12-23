"""Decision-time-only travel-time quantile correction and calibrated late-risk models."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from numbers import Real
from typing import Any, Self

import lightgbm as lgb
import numpy as np
from dispatchiq_core.errors import DomainValidationError
from dispatchiq_core.geo import H3_RESOLUTION, validate_h3_resolution
from dispatchiq_core.models import FreshnessStatus
from numpy.typing import NDArray
from scipy.optimize import minimize  # type: ignore[import-untyped]

DECISION_FEATURE_NAMES: tuple[str, ...] = (
    "base_travel_time_s",
    "promised_slack_s",
    "order_weight_g",
    "rider_active_orders",
    "cairo_hour",
    "cairo_day_of_week",
    "is_friday",
    "hour_sin",
    "hour_cos",
    "weather_factor",
    "origin_zone_code",
    "dest_zone_code",
)

TRAVEL_TIME_QUANTILES: tuple[float, float] = (0.5, 0.9)
THRESHOLD_GRID: tuple[float, ...] = tuple(index / 100.0 for index in range(101))
_LOGIT_EPSILON = 1e-6
_CALIBRATION_L2 = 1e-6


def _require_strict_int(value: Any, *, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise DomainValidationError(
            f"{field_name} must be an integer",
            details={"field": field_name, "value": value},
        )
    return int(value)


def _require_non_negative_int(value: Any, *, field_name: str) -> int:
    checked = _require_strict_int(value, field_name=field_name)
    if checked < 0:
        raise DomainValidationError(
            f"{field_name} must be non-negative",
            details={"field": field_name, "value": checked},
        )
    return checked


def _require_positive_int(value: Any, *, field_name: str) -> int:
    checked = _require_strict_int(value, field_name=field_name)
    if checked <= 0:
        raise DomainValidationError(
            f"{field_name} must be positive",
            details={"field": field_name, "value": checked},
        )
    return checked


def _require_bool(value: Any, *, field_name: str) -> bool:
    if not isinstance(value, bool):
        raise DomainValidationError(
            f"{field_name} must be a boolean",
            details={"field": field_name, "value": value},
        )
    return value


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
            details={"field": field_name, "value": value},
        )
    return numeric


def _require_probability(value: Any, *, field_name: str) -> float:
    numeric = _require_finite_float(value, field_name=field_name)
    if not 0.0 <= numeric <= 1.0:
        raise DomainValidationError(
            f"{field_name} must be between 0 and 1",
            details={"field": field_name, "value": numeric},
        )
    return numeric


def _require_utc_datetime(value: object, *, field_name: str) -> datetime:
    if isinstance(value, bool) or not isinstance(value, datetime):
        raise DomainValidationError(
            f"{field_name} must be a timezone-aware UTC datetime",
            details={"field": field_name, "value": value},
        )
    if value.tzinfo is None or value.utcoffset() is None:
        raise DomainValidationError(
            f"{field_name} cannot be naive; timezone-aware UTC datetime required",
            details={"field": field_name},
        )
    return value.astimezone(UTC)


def _validate_freshness_fields(
    status: Any,
    fallback_reason: Any,
    *,
    field_prefix: str = "",
) -> FreshnessStatus:
    if not isinstance(status, FreshnessStatus):
        raise DomainValidationError(
            f"{field_prefix}freshness_status must be a FreshnessStatus",
            details={"freshness_status": status},
        )
    if fallback_reason is not None and (
        not isinstance(fallback_reason, str) or not fallback_reason.strip()
    ):
        raise DomainValidationError(
            f"{field_prefix}fallback_reason must be a non-empty string when provided",
            details={"fallback_reason": fallback_reason},
        )
    if status == FreshnessStatus.FRESH:
        if fallback_reason is not None:
            raise DomainValidationError(
                f"{field_prefix}fallback_reason must be None when freshness_status is FRESH"
            )
    elif fallback_reason is None:
        raise DomainValidationError(
            f"{field_prefix}fallback_reason is required for non-fresh status {status.value}"
        )
    return status


@dataclass(frozen=True)
class DecisionTimeLegFeatures:
    """Strictly decision-time leg features with no actual-delivery signal."""

    decision_time: datetime
    origin_zone_id: str
    dest_zone_id: str
    base_travel_time_s: int
    promised_slack_s: int
    order_weight_g: int
    rider_active_orders: int
    cairo_hour: int
    cairo_day_of_week: int
    is_friday: bool
    weather_factor: float | None = None

    def __post_init__(self) -> None:
        decision_time = _require_utc_datetime(self.decision_time, field_name="decision_time")
        object.__setattr__(self, "decision_time", decision_time)
        validate_h3_resolution(self.origin_zone_id, expected_resolution=H3_RESOLUTION)
        validate_h3_resolution(self.dest_zone_id, expected_resolution=H3_RESOLUTION)
        _require_non_negative_int(self.base_travel_time_s, field_name="base_travel_time_s")
        _require_strict_int(self.promised_slack_s, field_name="promised_slack_s")
        _require_positive_int(self.order_weight_g, field_name="order_weight_g")
        _require_non_negative_int(self.rider_active_orders, field_name="rider_active_orders")

        cairo_hour = _require_strict_int(self.cairo_hour, field_name="cairo_hour")
        if not 0 <= cairo_hour <= 23:
            raise DomainValidationError(
                "cairo_hour must be in 0..23",
                details={"cairo_hour": cairo_hour},
            )
        cairo_day = _require_strict_int(self.cairo_day_of_week, field_name="cairo_day_of_week")
        if not 0 <= cairo_day <= 6:
            raise DomainValidationError(
                "cairo_day_of_week must be in 0..6",
                details={"cairo_day_of_week": cairo_day},
            )
        is_friday = _require_bool(self.is_friday, field_name="is_friday")
        if is_friday != (cairo_day == 4):
            raise DomainValidationError("is_friday must equal (cairo_day_of_week == 4)")

        if self.weather_factor is not None:
            weather = _require_finite_float(self.weather_factor, field_name="weather_factor")
            if weather < 0.0:
                raise DomainValidationError("weather_factor must be non-negative")
            object.__setattr__(self, "weather_factor", weather)


@dataclass(frozen=True)
class TravelTimeSample:
    """Supervised travel-time observation paired with decision-time features."""

    features: DecisionTimeLegFeatures
    actual_travel_time_s: int
    was_late: bool

    def __post_init__(self) -> None:
        if not isinstance(self.features, DecisionTimeLegFeatures):
            raise DomainValidationError(
                f"features must be DecisionTimeLegFeatures, got {type(self.features).__name__}"
            )
        _require_non_negative_int(self.actual_travel_time_s, field_name="actual_travel_time_s")
        _require_bool(self.was_late, field_name="was_late")


@dataclass(frozen=True)
class TravelTimeCorrectionPrediction:
    """Non-negative ordered P50/P90 travel-time prediction with explicit freshness."""

    base_travel_time_s: int
    corrected_p50_s: int
    corrected_p90_s: int
    freshness_status: FreshnessStatus
    fallback_reason: str | None = None

    def __post_init__(self) -> None:
        base = _require_non_negative_int(self.base_travel_time_s, field_name="base_travel_time_s")
        p50 = _require_non_negative_int(self.corrected_p50_s, field_name="corrected_p50_s")
        p90 = _require_non_negative_int(self.corrected_p90_s, field_name="corrected_p90_s")
        if p50 > p90:
            raise DomainValidationError(
                "corrected_p50_s cannot exceed corrected_p90_s",
                details={"corrected_p50_s": p50, "corrected_p90_s": p90},
            )
        status = _validate_freshness_fields(self.freshness_status, self.fallback_reason)
        if status != FreshnessStatus.FRESH and (p50 != base or p90 != base):
            raise DomainValidationError(
                "Non-fresh travel-time predictions must fall back to zero residual "
                "(corrected_p50_s == corrected_p90_s == base_travel_time_s)",
                details={
                    "base_travel_time_s": base,
                    "corrected_p50_s": p50,
                    "corrected_p90_s": p90,
                    "freshness_status": status.value,
                },
            )


@dataclass(frozen=True)
class LateRiskPrediction:
    """Raw and calibrated late-order probability with thresholded risk flag."""

    raw_probability: float
    calibrated_probability: float
    is_high_risk: bool
    threshold: float
    freshness_status: FreshnessStatus
    fallback_reason: str | None = None

    def __post_init__(self) -> None:
        _require_probability(self.raw_probability, field_name="raw_probability")
        calibrated = _require_probability(
            self.calibrated_probability, field_name="calibrated_probability"
        )
        threshold = _require_probability(self.threshold, field_name="threshold")
        is_high_risk = _require_bool(self.is_high_risk, field_name="is_high_risk")
        if is_high_risk != (calibrated >= threshold):
            raise DomainValidationError(
                "is_high_risk must equal (calibrated_probability >= threshold)",
                details={
                    "calibrated_probability": calibrated,
                    "threshold": threshold,
                    "is_high_risk": is_high_risk,
                },
            )
        _validate_freshness_fields(self.freshness_status, self.fallback_reason)


@dataclass(frozen=True)
class CalibrationSummary:
    """Chronological test-split calibration and cost-threshold evaluation."""

    brier_score: float
    ece: float
    reliability_bins: tuple[tuple[float, float, int], ...]
    chosen_threshold: float
    expected_cost_at_threshold: float
    false_negative_cost: float
    false_positive_cost: float

    def __post_init__(self) -> None:
        brier = _require_probability(self.brier_score, field_name="brier_score")
        ece = _require_probability(self.ece, field_name="ece")
        _require_probability(self.chosen_threshold, field_name="chosen_threshold")
        expected_cost = _require_finite_float(
            self.expected_cost_at_threshold, field_name="expected_cost_at_threshold"
        )
        if expected_cost < 0.0:
            raise DomainValidationError("expected_cost_at_threshold must be non-negative")
        fn_cost = _require_finite_float(self.false_negative_cost, field_name="false_negative_cost")
        fp_cost = _require_finite_float(self.false_positive_cost, field_name="false_positive_cost")
        if fn_cost < 0.0 or fp_cost < 0.0:
            raise DomainValidationError("Cost parameters must be non-negative")

        try:
            raw_bins = tuple(self.reliability_bins)
        except TypeError as exc:
            raise DomainValidationError(
                "reliability_bins must be a tuple of (mean_pred, empirical_rate, count)"
            ) from exc
        bins: list[tuple[float, float, int]] = []
        for index, item in enumerate(raw_bins):
            if not isinstance(item, tuple) or len(item) != 3:
                raise DomainValidationError(
                    "Each reliability bin must be a (mean_pred, empirical_rate, count) tuple",
                    details={"index": index},
                )
            mean_pred = _require_probability(item[0], field_name="mean_pred")
            empirical_rate = _require_probability(item[1], field_name="empirical_rate")
            count = _require_positive_int(item[2], field_name="bin_count")
            bins.append((mean_pred, empirical_rate, count))
        object.__setattr__(self, "reliability_bins", tuple(bins))
        object.__setattr__(self, "brier_score", brier)
        object.__setattr__(self, "ece", ece)
        object.__setattr__(self, "expected_cost_at_threshold", expected_cost)
        object.__setattr__(self, "false_negative_cost", fn_cost)
        object.__setattr__(self, "false_positive_cost", fp_cost)


def encode_decision_time_features(
    features: Sequence[DecisionTimeLegFeatures],
    *,
    zone_codes: Mapping[str, int] | None = None,
) -> NDArray[np.float64]:
    """Encode strictly decision-time features; missing weather stays NaN, never 0."""
    if isinstance(features, str | bytes):
        raise DomainValidationError("features must be a sequence of DecisionTimeLegFeatures")
    try:
        materialized = tuple(features)
    except TypeError as exc:
        raise DomainValidationError(
            "features must be a sequence of DecisionTimeLegFeatures"
        ) from exc

    rows: list[list[float]] = []
    for feature in materialized:
        if not isinstance(feature, DecisionTimeLegFeatures):
            raise DomainValidationError(
                "features must contain DecisionTimeLegFeatures instances, "
                f"got {type(feature).__name__}"
            )
        zone_map = zone_codes or {}
        hour_angle = 2.0 * math.pi * (feature.cairo_hour / 24.0)
        weather = math.nan if feature.weather_factor is None else float(feature.weather_factor)
        rows.append(
            [
                float(feature.base_travel_time_s),
                float(feature.promised_slack_s),
                float(feature.order_weight_g),
                float(feature.rider_active_orders),
                float(feature.cairo_hour),
                float(feature.cairo_day_of_week),
                1.0 if feature.is_friday else 0.0,
                math.sin(hour_angle),
                math.cos(hour_angle),
                weather,
                float(zone_map.get(feature.origin_zone_id, -1)),
                float(zone_map.get(feature.dest_zone_id, -1)),
            ]
        )
    return np.asarray(rows, dtype=np.float64)


def _validate_samples(
    samples: Sequence[TravelTimeSample],
    *,
    field_name: str,
) -> tuple[TravelTimeSample, ...]:
    if isinstance(samples, str | bytes):
        raise DomainValidationError(f"{field_name} must be a sequence of TravelTimeSample")
    try:
        rows = tuple(samples)
    except TypeError as exc:
        raise DomainValidationError(f"{field_name} must be a sequence of TravelTimeSample") from exc
    if not rows:
        raise DomainValidationError(f"{field_name} cannot be empty")
    for row in rows:
        if not isinstance(row, TravelTimeSample):
            raise DomainValidationError(
                f"{field_name} must contain TravelTimeSample instances, got {type(row).__name__}"
            )
    return rows


def _validate_features(features: Any) -> DecisionTimeLegFeatures:
    if not isinstance(features, DecisionTimeLegFeatures):
        raise DomainValidationError(
            f"features must be DecisionTimeLegFeatures, got {type(features).__name__}"
        )
    return features


def _train_lightgbm(
    matrix: NDArray[np.float64],
    labels: NDArray[np.float64],
    *,
    objective: str,
    random_seed: int,
    n_estimators: int,
    learning_rate: float,
    num_leaves: int,
    min_child_samples: int,
    n_jobs: int,
    alpha: float | None = None,
) -> Any:
    parameters: dict[str, Any] = {
        "objective": objective,
        "learning_rate": learning_rate,
        "num_leaves": num_leaves,
        "min_data_in_leaf": min_child_samples,
        "num_threads": n_jobs,
        "seed": random_seed,
        "bagging_seed": random_seed,
        "feature_fraction_seed": random_seed,
        "data_random_seed": random_seed,
        "deterministic": True,
        "force_row_wise": True,
        "verbosity": -1,
    }
    if alpha is not None:
        parameters["alpha"] = alpha
    dataset = lgb.Dataset(matrix, label=labels, free_raw_data=True)
    return lgb.train(parameters, dataset, num_boost_round=n_estimators)


def _validate_model_kwargs(
    *,
    random_seed: int,
    n_estimators: int,
    learning_rate: float,
    num_leaves: int,
    min_child_samples: int,
    n_jobs: int,
) -> tuple[int, int, float, int, int, int]:
    seed = _require_non_negative_int(random_seed, field_name="random_seed")
    boosted_trees = _require_positive_int(n_estimators, field_name="n_estimators")
    rate = _require_finite_float(learning_rate, field_name="learning_rate")
    if rate <= 0.0:
        raise DomainValidationError("learning_rate must be positive")
    leaves = _require_strict_int(num_leaves, field_name="num_leaves")
    if leaves < 2:
        raise DomainValidationError("num_leaves must be at least 2")
    min_samples = _require_positive_int(min_child_samples, field_name="min_child_samples")
    threads = _require_strict_int(n_jobs, field_name="n_jobs")
    if threads != 1:
        raise DomainValidationError(
            "n_jobs must be 1 for deterministic CPU execution",
            details={"n_jobs": threads},
        )
    return seed, boosted_trees, rate, leaves, min_samples, threads


def _fallback_travel_time(
    features: DecisionTimeLegFeatures,
    reason: str,
) -> TravelTimeCorrectionPrediction:
    return TravelTimeCorrectionPrediction(
        base_travel_time_s=features.base_travel_time_s,
        corrected_p50_s=features.base_travel_time_s,
        corrected_p90_s=features.base_travel_time_s,
        freshness_status=FreshnessStatus.BASELINE_FALLBACK,
        fallback_reason=reason,
    )


def _fallback_late_risk(
    features: DecisionTimeLegFeatures,
    reason: str,
) -> LateRiskPrediction:
    rule_probability = 1.0 if features.promised_slack_s <= 0 else 0.0
    threshold = 0.5
    return LateRiskPrediction(
        raw_probability=rule_probability,
        calibrated_probability=rule_probability,
        is_high_risk=rule_probability >= threshold,
        threshold=threshold,
        freshness_status=FreshnessStatus.BASELINE_FALLBACK,
        fallback_reason=reason,
    )


class TravelTimeCorrectionModel:
    """CPU-only LightGBM P50/P90 residual correction over baseline routing seconds."""

    def __init__(
        self,
        *,
        random_seed: int = 42,
        n_estimators: int = 100,
        learning_rate: float = 0.05,
        num_leaves: int = 31,
        min_child_samples: int = 20,
        n_jobs: int = 1,
    ) -> None:
        (
            self.random_seed,
            self.n_estimators,
            self.learning_rate,
            self.num_leaves,
            self.min_child_samples,
            self.n_jobs,
        ) = _validate_model_kwargs(
            random_seed=random_seed,
            n_estimators=n_estimators,
            learning_rate=learning_rate,
            num_leaves=num_leaves,
            min_child_samples=min_child_samples,
            n_jobs=n_jobs,
        )
        self._zone_codes: dict[str, int] | None = None
        self._p50_model: Any | None = None
        self._p90_model: Any | None = None
        self._is_fitted = False

    @property
    def is_fitted(self) -> bool:
        """Whether both quantile boosters have been trained."""
        return self._is_fitted

    def fit(self, train_samples: Sequence[TravelTimeSample]) -> Self:
        """Train P50 and P90 residual quantile models on historical samples."""
        rows = _validate_samples(train_samples, field_name="train_samples")
        zone_ids = sorted(
            {
                zone_id
                for row in rows
                for zone_id in (row.features.origin_zone_id, row.features.dest_zone_id)
            }
        )
        zone_codes = {zone_id: index for index, zone_id in enumerate(zone_ids)}
        matrix = encode_decision_time_features(
            tuple(row.features for row in rows),
            zone_codes=zone_codes,
        )
        residuals = np.asarray(
            [float(row.actual_travel_time_s - row.features.base_travel_time_s) for row in rows],
            dtype=np.float64,
        )
        self._p50_model = _train_lightgbm(
            matrix,
            residuals,
            objective="quantile",
            alpha=TRAVEL_TIME_QUANTILES[0],
            random_seed=self.random_seed,
            n_estimators=self.n_estimators,
            learning_rate=self.learning_rate,
            num_leaves=self.num_leaves,
            min_child_samples=self.min_child_samples,
            n_jobs=self.n_jobs,
        )
        self._p90_model = _train_lightgbm(
            matrix,
            residuals,
            objective="quantile",
            alpha=TRAVEL_TIME_QUANTILES[1],
            random_seed=self.random_seed,
            n_estimators=self.n_estimators,
            learning_rate=self.learning_rate,
            num_leaves=self.num_leaves,
            min_child_samples=self.min_child_samples,
            n_jobs=self.n_jobs,
        )
        self._zone_codes = zone_codes
        self._is_fitted = True
        return self

    def _require_fitted(self) -> tuple[Any, Any, dict[str, int]]:
        if (
            not self._is_fitted
            or self._p50_model is None
            or self._p90_model is None
            or self._zone_codes is None
        ):
            raise DomainValidationError(
                "TravelTimeCorrectionModel must be fitted before prediction"
            )
        return self._p50_model, self._p90_model, self._zone_codes

    def predict(self, features: DecisionTimeLegFeatures) -> TravelTimeCorrectionPrediction:
        """Predict non-negative ordered P50/P90 travel time for one decision-time leg."""
        checked = _validate_features(features)
        p50_model, p90_model, zone_codes = self._require_fitted()
        matrix = encode_decision_time_features((checked,), zone_codes=zone_codes)
        raw_p50 = np.asarray(p50_model.predict(matrix), dtype=np.float64)
        raw_p90 = np.asarray(p90_model.predict(matrix), dtype=np.float64)
        if raw_p50.shape != (1,) or raw_p90.shape != (1,):
            raise DomainValidationError("Travel-time model returned an unexpected prediction shape")
        residual_p50 = float(raw_p50[0])
        residual_p90 = float(raw_p90[0])
        if not math.isfinite(residual_p50) or not math.isfinite(residual_p90):
            raise DomainValidationError("Travel-time model returned a non-finite prediction")

        base = checked.base_travel_time_s
        p50 = max(0, int(round(base + residual_p50)))
        p90 = max(p50, int(round(base + residual_p90)))
        return TravelTimeCorrectionPrediction(
            base_travel_time_s=base,
            corrected_p50_s=p50,
            corrected_p90_s=p90,
            freshness_status=FreshnessStatus.FRESH,
        )

    def predict_safe(
        self: TravelTimeCorrectionModel | None,
        features: DecisionTimeLegFeatures,
    ) -> TravelTimeCorrectionPrediction:
        """Predict or return explicit zero-residual baseline fallback on absent/corrupt model."""
        checked = _validate_features(features)
        if self is None:
            return _fallback_travel_time(checked, "model_missing")
        if not self._is_fitted:
            return _fallback_travel_time(checked, "model_not_fitted")
        try:
            return self.predict(checked)
        except Exception as exc:
            reason = f"model_corrupt_or_prediction_failed: {type(exc).__name__}: {exc}"
            return _fallback_travel_time(checked, reason[:240])


def predict_travel_time_safe(
    model: TravelTimeCorrectionModel | None,
    features: DecisionTimeLegFeatures,
) -> TravelTimeCorrectionPrediction:
    """Safe module-level travel-time prediction accepting an optional/absent model."""
    checked = _validate_features(features)
    if model is None:
        return _fallback_travel_time(checked, "model_missing")
    if not isinstance(model, TravelTimeCorrectionModel):
        raise DomainValidationError(
            f"model must be a TravelTimeCorrectionModel or None, got {type(model).__name__}"
        )
    return model.predict_safe(checked)


def _sigmoid_array(values: NDArray[np.float64]) -> NDArray[np.float64]:
    result = np.empty_like(values, dtype=np.float64)
    positive = values >= 0.0
    result[positive] = 1.0 / (1.0 + np.exp(-values[positive]))
    exp_negative = np.exp(values[~positive])
    result[~positive] = exp_negative / (1.0 + exp_negative)
    return result


def _probabilities_to_logits(probabilities: NDArray[np.float64]) -> NDArray[np.float64]:
    clipped = np.clip(probabilities, _LOGIT_EPSILON, 1.0 - _LOGIT_EPSILON)
    return np.log(clipped / (1.0 - clipped))


def _fit_platt_calibrator(
    raw_probabilities: NDArray[np.float64],
    labels: NDArray[np.float64],
) -> tuple[float, float]:
    logits = _probabilities_to_logits(raw_probabilities)

    def objective(theta: NDArray[np.float64]) -> tuple[float, NDArray[np.float64]]:
        slope = float(theta[0])
        intercept = float(theta[1])
        eta = np.clip(slope * logits + intercept, -40.0, 40.0)
        probabilities = _sigmoid_array(eta)
        loss = float(
            np.mean(np.logaddexp(0.0, eta) - labels * eta)
            + 0.5 * _CALIBRATION_L2 * (slope * slope + intercept * intercept)
        )
        residual = probabilities - labels
        grad_slope = float(np.mean(residual * logits)) + _CALIBRATION_L2 * slope
        grad_intercept = float(np.mean(residual)) + _CALIBRATION_L2 * intercept
        return loss, np.asarray([grad_slope, grad_intercept], dtype=np.float64)

    result = minimize(
        objective,
        x0=np.asarray([1.0, 0.0], dtype=np.float64),
        jac=True,
        method="L-BFGS-B",
        options={"maxiter": 200, "ftol": 1e-12, "gtol": 1e-8},
    )
    if not result.success:
        raise DomainValidationError(f"Platt calibration optimization failed: {result.message}")
    parameters = np.asarray(result.x, dtype=np.float64)
    if parameters.shape != (2,) or not np.all(np.isfinite(parameters)):
        raise DomainValidationError("Platt calibration produced invalid parameters")
    return float(parameters[0]), float(parameters[1])


def _apply_platt_calibrator(
    raw_probabilities: NDArray[np.float64],
    parameters: tuple[float, float],
) -> NDArray[np.float64]:
    slope, intercept = parameters
    logits = _probabilities_to_logits(raw_probabilities)
    calibrated = _sigmoid_array(np.clip(slope * logits + intercept, -40.0, 40.0))
    return np.clip(calibrated, 0.0, 1.0)


def _select_cost_threshold(
    probabilities: NDArray[np.float64],
    labels: NDArray[np.float64],
    *,
    false_negative_cost: float,
    false_positive_cost: float,
) -> float:
    best_cost = math.inf
    costs: list[float] = []
    for threshold in THRESHOLD_GRID:
        predicted_positive = probabilities >= threshold
        false_negatives = int(np.sum((labels == 1.0) & (~predicted_positive)))
        false_positives = int(np.sum((labels == 0.0) & predicted_positive))
        cost = float(false_negative_cost * false_negatives + false_positive_cost * false_positives)
        costs.append(cost)
        if cost < best_cost:
            best_cost = cost
    bayes_threshold = false_positive_cost / (false_negative_cost + false_positive_cost)
    tied = [
        threshold
        for threshold, cost in zip(THRESHOLD_GRID, costs, strict=True)
        if math.isclose(cost, best_cost, rel_tol=0.0, abs_tol=1e-12)
    ]
    return min(tied, key=lambda threshold: (abs(threshold - bayes_threshold), threshold))


def _validate_chronological_order(
    earlier: Sequence[TravelTimeSample],
    later: Sequence[TravelTimeSample],
    *,
    earlier_name: str,
    later_name: str,
) -> None:
    max_earlier = max(row.features.decision_time for row in earlier)
    min_later = min(row.features.decision_time for row in later)
    if max_earlier >= min_later:
        raise DomainValidationError(
            f"{earlier_name} and {later_name} timestamps overlap or are out of order; "
            f"require max({earlier_name}.decision_time) < min({later_name}.decision_time)",
            details={
                "max_earlier_utc": max_earlier.isoformat(),
                "min_later_utc": min_later.isoformat(),
            },
        )


class LateRiskModel:
    """Deterministic LightGBM late-order classifier with Platt calibration and cost gate."""

    def __init__(
        self,
        *,
        random_seed: int = 42,
        n_estimators: int = 100,
        learning_rate: float = 0.05,
        num_leaves: int = 31,
        min_child_samples: int = 20,
        n_jobs: int = 1,
        false_negative_cost: float = 5.0,
        false_positive_cost: float = 1.0,
        calibration_bins: int = 10,
    ) -> None:
        (
            self.random_seed,
            self.n_estimators,
            self.learning_rate,
            self.num_leaves,
            self.min_child_samples,
            self.n_jobs,
        ) = _validate_model_kwargs(
            random_seed=random_seed,
            n_estimators=n_estimators,
            learning_rate=learning_rate,
            num_leaves=num_leaves,
            min_child_samples=min_child_samples,
            n_jobs=n_jobs,
        )
        fn_cost = _require_finite_float(false_negative_cost, field_name="false_negative_cost")
        fp_cost = _require_finite_float(false_positive_cost, field_name="false_positive_cost")
        if fn_cost <= 0.0 or fp_cost <= 0.0:
            raise DomainValidationError(
                "false_negative_cost and false_positive_cost must be strictly positive"
            )
        self.false_negative_cost = fn_cost
        self.false_positive_cost = fp_cost
        self.calibration_bins = _require_positive_int(
            calibration_bins, field_name="calibration_bins"
        )
        self._zone_codes: dict[str, int] | None = None
        self._model: Any | None = None
        self._calibrator: tuple[float, float] | None = None
        self._chosen_threshold: float | None = None
        self._calibration_end_utc: datetime | None = None
        self._is_fitted = False

    @property
    def is_fitted(self) -> bool:
        """Whether classifier, calibrator, and cost threshold are ready."""
        return self._is_fitted

    @property
    def chosen_threshold(self) -> float:
        """Cost-minimizing calibrated probability threshold selected on cal split."""
        if not self._is_fitted or self._chosen_threshold is None:
            raise DomainValidationError("LateRiskModel must be fitted before reading threshold")
        return self._chosen_threshold

    def fit(
        self,
        train_samples: Sequence[TravelTimeSample],
        cal_samples: Sequence[TravelTimeSample],
    ) -> Self:
        """Train on train split, then calibrate and select threshold on cal split."""
        train_rows = _validate_samples(train_samples, field_name="train_samples")
        cal_rows = _validate_samples(cal_samples, field_name="cal_samples")
        _validate_chronological_order(
            train_rows,
            cal_rows,
            earlier_name="train_samples",
            later_name="cal_samples",
        )

        zone_ids = sorted(
            {
                zone_id
                for row in (*train_rows, *cal_rows)
                for zone_id in (row.features.origin_zone_id, row.features.dest_zone_id)
            }
        )
        zone_codes = {zone_id: index for index, zone_id in enumerate(zone_ids)}
        train_matrix = encode_decision_time_features(
            tuple(row.features for row in train_rows),
            zone_codes=zone_codes,
        )
        train_labels = np.asarray(
            [1.0 if row.was_late else 0.0 for row in train_rows],
            dtype=np.float64,
        )
        model = _train_lightgbm(
            train_matrix,
            train_labels,
            objective="binary",
            random_seed=self.random_seed,
            n_estimators=self.n_estimators,
            learning_rate=self.learning_rate,
            num_leaves=self.num_leaves,
            min_child_samples=self.min_child_samples,
            n_jobs=self.n_jobs,
        )

        cal_matrix = encode_decision_time_features(
            tuple(row.features for row in cal_rows),
            zone_codes=zone_codes,
        )
        cal_labels = np.asarray(
            [1.0 if row.was_late else 0.0 for row in cal_rows],
            dtype=np.float64,
        )
        raw_cal = np.asarray(model.predict(cal_matrix), dtype=np.float64)
        if raw_cal.shape != (len(cal_rows),) or not np.all(np.isfinite(raw_cal)):
            raise DomainValidationError("Late-risk model returned invalid calibration scores")
        raw_cal = np.clip(raw_cal, 0.0, 1.0)
        calibrator = _fit_platt_calibrator(raw_cal, cal_labels)
        calibrated_cal = _apply_platt_calibrator(raw_cal, calibrator)
        chosen_threshold = _select_cost_threshold(
            calibrated_cal,
            cal_labels,
            false_negative_cost=self.false_negative_cost,
            false_positive_cost=self.false_positive_cost,
        )

        self._zone_codes = zone_codes
        self._model = model
        self._calibrator = calibrator
        self._chosen_threshold = chosen_threshold
        self._calibration_end_utc = max(row.features.decision_time for row in cal_rows)
        self._is_fitted = True
        return self

    def _require_fitted(
        self,
    ) -> tuple[Any, tuple[float, float], float, dict[str, int]]:
        if (
            not self._is_fitted
            or self._model is None
            or self._calibrator is None
            or self._chosen_threshold is None
            or self._zone_codes is None
        ):
            raise DomainValidationError("LateRiskModel must be fitted before prediction")
        return self._model, self._calibrator, self._chosen_threshold, self._zone_codes

    def _predict_probabilities(
        self,
        features: Sequence[DecisionTimeLegFeatures],
    ) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
        model, calibrator, _, zone_codes = self._require_fitted()
        matrix = encode_decision_time_features(features, zone_codes=zone_codes)
        raw = np.asarray(model.predict(matrix), dtype=np.float64)
        if raw.shape != (len(features),) or not np.all(np.isfinite(raw)):
            raise DomainValidationError("Late-risk model returned invalid raw probabilities")
        clipped_raw = np.clip(raw, 0.0, 1.0)
        calibrated = _apply_platt_calibrator(clipped_raw, calibrator)
        return clipped_raw, calibrated

    def predict(self, features: DecisionTimeLegFeatures) -> LateRiskPrediction:
        """Predict raw and calibrated late probability for one decision-time leg."""
        checked = _validate_features(features)
        _, _, threshold, _ = self._require_fitted()
        raw, calibrated = self._predict_probabilities((checked,))
        raw_probability = float(raw[0])
        calibrated_probability = float(calibrated[0])
        return LateRiskPrediction(
            raw_probability=raw_probability,
            calibrated_probability=calibrated_probability,
            is_high_risk=calibrated_probability >= threshold,
            threshold=threshold,
            freshness_status=FreshnessStatus.FRESH,
        )

    def predict_safe(
        self: LateRiskModel | None,
        features: DecisionTimeLegFeatures,
    ) -> LateRiskPrediction:
        """Predict or return explicit slack-rule fallback on absent/corrupt model."""
        checked = _validate_features(features)
        if self is None:
            return _fallback_late_risk(checked, "model_missing")
        if not self._is_fitted:
            return _fallback_late_risk(checked, "model_not_fitted")
        try:
            return self.predict(checked)
        except Exception as exc:
            reason = f"model_corrupt_or_prediction_failed: {type(exc).__name__}: {exc}"
            return _fallback_late_risk(checked, reason[:240])

    def evaluate(self, test_samples: Sequence[TravelTimeSample]) -> CalibrationSummary:
        """Evaluate calibration and cost-optimal threshold on a later chronological split."""
        test_rows = _validate_samples(test_samples, field_name="test_samples")
        if not self._is_fitted or self._calibration_end_utc is None:
            raise DomainValidationError("LateRiskModel must be fitted before evaluation")
        earliest_test = min(row.features.decision_time for row in test_rows)
        if self._calibration_end_utc >= earliest_test:
            raise DomainValidationError(
                "cal_samples and test_samples timestamps overlap or are out of order; "
                "require max(cal_samples.decision_time) < min(test_samples.decision_time)",
                details={
                    "max_calibration_utc": self._calibration_end_utc.isoformat(),
                    "min_test_utc": earliest_test.isoformat(),
                },
            )
        _, _, threshold, _ = self._require_fitted()
        _, calibrated = self._predict_probabilities(tuple(row.features for row in test_rows))
        labels = np.asarray(
            [1.0 if row.was_late else 0.0 for row in test_rows],
            dtype=np.float64,
        )

        brier_score = float(np.mean((calibrated - labels) ** 2))
        ece = 0.0
        reliability_bins: list[tuple[float, float, int]] = []
        bin_indices = np.clip(
            np.floor(calibrated * self.calibration_bins).astype(int),
            0,
            self.calibration_bins - 1,
        )
        total = len(test_rows)
        for bin_index in range(self.calibration_bins):
            mask = bin_indices == bin_index
            count = int(np.sum(mask))
            if count == 0:
                continue
            mean_pred = float(np.mean(calibrated[mask]))
            empirical_rate = float(np.mean(labels[mask]))
            reliability_bins.append((mean_pred, empirical_rate, count))
            ece += (count / total) * abs(mean_pred - empirical_rate)

        predicted_positive = calibrated >= threshold
        false_negatives = int(np.sum((labels == 1.0) & (~predicted_positive)))
        false_positives = int(np.sum((labels == 0.0) & predicted_positive))
        expected_cost = float(
            self.false_negative_cost * false_negatives + self.false_positive_cost * false_positives
        )
        return CalibrationSummary(
            brier_score=brier_score,
            ece=float(ece),
            reliability_bins=tuple(reliability_bins),
            chosen_threshold=threshold,
            expected_cost_at_threshold=expected_cost,
            false_negative_cost=self.false_negative_cost,
            false_positive_cost=self.false_positive_cost,
        )

    def fit_evaluate(
        self,
        train_samples: Sequence[TravelTimeSample],
        cal_samples: Sequence[TravelTimeSample],
        test_samples: Sequence[TravelTimeSample],
    ) -> CalibrationSummary:
        """Convenience method: fit on train/cal then evaluate strictly later test rows."""
        self.fit(train_samples, cal_samples)
        return self.evaluate(test_samples)


def predict_late_risk_safe(
    model: LateRiskModel | None,
    features: DecisionTimeLegFeatures,
) -> LateRiskPrediction:
    """Safe module-level late-risk prediction accepting an optional/absent model."""
    checked = _validate_features(features)
    if model is None:
        return _fallback_late_risk(checked, "model_missing")
    if not isinstance(model, LateRiskModel):
        raise DomainValidationError(
            f"model must be a LateRiskModel or None, got {type(model).__name__}"
        )
    return model.predict_safe(checked)
