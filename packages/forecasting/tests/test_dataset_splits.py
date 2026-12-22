"""Unit tests for M01 rolling-origin validation folds, golden holdout, and parity."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

import pytest
from dispatchiq_core.errors import DomainValidationError
from dispatchiq_core.geo import H3_RESOLUTION, point_to_h3
from dispatchiq_forecasting.dataset import (
    SplitConfig,
    build_rolling_origin_dataset,
)
from dispatchiq_forecasting.features import (
    BUCKET_DELTA,
    FEATURE_SCHEMA_VERSION,
    ZoneBucketObservation,
    build_feature_row,
)

ZONE_A = point_to_h3(30.0444, 31.2357, resolution=H3_RESOLUTION)
ZONE_B = point_to_h3(30.0626, 31.2497, resolution=H3_RESOLUTION)
SIM_HASH = "a" * 64


def _build_synthetic_observations(
    *,
    num_buckets: int,
    start_utc: datetime = datetime(2026, 12, 1, 0, 0, tzinfo=UTC),
) -> tuple[ZoneBucketObservation, ...]:
    rows: list[ZoneBucketObservation] = []
    for step in range(num_buckets):
        bucket_start = start_utc + step * BUCKET_DELTA
        for zone_idx, zone_id in enumerate((ZONE_A, ZONE_B)):
            order_count = (step * 3 + zone_idx * 5) % 9
            rows.append(
                ZoneBucketObservation(
                    zone_id=zone_id,
                    h3_resolution=H3_RESOLUTION,
                    bucket_start=bucket_start,
                    order_count=order_count,
                    total_weight_g=order_count * 950,
                    is_observed=True,
                )
            )
    return tuple(rows)


def _default_test_split_config(num_rolling_folds: int = 4) -> SplitConfig:
    return SplitConfig(
        min_train_buckets=32,
        val_window_buckets=16,
        golden_holdout_buckets=16,
        step_buckets=16,
        simulator_config_version=1,
        simulator_config_hash=SIM_HASH,
        num_rolling_folds=num_rolling_folds,
        horizons_minutes=(15, 60, 120, 240),
    )


def test_rolling_origin_produces_four_chronological_folds_and_golden_holdout() -> None:
    # Required buckets: 32 + 3*16 + 16 + 16 = 112 buckets; generate 128 buckets (32h).
    observations = _build_synthetic_observations(num_buckets=128)
    config = _default_test_split_config(num_rolling_folds=4)

    bundle = build_rolling_origin_dataset(observations, config=config)

    assert bundle.feature_version == FEATURE_SCHEMA_VERSION
    assert len(bundle.folds) == 4
    assert len(bundle.golden_holdout_rows) > 0
    assert len(bundle.data_hash) == 64
    assert len(bundle.golden_hash) == 64

    # Verify chronological ordering and strict zero-overlap across train / val / golden.
    for idx, fold in enumerate(bundle.folds):
        assert fold.fold_index == idx
        assert fold.train_start_utc < fold.train_end_utc <= fold.val_start_utc < fold.val_end_utc
        assert fold.val_end_utc <= bundle.golden_start_utc < bundle.golden_end_utc
        assert len(fold.train_rows) > 0
        assert len(fold.val_rows) > 0

        for row in fold.train_rows:
            assert fold.train_start_utc <= row.features.as_of <= row.label_bucket_start
            assert row.label_bucket_start < fold.train_end_utc <= fold.val_start_utc

        for row in fold.val_rows:
            assert fold.val_start_utc <= row.features.as_of <= row.label_bucket_start
            assert row.label_bucket_start < fold.val_end_utc <= bundle.golden_start_utc

        if idx > 0:
            prev = bundle.folds[idx - 1]
            assert prev.train_end_utc < fold.train_end_utc
            assert prev.val_start_utc < fold.val_start_utc
            assert prev.val_end_utc < fold.val_end_utc

    for row in bundle.golden_holdout_rows:
        assert bundle.golden_start_utc <= row.features.as_of <= row.label_bucket_start
        assert row.label_bucket_start < bundle.golden_end_utc


def test_offline_dataset_features_match_online_serving_build_feature_row_parity() -> None:
    observations = _build_synthetic_observations(num_buckets=116)
    config = _default_test_split_config(num_rolling_folds=4)
    bundle = build_rolling_origin_dataset(observations, config=config)

    obs_by_zone: dict[str, list[ZoneBucketObservation]] = {ZONE_A: [], ZONE_B: []}
    for obs in observations:
        obs_by_zone[obs.zone_id].append(obs)

    # Sample every row in validation folds and golden holdout and verify exact parity
    # with calling build_feature_row directly on truncated (< as_of) history.
    rows_to_verify = [
        *(row for fold in bundle.folds for row in fold.val_rows),
        *bundle.golden_holdout_rows,
    ]
    assert len(rows_to_verify) > 0

    for dataset_row in rows_to_verify:
        feat = dataset_row.features
        truncated_history = [
            obs for obs in obs_by_zone[feat.zone_id] if obs.bucket_start < feat.as_of
        ]
        if truncated_history:
            assert max(obs.bucket_start for obs in truncated_history) < feat.as_of
        assert feat.as_of <= dataset_row.label_bucket_start

        serving_row = build_feature_row(
            truncated_history,
            zone_id=feat.zone_id,
            as_of=feat.as_of,
            horizon_minutes=feat.horizon_minutes,
        )
        assert feat == serving_row


def test_mutating_golden_or_future_val_buckets_never_leaks_into_earlier_folds() -> None:
    observations = _build_synthetic_observations(num_buckets=120)
    config = _default_test_split_config(num_rolling_folds=4)
    baseline_bundle = build_rolling_origin_dataset(observations, config=config)

    # Spike every observation in the golden holdout window; all 4 folds must stay identical.
    spiked_golden_obs = tuple(
        replace(obs, order_count=99_999, total_weight_g=99_999_000)
        if obs.bucket_start >= baseline_bundle.golden_start_utc
        else obs
        for obs in observations
    )
    spiked_bundle = build_rolling_origin_dataset(spiked_golden_obs, config=config)

    assert spiked_bundle.folds == baseline_bundle.folds
    assert spiked_bundle.data_hash != baseline_bundle.data_hash
    assert spiked_bundle.golden_hash != baseline_bundle.golden_hash


def test_hashes_are_deterministic_and_sensitive_to_data_and_config_changes() -> None:
    observations = _build_synthetic_observations(num_buckets=116)
    config = _default_test_split_config(num_rolling_folds=4)

    bundle_1 = build_rolling_origin_dataset(observations, config=config)
    bundle_reversed = build_rolling_origin_dataset(tuple(reversed(observations)), config=config)
    assert bundle_1.data_hash == bundle_reversed.data_hash
    assert bundle_1.golden_hash == bundle_reversed.golden_hash

    updated_config = replace(config, simulator_config_version=2)
    bundle_cfg_changed = build_rolling_origin_dataset(observations, config=updated_config)
    assert bundle_cfg_changed.data_hash != bundle_1.data_hash
    # Golden holdout rows themselves did not change when only simulator_config_version changed.
    assert bundle_cfg_changed.golden_hash == bundle_1.golden_hash


def test_insufficient_history_and_invalid_split_configs_raise_domain_validation_error() -> None:
    config = _default_test_split_config(num_rolling_folds=4)
    # Needs 32 + 3*16 + 16 + 16 = 112 buckets; provide 111 buckets.
    too_short_obs = _build_synthetic_observations(num_buckets=111)

    with pytest.raises(DomainValidationError):
        build_rolling_origin_dataset(too_short_obs, config=config)

    with pytest.raises(DomainValidationError):
        SplitConfig(
            min_train_buckets=32,
            val_window_buckets=16,
            golden_holdout_buckets=16,
            step_buckets=16,
            simulator_config_version=1,
            simulator_config_hash=SIM_HASH,
            num_rolling_folds=3,  # fewer than 4 folds rejected
        )

    with pytest.raises(DomainValidationError):
        SplitConfig(
            min_train_buckets=32,
            val_window_buckets=16,
            golden_holdout_buckets=16,
            step_buckets=16,
            simulator_config_version=1,
            simulator_config_hash="INVALID_NOT_64_HEX",
        )
