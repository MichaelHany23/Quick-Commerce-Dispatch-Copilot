# Model Card — Travel-Time Correction and Late-Risk Models

## Scope and status

Task **M03** in `dispatchiq-forecasting`. This card covers
`packages/forecasting/src/dispatchiq_forecasting/travel_time_risk.py`:

- `TravelTimeCorrectionModel` — CPU-only LightGBM quantile residual model over
  baseline routing seconds (`P50` / `P90`).
- `LateRiskModel` — CPU-only LightGBM binary late-order classifier with Platt
  probability calibration and cost-optimal threshold selection.

**Simulated-data limitation:** all validation evidence is produced from a
deterministic synthetic fixture in
`packages/forecasting/tests/test_travel_time_risk.py`. No real order, rider, or
routing dataset has been used. Synthetic calibration metrics must not be
interpreted as production performance, and the thresholds/models here are not
production artifacts. No model checkpoint is persisted or loaded from disk yet;
artifact format, versioning, and promotion belong to M04 and serving to M05.

## Intended use

- Decision-support travel-time interval correction at dispatch decision time
  (`corrected_p50_s`, `corrected_p90_s`) derived from `base_travel_time_s`.
- Decision-time late-order risk scoring with calibrated probabilities and an
  explicit high-risk threshold chosen from documented operational costs.

## Features (decision-time only)

`DecisionTimeLegFeatures` permits only values known when a dispatch decision is
made (`decision_time` normalized to aware UTC):

- `origin_zone_id`, `dest_zone_id` (validated H3 cells at `H3_RESOLUTION`)
- `base_travel_time_s` (non-negative integer from the travel-time provider)
- `promised_slack_s` (integer; may be negative when already late)
- `order_weight_g` (> 0), `rider_active_orders` (>= 0)
- `cairo_hour` (0–23), `cairo_day_of_week` (0–6), `is_friday`
  (must match `cairo_day_of_week == 4`)
- `weather_factor` (optional finite non-negative float)

Encoded matrix (`DECISION_FEATURE_NAMES`): the numeric/boolean fields above,
cyclic hour (`hour_sin`, `hour_cos`), and deterministic zone codes learned from
the training/calibration splits only. Missing `weather_factor` is encoded as
`NaN` (never zero-filled).

### Leakage exclusions

- Actual travel duration, actual delivery time, final lateness, rider identity,
  post-dispatch GPS traces, and any outcome observed after `decision_time` are
  not features.
- Supervised labels (`actual_travel_time_s`, `was_late`) are used only as
  training/calibration/evaluation targets, never as prediction inputs.
- `DecisionTimeLegFeatures` rejects naive datetimes and invalid zones.
- Travel-time models are fitted on `train_samples`; late-risk classifier is
  fitted on `train_samples`, calibrator/threshold on `cal_samples`, and metrics
  are computed on `test_samples`.

## Chronological split rules

All split boundaries are enforced by `DomainValidationError`:

- `max(train_samples.decision_time) < min(cal_samples.decision_time)`
- `max(cal_samples.decision_time) < min(test_samples.decision_time)`
  (checked at `LateRiskModel.fit` / `evaluate` boundaries)

Overlapping or out-of-order timestamps are rejected; tests mutate future test
labels and verify predictions and chosen threshold are unchanged.

## Modeling and calibration

### Travel-time correction

- Targets residual seconds: `actual_travel_time_s - base_travel_time_s`.
- Trains two LightGBM quantile boosters (`objective="quantile"`) with
  `alpha=0.5` and `alpha=0.9`, `n_jobs=1`, fixed seed, `deterministic=True`,
  `force_row_wise=True`, row-wise CPU execution.
- Outputs enforce `0 <= corrected_p50_s <= corrected_p90_s`:
  `p50 = max(0, round(base + residual_p50))`,
  `p90 = max(p50, round(base + residual_p90))`.

### Late-risk probability calibration

- LightGBM binary classifier (`objective="binary"`) trained on
  `train_samples` with the deterministic CPU settings above.
- Platt/logistic calibration fits `sigmoid(a * logit(raw) + b)` by L2-regularized
  log-loss minimization (`scipy.optimize.minimize`, L-BFGS-B) strictly on
  `cal_samples`; test labels are never used to fit calibration.
- Raw and calibrated probabilities are clipped to `[0, 1]`.

### Cost-optimal threshold selection

Documented asymmetric cost: `fn_cost * FN + fp_cost * FP`, where `FN` is a
missed late order (`was_late=True` and calibrated probability < threshold) and
`FP` is an unnecessary late-risk flag (`was_late=False` and probability >=
threshold). The threshold grid is `0.00, 0.01, ..., 1.00`. `chosen_threshold`
minimizes this cost on calibrated `cal_samples`; exact ties are resolved
toward the Bayes threshold `fp_cost / (fn_cost + fp_cost)` and then the lowest
threshold for determinism.

### Reported metrics (test split)

`LateRiskModel.evaluate(test_samples)` returns `CalibrationSummary`:

- Brier score: mean squared error of calibrated probabilities vs. `was_late`.
- ECE: count-weighted absolute gap between mean predicted probability and
  empirical late rate across `calibration_bins` equal-width probability bins
  (default 10).
- Reliability bins: `(mean_pred, empirical_rate, count)` per non-empty bin.
- Chosen threshold, expected cost at that threshold on test samples, and the
  configured false-negative/false-positive costs.

## Safe missing/corrupt fallback contract

Both safe helpers accept an absent (`None`) model and never report silent
success:

- `predict_travel_time_safe(model, features)` /
  `TravelTimeCorrectionModel.predict_safe`
  - Returns `FreshnessStatus.BASELINE_FALLBACK` with non-empty
    `fallback_reason` (`model_missing`, `model_not_fitted`, or
    `model_corrupt_or_prediction_failed: ...`).
  - Zero residual: `corrected_p50_s == corrected_p90_s == base_travel_time_s`.
  - Prediction/artifact exceptions are caught and converted to fallback; type
    errors on the model argument or invalid features still raise
    `DomainValidationError`.
- `predict_late_risk_safe(model, features)` / `LateRiskModel.predict_safe`
  - Returns `FreshnessStatus.BASELINE_FALLBACK` with non-empty
    `fallback_reason`.
  - Deterministic rule fallback: probability `1.0` if `promised_slack_s <= 0`
    else `0.0` (both `raw_probability` and `calibrated_probability`), with
    threshold `0.5` and `is_high_risk` consistent with the rule probability.

## Known limitations

- Synthetic fixture only; calibration/coverage numbers are fixture evidence.
- No persisted artifact/version loading, no MLflow tracking, no champion/challenger
  promotion workflow (M04).
- Not wired into API, worker planning, or optimizer; no production serving or
  drift monitoring (M05).
- Platt calibration is a 1D logistic map on classifier logits; it cannot
  correct feature-dependent miscalibration that the classifier did not learn.
- Bins with zero members are omitted; reliability summaries are only as fine as
  the configured bin count.
