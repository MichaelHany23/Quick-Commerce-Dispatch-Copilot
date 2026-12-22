"""Chronological rolling-origin validation splits, golden holdout, and dataset hashing."""

from __future__ import annotations

import hashlib
import json
from bisect import bisect_left
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from dispatchiq_core.errors import DomainValidationError
from dispatchiq_core.geo import H3_RESOLUTION

from dispatchiq_forecasting.features import (
    BUCKET_DELTA,
    BUCKET_MINUTES,
    FEATURE_SCHEMA_VERSION,
    DemandFeatureRow,
    ZoneBucketObservation,
    build_feature_row,
    format_utc_iso,
    require_aligned_bucket_utc,
    validate_horizon_minutes,
)

DEFAULT_HORIZONS_MINUTES: tuple[int, ...] = (15, 60, 120, 240)
MIN_ROLLING_FOLDS = 4
_HEX_LOWER_CHARS = frozenset("0123456789abcdef")


def _require_positive_int(value: Any, *, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise DomainValidationError(
            f"{field_name} must be a positive integer",
            details={"field": field_name, "value": value},
        )
    return int(value)


def _require_non_negative_int(value: Any, *, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise DomainValidationError(
            f"{field_name} must be a non-negative integer",
            details={"field": field_name, "value": value},
        )
    return int(value)


def _validate_sha256_hex(value: Any, *, field_name: str) -> str:
    if (
        not isinstance(value, str)
        or len(value) != 64
        or any(c not in _HEX_LOWER_CHARS for c in value)
    ):
        raise DomainValidationError(
            f"{field_name} must be a 64-character lowercase hexadecimal SHA-256 digest",
            details={"field": field_name, "value": value},
        )
    return value


def _sha256_canonical_json(payload: dict[str, Any]) -> str:
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True)
class DatasetRow:
    """Paired leakage-safe feature vector and observed target bucket order count."""

    features: DemandFeatureRow
    label_bucket_start: datetime
    label_order_count: int

    def __post_init__(self) -> None:
        if not isinstance(self.features, DemandFeatureRow):
            raise DomainValidationError(
                f"features must be a DemandFeatureRow, got {type(self.features).__name__}"
            )
        aligned_label_bucket = require_aligned_bucket_utc(
            self.label_bucket_start, field_name="label_bucket_start"
        )
        object.__setattr__(self, "label_bucket_start", aligned_label_bucket)
        _require_non_negative_int(self.label_order_count, field_name="label_order_count")

        if aligned_label_bucket < self.features.as_of:
            raise DomainValidationError(
                "label_bucket_start cannot precede features.as_of",
                details={
                    "as_of": format_utc_iso(self.features.as_of),
                    "label_bucket_start": format_utc_iso(aligned_label_bucket),
                },
            )
        if aligned_label_bucket != self.features.target_bucket_start:
            raise DomainValidationError(
                "label_bucket_start must match features.target_bucket_start",
                details={
                    "label_bucket_start": format_utc_iso(aligned_label_bucket),
                    "target_bucket_start": format_utc_iso(self.features.target_bucket_start),
                },
            )

    def to_canonical_dict(self) -> dict[str, Any]:
        """Return canonical JSON-serializable representation for deterministic hashing."""
        return {
            "features": self.features.to_canonical_dict(),
            "label_bucket_start": format_utc_iso(self.label_bucket_start),
            "label_order_count": self.label_order_count,
        }


@dataclass(frozen=True)
class SplitFold:
    """Single chronological expanding-window rolling-origin train/validation fold."""

    fold_index: int
    train_start_utc: datetime
    train_end_utc: datetime
    val_start_utc: datetime
    val_end_utc: datetime
    train_rows: tuple[DatasetRow, ...]
    val_rows: tuple[DatasetRow, ...]

    def __post_init__(self) -> None:
        _require_non_negative_int(self.fold_index, field_name="fold_index")
        train_start = require_aligned_bucket_utc(self.train_start_utc, field_name="train_start_utc")
        train_end = require_aligned_bucket_utc(self.train_end_utc, field_name="train_end_utc")
        val_start = require_aligned_bucket_utc(self.val_start_utc, field_name="val_start_utc")
        val_end = require_aligned_bucket_utc(self.val_end_utc, field_name="val_end_utc")

        object.__setattr__(self, "train_start_utc", train_start)
        object.__setattr__(self, "train_end_utc", train_end)
        object.__setattr__(self, "val_start_utc", val_start)
        object.__setattr__(self, "val_end_utc", val_end)

        if not (train_start < train_end <= val_start < val_end):
            raise DomainValidationError(
                "Fold boundaries must satisfy train_start_utc < train_end_utc <= "
                "val_start_utc < val_end_utc",
                details={
                    "fold_index": self.fold_index,
                    "train_start_utc": format_utc_iso(train_start),
                    "train_end_utc": format_utc_iso(train_end),
                    "val_start_utc": format_utc_iso(val_start),
                    "val_end_utc": format_utc_iso(val_end),
                },
            )

        object.__setattr__(self, "train_rows", tuple(self.train_rows))
        object.__setattr__(self, "val_rows", tuple(self.val_rows))

        for row in self.train_rows:
            if not isinstance(row, DatasetRow):
                raise DomainValidationError("train_rows must contain DatasetRow instances")
            if row.features.as_of < train_start or row.label_bucket_start >= train_end:
                raise DomainValidationError(
                    "Train row violates [train_start_utc, train_end_utc) causal boundary",
                    details={
                        "fold_index": self.fold_index,
                        "as_of": format_utc_iso(row.features.as_of),
                        "label_bucket_start": format_utc_iso(row.label_bucket_start),
                        "train_end_utc": format_utc_iso(train_end),
                    },
                )

        for row in self.val_rows:
            if not isinstance(row, DatasetRow):
                raise DomainValidationError("val_rows must contain DatasetRow instances")
            if row.features.as_of < val_start or row.label_bucket_start >= val_end:
                raise DomainValidationError(
                    "Validation row violates [val_start_utc, val_end_utc) causal boundary",
                    details={
                        "fold_index": self.fold_index,
                        "as_of": format_utc_iso(row.features.as_of),
                        "label_bucket_start": format_utc_iso(row.label_bucket_start),
                        "val_start_utc": format_utc_iso(val_start),
                        "val_end_utc": format_utc_iso(val_end),
                    },
                )


@dataclass(frozen=True)
class SplitConfig:
    """Versioned configuration for rolling-origin validation folds and golden holdout."""

    min_train_buckets: int
    val_window_buckets: int
    golden_holdout_buckets: int
    step_buckets: int
    simulator_config_version: int
    simulator_config_hash: str
    num_rolling_folds: int = MIN_ROLLING_FOLDS
    horizons_minutes: tuple[int, ...] = DEFAULT_HORIZONS_MINUTES

    def __post_init__(self) -> None:
        _require_positive_int(self.min_train_buckets, field_name="min_train_buckets")
        _require_positive_int(self.val_window_buckets, field_name="val_window_buckets")
        _require_positive_int(self.golden_holdout_buckets, field_name="golden_holdout_buckets")
        _require_positive_int(self.step_buckets, field_name="step_buckets")
        _require_positive_int(self.simulator_config_version, field_name="simulator_config_version")
        _validate_sha256_hex(self.simulator_config_hash, field_name="simulator_config_hash")

        if (
            isinstance(self.num_rolling_folds, bool)
            or not isinstance(self.num_rolling_folds, int)
            or self.num_rolling_folds < MIN_ROLLING_FOLDS
        ):
            raise DomainValidationError(
                f"num_rolling_folds must be an integer >= {MIN_ROLLING_FOLDS}",
                details={"num_rolling_folds": self.num_rolling_folds},
            )

        if isinstance(self.horizons_minutes, str | bytes) or not isinstance(
            self.horizons_minutes, Sequence
        ):
            raise DomainValidationError("horizons_minutes must be a non-empty sequence of ints")

        raw_horizons = tuple(validate_horizon_minutes(h) for h in self.horizons_minutes)
        if not raw_horizons:
            raise DomainValidationError("horizons_minutes cannot be empty")
        if len(set(raw_horizons)) != len(raw_horizons):
            raise DomainValidationError(
                "horizons_minutes cannot contain duplicates",
                details={"horizons_minutes": raw_horizons},
            )
        object.__setattr__(self, "horizons_minutes", tuple(sorted(raw_horizons)))

    def to_canonical_dict(self) -> dict[str, Any]:
        """Return canonical JSON-serializable configuration dictionary."""
        return {
            "golden_holdout_buckets": self.golden_holdout_buckets,
            "horizons_minutes": list(self.horizons_minutes),
            "min_train_buckets": self.min_train_buckets,
            "num_rolling_folds": self.num_rolling_folds,
            "simulator_config_hash": self.simulator_config_hash,
            "simulator_config_version": self.simulator_config_version,
            "step_buckets": self.step_buckets,
            "val_window_buckets": self.val_window_buckets,
        }


@dataclass(frozen=True)
class ForecastDatasetBundle:
    """Immutable leakage-safe rolling-origin dataset bundle with versioned hashes."""

    feature_version: int
    split_config: SplitConfig
    folds: tuple[SplitFold, ...]
    golden_holdout_rows: tuple[DatasetRow, ...]
    golden_start_utc: datetime
    golden_end_utc: datetime
    data_hash: str
    golden_hash: str

    def __post_init__(self) -> None:
        if (
            isinstance(self.feature_version, bool)
            or not isinstance(self.feature_version, int)
            or self.feature_version != FEATURE_SCHEMA_VERSION
        ):
            raise DomainValidationError(
                f"feature_version must equal {FEATURE_SCHEMA_VERSION}",
                details={"feature_version": self.feature_version},
            )
        if not isinstance(self.split_config, SplitConfig):
            raise DomainValidationError("split_config must be a SplitConfig instance")

        golden_start = require_aligned_bucket_utc(
            self.golden_start_utc, field_name="golden_start_utc"
        )
        golden_end = require_aligned_bucket_utc(self.golden_end_utc, field_name="golden_end_utc")
        object.__setattr__(self, "golden_start_utc", golden_start)
        object.__setattr__(self, "golden_end_utc", golden_end)
        if golden_start >= golden_end:
            raise DomainValidationError("golden_start_utc must precede golden_end_utc")

        folds = tuple(self.folds)
        object.__setattr__(self, "folds", folds)
        if len(folds) < MIN_ROLLING_FOLDS or len(folds) != self.split_config.num_rolling_folds:
            raise DomainValidationError(
                "folds count must match split_config.num_rolling_folds (>= 4)"
            )

        for idx, fold in enumerate(folds):
            if not isinstance(fold, SplitFold):
                raise DomainValidationError("folds must contain SplitFold instances")
            if fold.fold_index != idx:
                raise DomainValidationError(f"Expected fold_index {idx}, got {fold.fold_index}")
            if fold.val_end_utc > golden_start:
                raise DomainValidationError(
                    "Validation fold cannot overlap golden holdout window",
                    details={
                        "fold_index": fold.fold_index,
                        "val_end_utc": format_utc_iso(fold.val_end_utc),
                        "golden_start_utc": format_utc_iso(golden_start),
                    },
                )
            if idx > 0:
                prev = folds[idx - 1]
                if not (
                    prev.train_end_utc < fold.train_end_utc
                    and prev.val_start_utc < fold.val_start_utc
                    and prev.val_end_utc < fold.val_end_utc
                ):
                    raise DomainValidationError(
                        "Rolling folds must advance strictly forward in time"
                    )

        golden_rows = tuple(self.golden_holdout_rows)
        object.__setattr__(self, "golden_holdout_rows", golden_rows)
        for row in golden_rows:
            if not isinstance(row, DatasetRow):
                raise DomainValidationError("golden_holdout_rows must contain DatasetRow instances")
            if row.features.as_of < golden_start or row.label_bucket_start >= golden_end:
                raise DomainValidationError(
                    "Golden holdout row violates [golden_start_utc, golden_end_utc) boundary",
                    details={
                        "as_of": format_utc_iso(row.features.as_of),
                        "label_bucket_start": format_utc_iso(row.label_bucket_start),
                        "golden_start_utc": format_utc_iso(golden_start),
                        "golden_end_utc": format_utc_iso(golden_end),
                    },
                )

        _validate_sha256_hex(self.data_hash, field_name="data_hash")
        _validate_sha256_hex(self.golden_hash, field_name="golden_hash")


def build_rolling_origin_dataset(
    observations: Sequence[ZoneBucketObservation],
    *,
    config: SplitConfig,
) -> ForecastDatasetBundle:
    """Build >= 4 leakage-safe rolling-origin validation folds plus a fixed golden holdout.

    Every offline row is constructed via `build_feature_row` using only observations
    strictly prior to `as_of`, guaranteeing offline/serving feature parity.
    """
    if not isinstance(config, SplitConfig):
        raise DomainValidationError(
            f"config must be a SplitConfig instance, got {type(config).__name__}"
        )
    if not observations:
        raise DomainValidationError("observations cannot be empty")

    seen_keys: set[tuple[str, datetime]] = set()
    validated_obs: list[ZoneBucketObservation] = []
    for obs in observations:
        if not isinstance(obs, ZoneBucketObservation):
            raise DomainValidationError(f"Expected ZoneBucketObservation, got {type(obs).__name__}")
        if obs.h3_resolution != H3_RESOLUTION:
            raise DomainValidationError(
                f"Observation h3_resolution {obs.h3_resolution} does not match {H3_RESOLUTION}"
            )
        key = (obs.zone_id, obs.bucket_start)
        if key in seen_keys:
            raise DomainValidationError(
                f"Duplicate observation for zone {obs.zone_id} at "
                f"{format_utc_iso(obs.bucket_start)}",
                details={
                    "zone_id": obs.zone_id,
                    "bucket_start": format_utc_iso(obs.bucket_start),
                },
            )
        seen_keys.add(key)
        validated_obs.append(obs)

    sorted_obs = sorted(validated_obs, key=lambda item: (item.bucket_start, item.zone_id))
    if not any(item.is_observed for item in sorted_obs):
        raise DomainValidationError("observations must include at least one observed bucket")

    timeline_start_utc = sorted_obs[0].bucket_start
    timeline_end_utc = sorted_obs[-1].bucket_start + BUCKET_DELTA
    total_buckets = (timeline_end_utc - timeline_start_utc) // BUCKET_DELTA

    required_buckets = (
        config.min_train_buckets
        + (config.num_rolling_folds - 1) * config.step_buckets
        + config.val_window_buckets
        + config.golden_holdout_buckets
    )
    if total_buckets < required_buckets:
        raise DomainValidationError(
            f"Insufficient observation history: {total_buckets} buckets available, "
            f"at least {required_buckets} required for {config.num_rolling_folds} rolling folds "
            f"plus golden holdout",
            details={
                "total_buckets": total_buckets,
                "required_buckets": required_buckets,
                "num_rolling_folds": config.num_rolling_folds,
            },
        )

    zone_history: dict[str, list[ZoneBucketObservation]] = {}
    for obs in sorted_obs:
        zone_history.setdefault(obs.zone_id, []).append(obs)

    zone_bucket_times: dict[str, list[datetime]] = {
        zone_id: [item.bucket_start for item in items] for zone_id, items in zone_history.items()
    }
    sorted_zones = sorted(zone_history)

    row_cache: dict[tuple[str, datetime, int], DatasetRow] = {}

    def _get_or_build_row(
        zone_id: str,
        as_of: datetime,
        horizon_minutes: int,
        label_obs: ZoneBucketObservation,
    ) -> DatasetRow:
        cache_key = (zone_id, as_of, horizon_minutes)
        cached = row_cache.get(cache_key)
        if cached is not None:
            return cached

        z_obs = zone_history[zone_id]
        z_times = zone_bucket_times[zone_id]
        cutoff_idx = bisect_left(z_times, as_of)
        features = build_feature_row(
            z_obs[:cutoff_idx],
            zone_id=zone_id,
            as_of=as_of,
            horizon_minutes=horizon_minutes,
            h3_resolution=label_obs.h3_resolution,
        )
        dataset_row = DatasetRow(
            features=features,
            label_bucket_start=label_obs.bucket_start,
            label_order_count=label_obs.order_count,
        )
        row_cache[cache_key] = dataset_row
        return dataset_row

    def _build_window_rows(
        window_start_utc: datetime,
        window_end_utc: datetime,
    ) -> tuple[DatasetRow, ...]:
        rows: list[DatasetRow] = []
        for zone_id in sorted_zones:
            z_obs = zone_history[zone_id]
            z_times = zone_bucket_times[zone_id]
            start_idx = bisect_left(z_times, window_start_utc)
            end_idx = bisect_left(z_times, window_end_utc)
            for label_obs in z_obs[start_idx:end_idx]:
                if not label_obs.is_observed:
                    continue
                for horizon_minutes in config.horizons_minutes:
                    offset = timedelta(minutes=horizon_minutes - BUCKET_MINUTES)
                    as_of = label_obs.bucket_start - offset
                    if as_of < window_start_utc:
                        continue
                    rows.append(
                        _get_or_build_row(
                            zone_id=zone_id,
                            as_of=as_of,
                            horizon_minutes=horizon_minutes,
                            label_obs=label_obs,
                        )
                    )
        rows.sort(
            key=lambda item: (
                item.features.as_of,
                item.features.zone_id,
                item.features.horizon_minutes,
            )
        )
        return tuple(rows)

    golden_end_utc = timeline_end_utc
    golden_start_utc = golden_end_utc - config.golden_holdout_buckets * BUCKET_DELTA

    folds: list[SplitFold] = []
    for fold_index in range(config.num_rolling_folds):
        steps_from_last = config.num_rolling_folds - 1 - fold_index
        val_end_utc = golden_start_utc - steps_from_last * config.step_buckets * BUCKET_DELTA
        val_start_utc = val_end_utc - config.val_window_buckets * BUCKET_DELTA
        train_start_utc = timeline_start_utc
        train_end_utc = val_start_utc

        train_rows = _build_window_rows(train_start_utc, train_end_utc)
        val_rows = _build_window_rows(val_start_utc, val_end_utc)
        if not train_rows or not val_rows:
            raise DomainValidationError(
                f"Fold {fold_index} produced an empty train or validation split; "
                "increase window sizes or observed bucket coverage",
                details={
                    "fold_index": fold_index,
                    "train_row_count": len(train_rows),
                    "val_row_count": len(val_rows),
                },
            )
        folds.append(
            SplitFold(
                fold_index=fold_index,
                train_start_utc=train_start_utc,
                train_end_utc=train_end_utc,
                val_start_utc=val_start_utc,
                val_end_utc=val_end_utc,
                train_rows=train_rows,
                val_rows=val_rows,
            )
        )

    golden_holdout_rows = _build_window_rows(golden_start_utc, golden_end_utc)
    if not golden_holdout_rows:
        raise DomainValidationError(
            "Golden holdout window produced zero rows; increase golden_holdout_buckets "
            "or observed bucket coverage",
            details={
                "golden_start_utc": format_utc_iso(golden_start_utc),
                "golden_end_utc": format_utc_iso(golden_end_utc),
            },
        )

    data_hash = _sha256_canonical_json(
        {
            "feature_version": FEATURE_SCHEMA_VERSION,
            "observations": [obs.to_canonical_dict() for obs in sorted_obs],
            "split_config": config.to_canonical_dict(),
        }
    )
    golden_hash = _sha256_canonical_json(
        {
            "feature_version": FEATURE_SCHEMA_VERSION,
            "golden_end_utc": format_utc_iso(golden_end_utc),
            "golden_holdout_rows": [row.to_canonical_dict() for row in golden_holdout_rows],
            "golden_start_utc": format_utc_iso(golden_start_utc),
        }
    )

    return ForecastDatasetBundle(
        feature_version=FEATURE_SCHEMA_VERSION,
        split_config=config,
        folds=tuple(folds),
        golden_holdout_rows=golden_holdout_rows,
        golden_start_utc=golden_start_utc,
        golden_end_utc=golden_end_utc,
        data_hash=data_hash,
        golden_hash=golden_hash,
    )
