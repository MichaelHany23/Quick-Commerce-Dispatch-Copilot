# Model Card — Demand LightGBM Forecast (`demand_lgbm`)

## Scope and status

This card documents the demand forecasting artifact and local promotion workflow
implemented in `packages/forecasting/src/dispatchiq_forecasting/registry.py`
(task **M04**), wrapping the demand model from
`packages/forecasting/src/dispatchiq_forecasting/lgbm.py` (tasks **M01/M02**).

**Synthetic-data limitation:** all validation numbers used by tests and local
promotion checks come from a deterministic synthetic multi-day fixture
(`packages/forecasting/tests/test_demand_models.py` and
`test_registry_inference.py`). No real order, rider, or operational dataset has
been used. Synthetic improvement numbers are fixture evidence only and must not
be presented as production demand-forecast performance.

## Intended use and features

- Target: non-negative 15-minute H3-zone demand counts (`yhat`) with ordered
  lower/upper prediction intervals for planning horizons (15, 60, 120, 240
  minutes in tests).
- Inputs are leakage-safe historical feature rows from M01
  (`DemandFeatureRow` in `FEATURE_NAMES` order): Cairo calendar/time cyclic
  features, Friday flag, new-zone/missing-lag indicators, lagged counts
  (`lag_1`, `lag_4`, `lag_96`, `lag_672` buckets), rolling means/counts,
  optional Ramadan/weather context, horizon minutes, and a deterministic
  training-only zone code. Missing optional history is encoded as `NaN`, never
  zero-filled.
- Training uses CPU-only LightGBM with point and quantile heads and strict
  pre-golden rows; golden-holdout labels are never used for fitting.

## Artifact format

- `artifact_format`: `"lightgbm_bundle_v1"`.
- Stored under `<registry_root>/models/<model_name>/<model_version>/`:
  - `model_bundle.json` — deterministic JSON containing `feature_names`,
    serialized `LightGBMConfig`, learned `zone_codes`, and native LightGBM
    booster strings (`point_model`, `lower_model`, `upper_model`) produced by
    `Booster.model_to_string()`. **No Python pickle is used.**
  - `manifest.json` — immutable `ModelArtifactManifest` with `model_name`,
    deterministic `model_version` (`v1-<first 12 hex of artifact_sha256>` by
    default), `created_at_utc` (UTC-aware), `git_commit_sha`, `feature_version`,
    `data_hash`, `golden_hash`, simulator config version/hash, random seed,
    metrics, `artifact_sha256`, and `model_card_path`.
- Pinned loading (`load_pinned_demand_artifact(model_name, model_version)`)
  reads the exact version, verifies `manifest.artifact_sha256` against
  `model_bundle.json` bytes **before** parsing or loading boosters, validates
  feature order/config/zone codes, and raises `DomainValidationError` on a
  missing, corrupt, or tampered artifact.

## Local experiment tracking

`LocalExperimentTracker(tracking_dir)` writes deterministic JSON run records to
`<tracking_dir>/<experiment_name>/run-<hash>.json` with schema version, run ID,
experiment/run names, git commit SHA (auto-resolved from git or supplied),
parameters, metrics, tags, artifact paths, and extracted data/golden/feature/
simulator/config hashes. Repeated logging of identical inputs reproduces the
same file content; no remote MLflow server or network access is required.

## Promotion gates and champion/challenger policy

`LocalModelRegistry.evaluate_and_promote` checks all gates and reports every
failure in `PromotionDecision.failed_checks`:

1. **WAPE improvement:** `comparison_report.beats_baseline` is true and
   `wape_improvement_pct >= gate_config.min_wape_improvement_pct` (default
   15.0).
2. **Inference latency:** `measured_latency_ms <=
   gate_config.max_inference_latency_ms` (default 50.0 ms).
3. **Provenance hashes:** `manifest.data_hash == comparison_report.data_hash`
   and `manifest.golden_hash == comparison_report.golden_hash`.
4. **Champion comparison:** when an active champion exists and
   `require_beat_champion` is true, candidate golden-holdout WAPE
   (`comparison_report.lightgbm_golden.wape`) must be strictly lower than the
   champion manifest's `golden_wape`/`wape` metric.

If any gate fails, `promoted=False`, no champion pointer is changed, and the
previous champion remains active. If all pass, `<model_name>/champion.json` is
updated atomically with `active_version` and the chronological `history` of
prior champion versions.

## Rollback procedure

`rollback_champion(model_name)` restores the most recent prior version from
`champion.json.history`, verifies its manifest exists, atomically rewrites the
pointer, and returns the restored version string. It raises
`DomainValidationError` when no active champion or no prior history exists.
Rolling back does not delete later artifact directories, allowing audit and
re-promotion from immutable manifests.

## Limitations

- Local filesystem registry only; no shared database, locking across hosts, or
  remote model serving.
- No automatic retraining trigger, drift monitoring, or statistical
  uncertainty checks beyond the gate inputs.
- Gate thresholds are configuration values; measured latency and fixture
  metrics must be produced from real validation runs before any operational
  claim.
- The demand model fixture is synthetic and small; real-world WAPE, interval
  calibration, and latency remain unmeasured.
- Serving endpoint/feature parity and API integration are M05; no production
  forecast is claimed by this card.
