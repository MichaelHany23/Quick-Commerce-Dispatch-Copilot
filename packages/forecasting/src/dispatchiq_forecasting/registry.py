"""Local-first model artifacts, experiment tracking, and promotion gates.

This module intentionally avoids heavy tracking infrastructure and unsafe
pickle serialization. Demand LightGBM models are stored as deterministic JSON
bundles of native LightGBM booster strings with a SHA-256 checksum recorded in
the immutable artifact manifest.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import subprocess
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from numbers import Real
from pathlib import Path
from typing import Any

import lightgbm as lgb
from dispatchiq_core.errors import DomainValidationError

from dispatchiq_forecasting.lgbm import (
    FEATURE_NAMES,
    LightGBMConfig,
    LightGBMDemandForecaster,
)
from dispatchiq_forecasting.metrics import ModelComparisonReport

DEMAND_ARTIFACT_FORMAT = "lightgbm_bundle_v1"
DEFAULT_DEMAND_MODEL_CARD_PATH = "docs/model-cards/demand-forecast-lgbm.md"
_HEX_LOWER_CHARS = frozenset("0123456789abcdef")
_CONFIG_FIELDS: tuple[str, ...] = (
    "random_seed",
    "n_estimators",
    "learning_rate",
    "num_leaves",
    "min_child_samples",
    "n_jobs",
    "lower_quantile",
    "upper_quantile",
)
_MANIFEST_FIELDS = frozenset(
    {
        "model_name",
        "model_version",
        "artifact_format",
        "created_at_utc",
        "git_commit_sha",
        "feature_version",
        "data_hash",
        "golden_hash",
        "simulator_config_version",
        "simulator_config_hash",
        "random_seed",
        "metrics",
        "artifact_sha256",
        "model_card_path",
    }
)
_BUNDLE_FIELDS = frozenset(
    {
        "artifact_format",
        "feature_names",
        "zone_codes",
        "config",
        "point_model",
        "lower_model",
        "upper_model",
    }
)
_TRACKED_HASH_KEYS: tuple[str, ...] = (
    "data_hash",
    "golden_hash",
    "feature_version",
    "simulator_config_version",
    "simulator_config_hash",
    "artifact_sha256",
    "model_version",
)
_CHAMPION_SCHEMA_VERSION = 1
_RUN_SCHEMA_VERSION = 1


def _require_non_empty_str(value: Any, *, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise DomainValidationError(
            f"{field_name} must be a non-empty string",
            details={"field": field_name, "value": value},
        )
    return value


def _require_safe_component(value: Any, *, field_name: str) -> str:
    text = _require_non_empty_str(value, field_name=field_name)
    if text in {".", ".."} or "/" in text or "\\" in text or "\x00" in text or ".." in text:
        raise DomainValidationError(
            f"{field_name} must be a single safe path component",
            details={"field": field_name, "value": value},
        )
    return text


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


def _require_bool(value: Any, *, field_name: str) -> bool:
    if not isinstance(value, bool):
        raise DomainValidationError(
            f"{field_name} must be a boolean",
            details={"field": field_name, "value": value},
        )
    return value


def _require_sha256_hex(value: Any, *, field_name: str) -> str:
    if (
        not isinstance(value, str)
        or len(value) != 64
        or any(char not in _HEX_LOWER_CHARS for char in value)
    ):
        raise DomainValidationError(
            f"{field_name} must be a 64-character lowercase hexadecimal SHA-256 digest",
            details={"field": field_name, "value": value},
        )
    return value


def _require_utc_datetime(value: Any, *, field_name: str) -> datetime:
    if not isinstance(value, datetime) or isinstance(value, bool):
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


def _optional_str(value: Any, *, field_name: str) -> str | None:
    if value is None:
        return None
    return _require_safe_component(value, field_name=field_name)


def _coerce_metrics(metrics: Any, *, field_name: str = "metrics") -> dict[str, float]:
    if not isinstance(metrics, Mapping):
        raise DomainValidationError(
            f"{field_name} must be a mapping of metric names to finite numbers",
            details={"field": field_name},
        )
    result: dict[str, float] = {}
    for key, value in metrics.items():
        if not isinstance(key, str) or not key.strip():
            raise DomainValidationError(
                f"{field_name} keys must be non-empty strings",
                details={"field": field_name, "key": key},
            )
        result[key] = _require_finite_float(value, field_name=f"{field_name}[{key}]")
    return result


def _format_utc(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _parse_utc_text(value: Any, *, field_name: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise DomainValidationError(
            f"{field_name} must be an RFC 3339 UTC datetime string",
            details={"field": field_name, "value": value},
        )
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise DomainValidationError(
            f"{field_name} is not a valid ISO 8601 datetime",
            details={"field": field_name, "value": value},
        ) from exc
    return _require_utc_datetime(parsed, field_name=field_name)


def _json_bytes(payload: Any) -> bytes:
    text = json.dumps(payload, sort_keys=True, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    return text.encode("utf-8")


def _canonical_json_bytes(payload: Any) -> bytes:
    return json.dumps(
        payload,
        sort_keys=True,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    ).encode("utf-8")


def _decode_json_bytes(raw: bytes, *, description: str) -> Any:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise DomainValidationError(f"{description} is not valid UTF-8") from exc
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise DomainValidationError(f"{description} is not valid JSON") from exc


def _read_json(path: Path, *, description: str) -> Any:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise DomainValidationError(
            f"{description} is missing or unreadable",
            details={"path": str(path)},
        ) from exc
    return _decode_json_bytes(raw, description=description)


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise DomainValidationError(
            "Unable to create parent directory for local artifact",
            details={"path": str(path)},
        ) from exc
    temp_path: str | None = None
    try:
        descriptor, temp_path = tempfile.mkstemp(
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
        )
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
        temp_path = None
    except OSError as exc:
        raise DomainValidationError(
            "Unable to write local artifact atomically",
            details={"path": str(path)},
        ) from exc
    finally:
        if temp_path is not None:
            with contextlib.suppress(OSError):
                os.unlink(temp_path)


@dataclass(frozen=True)
class ModelArtifactManifest:
    """Immutable, versioned metadata for a serialized forecasting artifact."""

    model_name: str
    model_version: str
    artifact_format: str
    created_at_utc: datetime
    git_commit_sha: str
    feature_version: int
    data_hash: str
    golden_hash: str
    simulator_config_version: int
    simulator_config_hash: str
    random_seed: int
    metrics: dict[str, float]
    artifact_sha256: str
    model_card_path: str

    def __post_init__(self) -> None:
        _require_safe_component(self.model_name, field_name="model_name")
        _require_safe_component(self.model_version, field_name="model_version")
        _require_non_empty_str(self.artifact_format, field_name="artifact_format")
        created_at = _require_utc_datetime(self.created_at_utc, field_name="created_at_utc")
        object.__setattr__(self, "created_at_utc", created_at)
        _require_non_empty_str(self.git_commit_sha, field_name="git_commit_sha")
        _require_non_negative_int(self.feature_version, field_name="feature_version")
        _require_sha256_hex(self.data_hash, field_name="data_hash")
        _require_sha256_hex(self.golden_hash, field_name="golden_hash")
        _require_non_negative_int(
            self.simulator_config_version, field_name="simulator_config_version"
        )
        _require_sha256_hex(self.simulator_config_hash, field_name="simulator_config_hash")
        _require_non_negative_int(self.random_seed, field_name="random_seed")
        normalized_metrics = _coerce_metrics(self.metrics)
        object.__setattr__(self, "metrics", normalized_metrics)
        _require_sha256_hex(self.artifact_sha256, field_name="artifact_sha256")
        _require_non_empty_str(self.model_card_path, field_name="model_card_path")


@dataclass(frozen=True)
class PromotionGateConfig:
    """Configurable thresholds for the local champion/challenger promotion gate."""

    min_wape_improvement_pct: float = 15.0
    max_inference_latency_ms: float = 50.0
    require_beat_champion: bool = True

    def __post_init__(self) -> None:
        min_improvement = _require_finite_float(
            self.min_wape_improvement_pct, field_name="min_wape_improvement_pct"
        )
        if min_improvement < 0.0:
            raise DomainValidationError(
                "min_wape_improvement_pct must be non-negative",
                details={"min_wape_improvement_pct": min_improvement},
            )
        max_latency = _require_finite_float(
            self.max_inference_latency_ms, field_name="max_inference_latency_ms"
        )
        if max_latency < 0.0:
            raise DomainValidationError(
                "max_inference_latency_ms must be non-negative",
                details={"max_inference_latency_ms": max_latency},
            )
        _require_bool(self.require_beat_champion, field_name="require_beat_champion")


@dataclass(frozen=True)
class PromotionDecision:
    """Explicit gate result recording every failed check and active champion."""

    promoted: bool
    candidate_version: str
    previous_champion_version: str | None
    active_champion_version: str | None
    failed_checks: tuple[str, ...]
    reason: str

    def __post_init__(self) -> None:
        promoted = _require_bool(self.promoted, field_name="promoted")
        candidate = _require_safe_component(self.candidate_version, field_name="candidate_version")
        previous = _optional_str(
            self.previous_champion_version, field_name="previous_champion_version"
        )
        active = _optional_str(self.active_champion_version, field_name="active_champion_version")
        if isinstance(self.failed_checks, str | bytes):
            raise DomainValidationError("failed_checks must be a sequence of check names")
        try:
            checks = tuple(self.failed_checks)
        except TypeError as exc:
            raise DomainValidationError("failed_checks must be a sequence of check names") from exc
        for check in checks:
            _require_non_empty_str(check, field_name="failed_checks")
        if promoted:
            if checks:
                raise DomainValidationError("failed_checks must be empty when promoted is True")
            if active != candidate:
                raise DomainValidationError(
                    "active_champion_version must equal candidate_version when promoted"
                )
        else:
            if not checks:
                raise DomainValidationError(
                    "failed_checks must list at least one failed gate when promoted is False"
                )
            if active != previous:
                raise DomainValidationError(
                    "active_champion_version must remain previous_champion_version "
                    "when not promoted"
                )
        _require_non_empty_str(self.reason, field_name="reason")
        object.__setattr__(self, "candidate_version", candidate)
        object.__setattr__(self, "previous_champion_version", previous)
        object.__setattr__(self, "active_champion_version", active)
        object.__setattr__(self, "failed_checks", checks)


def _config_to_dict(config: LightGBMConfig) -> dict[str, int | float]:
    return {field: getattr(config, field) for field in _CONFIG_FIELDS}


def _config_from_dict(value: Any) -> LightGBMConfig:
    if not isinstance(value, dict):
        raise DomainValidationError("Artifact config must be a JSON object")
    if set(value.keys()) != set(_CONFIG_FIELDS):
        raise DomainValidationError(
            "Artifact config fields do not match LightGBMConfig",
            details={"keys": sorted(str(key) for key in value)},
        )
    try:
        return LightGBMConfig(**value)
    except TypeError as exc:
        raise DomainValidationError("Artifact config has invalid field types") from exc


def _validate_zone_codes(value: Any) -> dict[str, int]:
    if not isinstance(value, dict):
        raise DomainValidationError("Artifact zone_codes must be a JSON object")
    result: dict[str, int] = {}
    seen_codes: set[int] = set()
    for zone_id, code in value.items():
        if not isinstance(zone_id, str) or not zone_id:
            raise DomainValidationError("Artifact zone_codes keys must be non-empty strings")
        checked = _require_non_negative_int(code, field_name="zone_code")
        if checked in seen_codes:
            raise DomainValidationError("Artifact zone_codes values must be unique")
        seen_codes.add(checked)
        result[zone_id] = checked
    return result


def _manifest_to_dict(manifest: ModelArtifactManifest) -> dict[str, Any]:
    return {
        "model_name": manifest.model_name,
        "model_version": manifest.model_version,
        "artifact_format": manifest.artifact_format,
        "created_at_utc": _format_utc(manifest.created_at_utc),
        "git_commit_sha": manifest.git_commit_sha,
        "feature_version": manifest.feature_version,
        "data_hash": manifest.data_hash,
        "golden_hash": manifest.golden_hash,
        "simulator_config_version": manifest.simulator_config_version,
        "simulator_config_hash": manifest.simulator_config_hash,
        "random_seed": manifest.random_seed,
        "metrics": dict(manifest.metrics),
        "artifact_sha256": manifest.artifact_sha256,
        "model_card_path": manifest.model_card_path,
    }


def _manifest_from_dict(value: Any) -> ModelArtifactManifest:
    if not isinstance(value, dict):
        raise DomainValidationError("Artifact manifest must be a JSON object")
    keys = set(value.keys())
    if keys != _MANIFEST_FIELDS:
        raise DomainValidationError(
            "Artifact manifest fields are missing or unknown",
            details={
                "missing": sorted(_MANIFEST_FIELDS - keys),
                "unknown": sorted(str(key) for key in keys - _MANIFEST_FIELDS),
            },
        )
    created_at = _parse_utc_text(value["created_at_utc"], field_name="created_at_utc")
    return ModelArtifactManifest(
        model_name=value["model_name"],
        model_version=value["model_version"],
        artifact_format=value["artifact_format"],
        created_at_utc=created_at,
        git_commit_sha=value["git_commit_sha"],
        feature_version=value["feature_version"],
        data_hash=value["data_hash"],
        golden_hash=value["golden_hash"],
        simulator_config_version=value["simulator_config_version"],
        simulator_config_hash=value["simulator_config_hash"],
        random_seed=value["random_seed"],
        metrics=value["metrics"],
        artifact_sha256=value["artifact_sha256"],
        model_card_path=value["model_card_path"],
    )


def _booster_to_string(booster: Any, *, head: str) -> str:
    try:
        serialized = booster.model_to_string()
    except Exception as exc:
        raise DomainValidationError(
            f"Failed to serialize fitted LightGBM {head} booster",
            details={"head": head},
        ) from exc
    if not isinstance(serialized, str) or not serialized.strip():
        raise DomainValidationError(
            f"LightGBM {head} booster produced an empty model string",
            details={"head": head},
        )
    return serialized


def _load_booster(model_string: Any, *, head: str) -> Any:
    _require_non_empty_str(model_string, field_name=f"{head}_model")
    try:
        return lgb.Booster(model_str=model_string)
    except Exception as exc:
        raise DomainValidationError(
            f"Failed to load LightGBM {head} booster from artifact",
            details={"head": head},
        ) from exc


def _champion_golden_wape(manifest: ModelArtifactManifest) -> float | None:
    for key in ("golden_wape", "wape", "lightgbm_golden_wape"):
        if key in manifest.metrics:
            return manifest.metrics[key]
    return None


def _resolve_git_commit_sha() -> str:
    candidates = (Path(__file__).resolve().parent, Path.cwd())
    for candidate in candidates:
        try:
            completed = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=candidate,
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        resolved = completed.stdout.strip()
        if completed.returncode == 0 and resolved:
            return resolved
    raise DomainValidationError("Unable to resolve git commit SHA; pass git_commit_sha explicitly")


def _require_mapping(value: Any, *, field_name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise DomainValidationError(f"{field_name} must be a mapping")
    return value


def _normalize_json_value(value: Any, *, field_name: str) -> Any:
    if value is None or isinstance(value, bool | str):
        return value
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        return _require_finite_float(value, field_name=field_name)
    if isinstance(value, datetime):
        return _format_utc(_require_utc_datetime(value, field_name=field_name))
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str) or not key.strip():
                raise DomainValidationError(f"{field_name} mapping keys must be non-empty strings")
            result[key] = _normalize_json_value(item, field_name=f"{field_name}.{key}")
        return result
    if isinstance(value, list | tuple):
        return [
            _normalize_json_value(item, field_name=f"{field_name}[{index}]")
            for index, item in enumerate(value)
        ]
    raise DomainValidationError(
        f"{field_name} contains a value that cannot be serialized deterministically to JSON",
        details={"type": type(value).__name__},
    )


class LocalModelRegistry:
    """Filesystem-backed model registry with immutable manifests and champion pointers."""

    def __init__(self, root_dir: Path) -> None:
        if isinstance(root_dir, str):
            root_dir = Path(root_dir)
        if not isinstance(root_dir, Path):
            raise DomainValidationError("root_dir must be a pathlib.Path")
        self.root_dir = root_dir

    def _model_dir(self, model_name: str) -> Path:
        checked = _require_safe_component(model_name, field_name="model_name")
        return self.root_dir / "models" / checked

    def _artifact_dir(self, model_name: str, model_version: str) -> Path:
        checked_version = _require_safe_component(model_version, field_name="model_version")
        return self._model_dir(model_name) / checked_version

    def _champion_path(self, model_name: str) -> Path:
        return self._model_dir(model_name) / "champion.json"

    def _read_manifest(self, model_name: str, model_version: str) -> ModelArtifactManifest:
        manifest_path = self._artifact_dir(model_name, model_version) / "manifest.json"
        manifest = _manifest_from_dict(_read_json(manifest_path, description="Artifact manifest"))
        if manifest.model_name != model_name or manifest.model_version != model_version:
            raise DomainValidationError(
                "Artifact manifest identity does not match requested model name/version",
                details={
                    "requested_model_name": model_name,
                    "requested_model_version": model_version,
                    "manifest_model_name": manifest.model_name,
                    "manifest_model_version": manifest.model_version,
                },
            )
        return manifest

    def save_demand_artifact(
        self,
        model: LightGBMDemandForecaster,
        *,
        model_name: str = "demand_lgbm",
        git_commit_sha: str,
        feature_version: int,
        data_hash: str,
        golden_hash: str,
        simulator_config_version: int,
        simulator_config_hash: str,
        random_seed: int,
        metrics: Mapping[str, float],
        model_card_path: str = DEFAULT_DEMAND_MODEL_CARD_PATH,
        model_version: str | None = None,
        created_at_utc: datetime | None = None,
    ) -> ModelArtifactManifest:
        """Serialize a fitted demand forecaster as a checksummed JSON bundle."""
        if not isinstance(model, LightGBMDemandForecaster):
            raise DomainValidationError("model must be a LightGBMDemandForecaster")
        if not model.is_fitted:
            raise DomainValidationError(
                "LightGBMDemandForecaster must be fitted before saving an artifact"
            )
        point_model, lower_model, upper_model, zone_codes = model._require_fitted()

        bundle: dict[str, Any] = {
            "artifact_format": DEMAND_ARTIFACT_FORMAT,
            "feature_names": list(FEATURE_NAMES),
            "zone_codes": _validate_zone_codes(zone_codes),
            "config": _config_to_dict(model.config),
            "point_model": _booster_to_string(point_model, head="point"),
            "lower_model": _booster_to_string(lower_model, head="lower"),
            "upper_model": _booster_to_string(upper_model, head="upper"),
        }
        bundle_bytes = _json_bytes(bundle)
        artifact_sha256 = hashlib.sha256(bundle_bytes).hexdigest()
        computed_version = f"v1-{artifact_sha256[:12]}"
        resolved_version = (
            computed_version
            if model_version is None
            else _require_safe_component(model_version, field_name="model_version")
        )
        resolved_created_at = (
            datetime.now(UTC)
            if created_at_utc is None
            else _require_utc_datetime(created_at_utc, field_name="created_at_utc")
        )
        manifest = ModelArtifactManifest(
            model_name=model_name,
            model_version=resolved_version,
            artifact_format=DEMAND_ARTIFACT_FORMAT,
            created_at_utc=resolved_created_at,
            git_commit_sha=git_commit_sha,
            feature_version=feature_version,
            data_hash=data_hash,
            golden_hash=golden_hash,
            simulator_config_version=simulator_config_version,
            simulator_config_hash=simulator_config_hash,
            random_seed=random_seed,
            metrics=dict(metrics),
            artifact_sha256=artifact_sha256,
            model_card_path=model_card_path,
        )
        artifact_dir = self._artifact_dir(manifest.model_name, manifest.model_version)
        _atomic_write_bytes(artifact_dir / "model_bundle.json", bundle_bytes)
        _atomic_write_bytes(
            artifact_dir / "manifest.json",
            _json_bytes(_manifest_to_dict(manifest)),
        )
        return manifest

    def load_pinned_demand_artifact(
        self,
        model_name: str,
        model_version: str,
    ) -> tuple[LightGBMDemandForecaster, ModelArtifactManifest]:
        """Verify checksum then load an exact pinned demand model artifact."""
        manifest = self._read_manifest(model_name, model_version)
        if manifest.artifact_format != DEMAND_ARTIFACT_FORMAT:
            raise DomainValidationError(
                "Unsupported demand artifact format",
                details={"artifact_format": manifest.artifact_format},
            )
        bundle_path = self._artifact_dir(model_name, model_version) / "model_bundle.json"
        try:
            bundle_bytes = bundle_path.read_bytes()
        except OSError as exc:
            raise DomainValidationError(
                "Demand model bundle is missing or unreadable",
                details={"path": str(bundle_path)},
            ) from exc
        actual_sha256 = hashlib.sha256(bundle_bytes).hexdigest()
        if actual_sha256 != manifest.artifact_sha256:
            raise DomainValidationError(
                "Demand model artifact checksum mismatch; artifact is corrupt or tampered",
                details={
                    "expected_sha256": manifest.artifact_sha256,
                    "actual_sha256": actual_sha256,
                },
            )

        bundle = _decode_json_bytes(bundle_bytes, description="Demand model bundle")
        if not isinstance(bundle, dict):
            raise DomainValidationError("Demand model bundle must be a JSON object")
        if set(bundle.keys()) != _BUNDLE_FIELDS:
            raise DomainValidationError(
                "Demand model bundle fields are missing or unknown",
                details={"keys": sorted(str(key) for key in bundle)},
            )
        if bundle["artifact_format"] != DEMAND_ARTIFACT_FORMAT:
            raise DomainValidationError("Demand model bundle format mismatch")
        if bundle["feature_names"] != list(FEATURE_NAMES):
            raise DomainValidationError(
                "Demand model bundle feature order does not match FEATURE_NAMES"
            )
        config = _config_from_dict(bundle["config"])
        zone_codes = _validate_zone_codes(bundle["zone_codes"])
        point_model = _load_booster(bundle["point_model"], head="point")
        lower_model = _load_booster(bundle["lower_model"], head="lower")
        upper_model = _load_booster(bundle["upper_model"], head="upper")

        forecaster = LightGBMDemandForecaster(config)
        forecaster._zone_codes = zone_codes
        forecaster._point_model = point_model
        forecaster._lower_model = lower_model
        forecaster._upper_model = upper_model
        forecaster._is_fitted = True
        return forecaster, manifest

    def _read_champion_state(self, model_name: str) -> dict[str, Any] | None:
        path = self._champion_path(model_name)
        if not path.exists():
            return None
        state = _read_json(path, description="Champion pointer")
        if not isinstance(state, dict):
            raise DomainValidationError("Champion pointer must be a JSON object")
        active = _require_safe_component(state.get("active_version"), field_name="active_version")
        history_raw = state.get("history")
        if not isinstance(history_raw, list):
            raise DomainValidationError("Champion history must be a JSON list")
        history = [
            _require_safe_component(version, field_name="history_version")
            for version in history_raw
        ]
        recorded_model = state.get("model_name")
        if recorded_model is not None and recorded_model != model_name:
            raise DomainValidationError(
                "Champion pointer model_name does not match requested model"
            )
        return {"active_version": active, "history": history}

    def _write_champion_state(
        self,
        model_name: str,
        *,
        active_version: str,
        history: Sequence[str],
    ) -> None:
        payload = {
            "schema_version": _CHAMPION_SCHEMA_VERSION,
            "model_name": model_name,
            "active_version": active_version,
            "history": list(history),
        }
        _atomic_write_bytes(
            self._champion_path(model_name),
            _json_bytes(payload),
        )

    def get_active_champion(self, model_name: str) -> ModelArtifactManifest | None:
        """Return the active champion manifest, or None when no champion exists."""
        state = self._read_champion_state(model_name)
        if state is None:
            return None
        return self._read_manifest(model_name, state["active_version"])

    def evaluate_and_promote(
        self,
        manifest: ModelArtifactManifest,
        *,
        comparison_report: ModelComparisonReport,
        measured_latency_ms: float,
        gate_config: PromotionGateConfig,
    ) -> PromotionDecision:
        """Evaluate all promotion gates and atomically update the champion pointer."""
        if not isinstance(manifest, ModelArtifactManifest):
            raise DomainValidationError("manifest must be a ModelArtifactManifest")
        if not isinstance(comparison_report, ModelComparisonReport):
            raise DomainValidationError("comparison_report must be a ModelComparisonReport")
        if not isinstance(gate_config, PromotionGateConfig):
            raise DomainValidationError("gate_config must be a PromotionGateConfig")
        latency_ms = _require_finite_float(measured_latency_ms, field_name="measured_latency_ms")
        if latency_ms < 0.0:
            raise DomainValidationError(
                "measured_latency_ms must be non-negative",
                details={"measured_latency_ms": latency_ms},
            )

        state = self._read_champion_state(manifest.model_name)
        previous_version = None if state is None else str(state["active_version"])
        current_champion = (
            None
            if previous_version is None
            else self._read_manifest(manifest.model_name, previous_version)
        )

        failed_checks: list[str] = []
        if not (
            comparison_report.beats_baseline
            and comparison_report.wape_improvement_pct >= gate_config.min_wape_improvement_pct
        ):
            failed_checks.append("wape_improvement_gate_failed")
        if latency_ms > gate_config.max_inference_latency_ms:
            failed_checks.append("inference_latency_gate_failed")
        if manifest.data_hash != comparison_report.data_hash:
            failed_checks.append("data_hash_mismatch")
        if manifest.golden_hash != comparison_report.golden_hash:
            failed_checks.append("golden_hash_mismatch")
        if current_champion is not None and gate_config.require_beat_champion:
            champion_wape = _champion_golden_wape(current_champion)
            if champion_wape is None:
                failed_checks.append("champion_golden_wape_missing")
            elif not comparison_report.lightgbm_golden.wape < champion_wape:
                failed_checks.append("champion_gate_failed")

        if failed_checks:
            return PromotionDecision(
                promoted=False,
                candidate_version=manifest.model_version,
                previous_champion_version=previous_version,
                active_champion_version=previous_version,
                failed_checks=tuple(failed_checks),
                reason=("Not promoted: failed promotion gate checks: " + ", ".join(failed_checks)),
            )

        history = [] if state is None else list(state["history"])
        if previous_version is not None and previous_version != manifest.model_version:
            history.append(previous_version)
        self._write_champion_state(
            manifest.model_name,
            active_version=manifest.model_version,
            history=history,
        )
        return PromotionDecision(
            promoted=True,
            candidate_version=manifest.model_version,
            previous_champion_version=previous_version,
            active_champion_version=manifest.model_version,
            failed_checks=(),
            reason=(f"Promoted: all promotion gates passed for version {manifest.model_version}"),
        )

    def rollback_champion(self, model_name: str) -> str:
        """Restore the immediately preceding champion version from history."""
        state = self._read_champion_state(model_name)
        if state is None:
            raise DomainValidationError("No active champion exists, so rollback is unavailable")
        history = list(state["history"])
        if not history:
            raise DomainValidationError(
                "No prior champion version exists in history, so rollback is unavailable"
            )
        restored_version = _require_safe_component(history.pop(), field_name="history_version")
        self._read_manifest(model_name, restored_version)
        self._write_champion_state(
            model_name,
            active_version=restored_version,
            history=history,
        )
        return restored_version


class LocalExperimentTracker:
    """Deterministic local JSON experiment logger (no remote server required)."""

    def __init__(self, tracking_dir: Path) -> None:
        if isinstance(tracking_dir, str):
            tracking_dir = Path(tracking_dir)
        if not isinstance(tracking_dir, Path):
            raise DomainValidationError("tracking_dir must be a pathlib.Path")
        self.tracking_dir = tracking_dir

    def log_run(
        self,
        *,
        experiment_name: str,
        run_name: str,
        params: Mapping[str, Any],
        metrics: Mapping[str, float],
        tags: Mapping[str, str],
        artifact_paths: Sequence[str] = (),
        git_commit_sha: str | None = None,
    ) -> Path:
        """Write a deterministic JSON run record under the experiment directory."""
        checked_experiment = _require_safe_component(experiment_name, field_name="experiment_name")
        checked_run_name = _require_non_empty_str(run_name, field_name="run_name")
        normalized_params_raw = _require_mapping(params, field_name="params")
        normalized_params = _normalize_json_value(normalized_params_raw, field_name="params")
        if not isinstance(normalized_params, dict):
            raise DomainValidationError("params must normalize to a JSON object")
        normalized_metrics = _coerce_metrics(metrics, field_name="metrics")

        tag_mapping = _require_mapping(tags, field_name="tags")
        normalized_tags: dict[str, str] = {}
        for key, value in tag_mapping.items():
            checked_key = _require_non_empty_str(key, field_name="tags_key")
            checked_value = _require_non_empty_str(value, field_name=f"tags[{checked_key}]")
            normalized_tags[checked_key] = checked_value

        if isinstance(artifact_paths, str | bytes):
            raise DomainValidationError("artifact_paths must be a sequence of strings")
        try:
            paths = tuple(artifact_paths)
        except TypeError as exc:
            raise DomainValidationError("artifact_paths must be a sequence of strings") from exc
        normalized_paths: list[str] = []
        for index, path in enumerate(paths):
            normalized_paths.append(
                _require_non_empty_str(path, field_name=f"artifact_paths[{index}]")
            )

        resolved_git_sha = (
            _resolve_git_commit_sha()
            if git_commit_sha is None
            else _require_non_empty_str(git_commit_sha, field_name="git_commit_sha")
        )
        hashes: dict[str, Any] = {}
        for source in (normalized_params, normalized_tags):
            for key in _TRACKED_HASH_KEYS:
                if key in source and key not in hashes:
                    hashes[key] = source[key]

        identity = {
            "experiment_name": checked_experiment,
            "run_name": checked_run_name,
            "git_commit_sha": resolved_git_sha,
            "params": normalized_params,
            "metrics": normalized_metrics,
            "tags": normalized_tags,
            "artifact_paths": normalized_paths,
            "hashes": hashes,
        }
        digest = hashlib.sha256(_canonical_json_bytes(identity)).hexdigest()
        run_id = f"run-{digest[:16]}"
        payload: dict[str, Any] = {
            "schema_version": _RUN_SCHEMA_VERSION,
            "run_id": run_id,
            "experiment_name": checked_experiment,
            "run_name": checked_run_name,
            "git_commit_sha": resolved_git_sha,
            "params": normalized_params,
            "metrics": normalized_metrics,
            "tags": normalized_tags,
            "artifact_paths": normalized_paths,
            "hashes": hashes,
        }
        for key, value in hashes.items():
            payload[key] = value
        run_path = self.tracking_dir / checked_experiment / f"{run_id}.json"
        _atomic_write_bytes(run_path, _json_bytes(payload))
        return run_path
