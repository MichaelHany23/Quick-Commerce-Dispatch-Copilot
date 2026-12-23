"""Tests for M04 local model registry, promotion gates, and experiment tracking."""

from __future__ import annotations

import json
import math
import re
from dataclasses import replace
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

import pytest
from dispatchiq_core.errors import DomainValidationError
from dispatchiq_core.geo import H3_RESOLUTION, point_to_h3
from dispatchiq_forecasting.dataset import (
    ForecastDatasetBundle,
    SplitConfig,
    build_rolling_origin_dataset,
)
from dispatchiq_forecasting.features import (
    BUCKET_DELTA,
    FEATURE_SCHEMA_VERSION,
    ZoneBucketObservation,
)
from dispatchiq_forecasting.lgbm import (
    LightGBMConfig,
    LightGBMDemandForecaster,
    collect_pre_golden_rows,
    evaluate_demand_models,
)
from dispatchiq_forecasting.metrics import ModelComparisonReport
from dispatchiq_forecasting.registry import (
    DEMAND_ARTIFACT_FORMAT,
    LocalExperimentTracker,
    LocalModelRegistry,
    ModelArtifactManifest,
    PromotionGateConfig,
)

ZONE_A = point_to_h3(30.0444, 31.2357, resolution=H3_RESOLUTION)
ZONE_B = point_to_h3(30.0626, 31.2497, resolution=H3_RESOLUTION)
SIM_HASH = "a" * 64
FIXED_CREATED_AT = datetime(2026, 12, 20, 10, 0, tzinfo=UTC)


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


def _synthetic_observations(num_buckets: int) -> tuple[ZoneBucketObservation, ...]:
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


@lru_cache(maxsize=1)
def _learnable_bundle() -> ForecastDatasetBundle:
    return build_rolling_origin_dataset(
        _synthetic_observations(288),
        config=_default_split_config(),
    )


def _small_config(**overrides: Any) -> LightGBMConfig:
    values: dict[str, Any] = {
        "random_seed": 31,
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


@lru_cache(maxsize=1)
def _baseline_report() -> ModelComparisonReport:
    return evaluate_demand_models(_learnable_bundle(), config=_small_config())


@lru_cache(maxsize=2)
def _fitted_demand_model(seed: int) -> LightGBMDemandForecaster:
    rows = collect_pre_golden_rows(_learnable_bundle())
    return LightGBMDemandForecaster(_small_config(random_seed=seed)).fit(rows)


def _save_demand(
    registry: LocalModelRegistry,
    model: LightGBMDemandForecaster,
    *,
    model_version: str | None = None,
    metrics: dict[str, float] | None = None,
    data_hash: str | None = None,
) -> ModelArtifactManifest:
    bundle = _learnable_bundle()
    return registry.save_demand_artifact(
        model,
        model_name="demand_lgbm",
        git_commit_sha="2440429abcdef0123456789abcdef0123456789ab",
        feature_version=bundle.feature_version,
        data_hash=bundle.data_hash if data_hash is None else data_hash,
        golden_hash=bundle.golden_hash,
        simulator_config_version=bundle.split_config.simulator_config_version,
        simulator_config_hash=bundle.split_config.simulator_config_hash,
        random_seed=model.config.random_seed,
        metrics={"golden_wape": 0.125} if metrics is None else metrics,
        created_at_utc=FIXED_CREATED_AT,
        model_version=model_version,
    )


def test_demand_artifact_round_trip_is_bit_for_bit_and_pinned(tmp_path: Path) -> None:
    registry = LocalModelRegistry(tmp_path / "registry")
    model = _fitted_demand_model(31)
    manifest = _save_demand(registry, model)

    assert manifest.artifact_format == DEMAND_ARTIFACT_FORMAT
    assert manifest.model_version == f"v1-{manifest.artifact_sha256[:12]}"
    assert manifest.created_at_utc == FIXED_CREATED_AT
    assert manifest.model_card_path == "docs/model-cards/demand-forecast-lgbm.md"
    assert manifest.artifact_sha256 == manifest.artifact_sha256.lower()
    assert len(manifest.artifact_sha256) == 64

    artifact_dir = registry.root_dir / "models" / "demand_lgbm" / manifest.model_version
    assert (artifact_dir / "manifest.json").is_file()
    assert (artifact_dir / "model_bundle.json").is_file()

    bundle_payload = json.loads((artifact_dir / "model_bundle.json").read_text("utf-8"))
    assert bundle_payload["artifact_format"] == DEMAND_ARTIFACT_FORMAT
    assert isinstance(bundle_payload["point_model"], str)
    assert bundle_payload["point_model"].lstrip().startswith("tree\nversion=")
    assert bundle_payload["config"]["random_seed"] == 31
    assert bundle_payload["zone_codes"]

    loaded_model, loaded_manifest = registry.load_pinned_demand_artifact(
        "demand_lgbm", manifest.model_version
    )
    assert loaded_manifest == manifest
    assert loaded_model.config == model.config
    assert loaded_model.is_fitted is True

    golden_rows = _learnable_bundle().golden_holdout_rows
    original_predictions = model.predict_rows(golden_rows)
    loaded_predictions = loaded_model.predict_rows(golden_rows)
    assert loaded_predictions == original_predictions
    assert loaded_model.predict_row(golden_rows[0]) == model.predict_row(golden_rows[0])


def test_corrupt_bundle_single_byte_fails_checksum_before_loading(tmp_path: Path) -> None:
    registry = LocalModelRegistry(tmp_path / "registry")
    manifest = _save_demand(registry, _fitted_demand_model(31), model_version="v-test-corrupt")
    bundle_path = (
        registry.root_dir / "models" / "demand_lgbm" / manifest.model_version / "model_bundle.json"
    )
    raw = bytearray(bundle_path.read_bytes())
    raw[len(raw) // 2] ^= 0x01
    bundle_path.write_bytes(bytes(raw))

    with pytest.raises(DomainValidationError, match="checksum mismatch"):
        registry.load_pinned_demand_artifact("demand_lgbm", manifest.model_version)

    with pytest.raises(DomainValidationError, match="missing|unreadable"):
        registry.load_pinned_demand_artifact("demand_lgbm", "v-does-not-exist")


def test_promotion_gate_pass_and_gate_failures(tmp_path: Path) -> None:
    report = _baseline_report()
    assert report.beats_baseline is True
    assert report.wape_improvement_pct >= 15.0

    passing_registry = LocalModelRegistry(tmp_path / "passing")
    candidate = _save_demand(
        passing_registry,
        _fitted_demand_model(31),
        metrics={"golden_wape": report.lightgbm_golden.wape},
    )
    decision = passing_registry.evaluate_and_promote(
        candidate,
        comparison_report=report,
        measured_latency_ms=5.0,
        gate_config=PromotionGateConfig(),
    )
    assert decision.promoted is True
    assert decision.candidate_version == candidate.model_version
    assert decision.previous_champion_version is None
    assert decision.active_champion_version == candidate.model_version
    assert decision.failed_checks == ()
    assert "Promoted" in decision.reason
    assert passing_registry.get_active_champion("demand_lgbm") == candidate

    champion_pointer = json.loads(
        (passing_registry.root_dir / "models" / "demand_lgbm" / "champion.json").read_text("utf-8")
    )
    assert champion_pointer["active_version"] == candidate.model_version
    assert champion_pointer["history"] == []

    wape_registry = LocalModelRegistry(tmp_path / "wape_fail")
    wape_candidate = _save_demand(wape_registry, _fitted_demand_model(31))
    wape_decision = wape_registry.evaluate_and_promote(
        wape_candidate,
        comparison_report=report,
        measured_latency_ms=5.0,
        gate_config=PromotionGateConfig(min_wape_improvement_pct=99.0),
    )
    assert wape_decision.promoted is False
    assert any("wape" in check for check in wape_decision.failed_checks)
    assert wape_decision.active_champion_version is None
    assert wape_registry.get_active_champion("demand_lgbm") is None

    latency_registry = LocalModelRegistry(tmp_path / "latency_fail")
    latency_candidate = _save_demand(latency_registry, _fitted_demand_model(31))
    latency_decision = latency_registry.evaluate_and_promote(
        latency_candidate,
        comparison_report=report,
        measured_latency_ms=25.0,
        gate_config=PromotionGateConfig(max_inference_latency_ms=10.0),
    )
    assert latency_decision.promoted is False
    assert any("latency" in check for check in latency_decision.failed_checks)
    assert latency_decision.active_champion_version is None
    assert latency_registry.get_active_champion("demand_lgbm") is None

    provenance_registry = LocalModelRegistry(tmp_path / "provenance_fail")
    provenance_candidate = _save_demand(
        provenance_registry,
        _fitted_demand_model(31),
        data_hash="f" * 64,
    )
    provenance_decision = provenance_registry.evaluate_and_promote(
        provenance_candidate,
        comparison_report=report,
        measured_latency_ms=5.0,
        gate_config=PromotionGateConfig(),
    )
    assert provenance_decision.promoted is False
    assert "data_hash_mismatch" in provenance_decision.failed_checks
    assert provenance_registry.get_active_champion("demand_lgbm") is None


def test_champion_comparison_gate_rejects_non_improving_candidate(tmp_path: Path) -> None:
    registry = LocalModelRegistry(tmp_path / "registry")
    report = _baseline_report()
    champion = _save_demand(
        registry,
        _fitted_demand_model(31),
        metrics={"golden_wape": report.lightgbm_golden.wape},
    )
    first_decision = registry.evaluate_and_promote(
        champion,
        comparison_report=report,
        measured_latency_ms=4.0,
        gate_config=PromotionGateConfig(),
    )
    assert first_decision.promoted is True

    challenger = _save_demand(
        registry,
        _fitted_demand_model(32),
        metrics={"golden_wape": report.lightgbm_golden.wape},
    )
    assert challenger.model_version != champion.model_version
    rejected = registry.evaluate_and_promote(
        challenger,
        comparison_report=report,
        measured_latency_ms=4.0,
        gate_config=PromotionGateConfig(require_beat_champion=True),
    )
    assert rejected.promoted is False
    assert rejected.failed_checks == ("champion_gate_failed",)
    assert rejected.previous_champion_version == champion.model_version
    assert rejected.active_champion_version == champion.model_version
    assert "Not promoted" in rejected.reason
    assert registry.get_active_champion("demand_lgbm") == champion


def test_rollback_restores_immediately_preceding_champion(tmp_path: Path) -> None:
    registry = LocalModelRegistry(tmp_path / "registry")
    report = _baseline_report()
    first = _save_demand(
        registry,
        _fitted_demand_model(31),
        metrics={"golden_wape": 0.5},
    )
    first_decision = registry.evaluate_and_promote(
        first,
        comparison_report=report,
        measured_latency_ms=4.0,
        gate_config=PromotionGateConfig(),
    )
    assert first_decision.promoted is True

    second = _save_demand(
        registry,
        _fitted_demand_model(32),
        metrics={"golden_wape": report.lightgbm_golden.wape},
    )
    assert second.model_version != first.model_version
    second_decision = registry.evaluate_and_promote(
        second,
        comparison_report=report,
        measured_latency_ms=4.0,
        gate_config=PromotionGateConfig(),
    )
    assert second_decision.promoted is True
    assert second_decision.previous_champion_version == first.model_version
    assert registry.get_active_champion("demand_lgbm") == second

    pointer = json.loads(
        (registry.root_dir / "models" / "demand_lgbm" / "champion.json").read_text("utf-8")
    )
    assert pointer["active_version"] == second.model_version
    assert pointer["history"] == [first.model_version]

    restored = registry.rollback_champion("demand_lgbm")
    assert restored == first.model_version
    assert registry.get_active_champion("demand_lgbm") == first

    with pytest.raises(DomainValidationError, match="No prior champion"):
        registry.rollback_champion("demand_lgbm")
    with pytest.raises(DomainValidationError, match="No active champion"):
        registry.rollback_champion("missing_model")


def test_local_experiment_tracker_writes_reproducible_json_run(tmp_path: Path) -> None:
    tracking_dir = tmp_path / "mlruns"
    tracker = LocalExperimentTracker(tracking_dir)
    report = _baseline_report()
    params: dict[str, Any] = {
        "learning_rate": 0.1,
        "n_estimators": 40,
        "random_seed": 31,
        "data_hash": "b" * 64,
        "golden_hash": "c" * 64,
        "feature_version": FEATURE_SCHEMA_VERSION,
        "simulator_config_version": 1,
        "simulator_config_hash": SIM_HASH,
        "nested": {"num_leaves": 15, "tags": ["a", "b"]},
    }
    metrics = {
        "golden_wape": report.lightgbm_golden.wape,
        "golden_mae": report.lightgbm_golden.mae,
        "wape_improvement_pct": report.wape_improvement_pct,
    }
    tags = {"model_name": "demand_lgbm", "artifact_format": DEMAND_ARTIFACT_FORMAT}
    artifact_paths = [
        "models/demand_lgbm/v1-example/manifest.json",
        "models/demand_lgbm/v1-example/model_bundle.json",
    ]

    first_path = tracker.log_run(
        experiment_name="demand_forecast",
        run_name="seed-31-lightgbm",
        params=params,
        metrics=metrics,
        tags=tags,
        artifact_paths=artifact_paths,
    )
    assert first_path.is_file()
    assert first_path.parent == tracking_dir / "demand_forecast"
    assert first_path.suffix == ".json"

    record = json.loads(first_path.read_text("utf-8"))
    assert record["schema_version"] == 1
    assert record["run_id"] == first_path.stem
    assert record["experiment_name"] == "demand_forecast"
    assert record["run_name"] == "seed-31-lightgbm"
    assert re.fullmatch(r"[0-9a-f]{7,64}", record["git_commit_sha"])
    assert record["params"] == params
    assert record["metrics"]["golden_wape"] == pytest.approx(report.lightgbm_golden.wape)
    assert record["metrics"]["golden_mae"] == pytest.approx(report.lightgbm_golden.mae)
    assert record["tags"] == tags
    assert record["artifact_paths"] == artifact_paths
    assert record["hashes"]["data_hash"] == "b" * 64
    assert record["hashes"]["golden_hash"] == "c" * 64
    assert record["hashes"]["feature_version"] == FEATURE_SCHEMA_VERSION
    assert record["hashes"]["simulator_config_hash"] == SIM_HASH
    assert record["data_hash"] == "b" * 64
    assert record["feature_version"] == FEATURE_SCHEMA_VERSION

    repeated_path = tracker.log_run(
        experiment_name="demand_forecast",
        run_name="seed-31-lightgbm",
        params=params,
        metrics=metrics,
        tags=tags,
        artifact_paths=artifact_paths,
    )
    assert repeated_path == first_path
    assert repeated_path.read_bytes() == first_path.read_bytes()

    changed_path = tracker.log_run(
        experiment_name="demand_forecast",
        run_name="seed-32-lightgbm",
        params={**params, "random_seed": 32},
        metrics=metrics,
        tags=tags,
        artifact_paths=artifact_paths,
    )
    assert changed_path != first_path
    assert changed_path.is_file()


def test_registry_and_tracker_validation_errors(tmp_path: Path) -> None:
    registry = LocalModelRegistry(tmp_path / "registry")
    model = _fitted_demand_model(31)
    manifest = _save_demand(registry, model)

    with pytest.raises(DomainValidationError):
        replace(manifest, data_hash="not-a-sha256")
    with pytest.raises(DomainValidationError):
        replace(manifest, golden_hash="A" * 64)
    with pytest.raises(DomainValidationError):
        replace(manifest, created_at_utc=datetime(2026, 12, 20, 10, 0))
    with pytest.raises(DomainValidationError):
        replace(manifest, metrics={"golden_wape": math.nan})
    with pytest.raises(DomainValidationError):
        replace(manifest, random_seed=-1)

    with pytest.raises(DomainValidationError):
        PromotionGateConfig(min_wape_improvement_pct=-1.0)
    with pytest.raises(DomainValidationError):
        PromotionGateConfig(max_inference_latency_ms=math.inf)
    with pytest.raises(DomainValidationError):
        PromotionGateConfig(require_beat_champion="yes")  # type: ignore[arg-type]

    with pytest.raises(DomainValidationError):
        registry.save_demand_artifact(
            LightGBMDemandForecaster(_small_config()),  # unfitted
            model_name="demand_lgbm",
            git_commit_sha="2440429",
            feature_version=FEATURE_SCHEMA_VERSION,
            data_hash="a" * 64,
            golden_hash="b" * 64,
            simulator_config_version=1,
            simulator_config_hash=SIM_HASH,
            random_seed=31,
            metrics={"golden_wape": 0.1},
        )

    tracker = LocalExperimentTracker(tmp_path / "mlruns")
    with pytest.raises(DomainValidationError):
        tracker.log_run(
            experiment_name="../escape",
            run_name="bad",
            params={},
            metrics={},
            tags={},
        )
    with pytest.raises(DomainValidationError):
        tracker.log_run(
            experiment_name="demand_forecast",
            run_name="bad",
            params={},
            metrics={"golden_wape": math.nan},
            tags={},
        )
