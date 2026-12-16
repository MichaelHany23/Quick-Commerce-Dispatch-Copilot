"""Versioned, validated simulator configuration and deterministic hashing."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
from collections.abc import Mapping
from copy import deepcopy
from datetime import date, time
from pathlib import Path
from typing import Any

from dispatchiq_core.errors import DispatchIQError
from dispatchiq_core.geo import H3_RESOLUTION, Bounds
from dispatchiq_core.models import (
    MAX_PROMISE_WINDOW_S,
    MIN_PROMISE_WINDOW_S,
    FiniteFloat,
    IANATimezone,
    RiderCapacity,
    RiderStatus,
    StrictNonNegativeInt,
    StrictPositiveInt,
    VehicleType,
)
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from pydantic.types import StrictBool, StrictStr

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[2] / "sim_config.yaml"
MAX_STORES_PER_RUN = 1_000
MAX_RIDERS_PER_RUN = 100_000
MAX_ORDERS_PER_RUN = 100_000
_INT_RE = re.compile(r"[+-]?\d+")
_FLOAT_RE = re.compile(r"[+-]?(?:\d+\.\d*|\.\d+)(?:[eE][+-]?\d+)?")
_KEY_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")


class SimulatorConfigError(DispatchIQError):
    """Raised when simulator configuration cannot be read or validated."""

    code = "simulator_config_error"


class _ConfigModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ConfiguredBounds(_ConfigModel):
    """Explicit geographic extent in WGS84 degrees."""

    min_latitude: FiniteFloat = Field(ge=-90.0, le=90.0)
    min_longitude: FiniteFloat = Field(ge=-180.0, le=180.0)
    max_latitude: FiniteFloat = Field(ge=-90.0, le=90.0)
    max_longitude: FiniteFloat = Field(ge=-180.0, le=180.0)

    @model_validator(mode="after")
    def validate_extent(self) -> ConfiguredBounds:
        if self.min_latitude > self.max_latitude:
            raise ValueError("min_latitude cannot exceed max_latitude")
        if self.min_longitude > self.max_longitude:
            raise ValueError("min_longitude cannot exceed max_longitude")
        return self

    def to_core_bounds(self) -> Bounds:
        return Bounds(
            min_latitude=self.min_latitude,
            min_longitude=self.min_longitude,
            max_latitude=self.max_latitude,
            max_longitude=self.max_longitude,
        )


class GeographyConfig(_ConfigModel):
    bounds: ConfiguredBounds
    h3_resolution: StrictPositiveInt = H3_RESOLUTION
    timezone: IANATimezone = "Africa/Cairo"
    geography_fixture: StrictStr | None = None

    @model_validator(mode="after")
    def validate_resolution(self) -> GeographyConfig:
        if self.h3_resolution != H3_RESOLUTION:
            raise ValueError(f"h3_resolution must match configured core resolution {H3_RESOLUTION}")
        return self


class StoresConfig(_ConfigModel):
    count: StrictPositiveInt = Field(le=1_000)
    name_prefix: StrictStr = Field(min_length=1, max_length=100)
    opens_at: time
    closes_at: time
    prep_time_s: StrictNonNegativeInt

    @model_validator(mode="after")
    def validate_hours(self) -> StoresConfig:
        if self.closes_at <= self.opens_at:
            raise ValueError("closes_at must be later than opens_at on the same day")
        return self


class RidersConfig(_ConfigModel):
    count_per_store: StrictPositiveInt = Field(le=1_000)
    vehicle_types: tuple[VehicleType, ...] = Field(min_length=1)
    capacity: RiderCapacity
    shift_start: time
    shift_end: time
    status_mix: dict[RiderStatus, FiniteFloat]

    @model_validator(mode="after")
    def validate_rider_settings(self) -> RidersConfig:
        if self.shift_end <= self.shift_start:
            raise ValueError("shift_end must be later than shift_start on the same day")
        if len(set(self.vehicle_types)) != len(self.vehicle_types):
            raise ValueError("vehicle_types cannot contain duplicates")
        if any(weight < 0 or weight > 1 for weight in self.status_mix.values()):
            raise ValueError("status_mix weights must be between 0 and 1")
        if not self.status_mix or abs(sum(self.status_mix.values()) - 1.0) > 1e-9:
            raise ValueError("status_mix weights must sum to 1")
        return self


class DemandConfig(_ConfigModel):
    orders_per_day: StrictPositiveInt = Field(le=100_000)
    hourly_profile: tuple[FiniteFloat, ...] = Field(min_length=24, max_length=24)

    @model_validator(mode="after")
    def validate_profile(self) -> DemandConfig:
        if any(weight < 0 for weight in self.hourly_profile):
            raise ValueError("hourly_profile weights cannot be negative")
        if not any(weight > 0 for weight in self.hourly_profile):
            raise ValueError("hourly_profile must contain a positive weight")
        return self


class BasketConfig(_ConfigModel):
    items_min: StrictPositiveInt = Field(le=100)
    items_max: StrictPositiveInt = Field(le=100)
    unit_weight_g_min: StrictPositiveInt = Field(le=100_000)
    unit_weight_g_max: StrictPositiveInt = Field(le=100_000)

    @model_validator(mode="after")
    def validate_ranges(self) -> BasketConfig:
        if self.items_min > self.items_max:
            raise ValueError("items_min cannot exceed items_max")
        if self.unit_weight_g_min > self.unit_weight_g_max:
            raise ValueError("unit_weight_g_min cannot exceed unit_weight_g_max")
        return self


class PromiseConfig(_ConfigModel):
    window_min_s: StrictPositiveInt
    window_max_s: StrictPositiveInt
    ready_at_delay_min_s: StrictNonNegativeInt
    ready_at_delay_max_s: StrictNonNegativeInt

    @model_validator(mode="after")
    def validate_windows(self) -> PromiseConfig:
        if self.window_min_s < MIN_PROMISE_WINDOW_S:
            raise ValueError(f"window_min_s must be at least {MIN_PROMISE_WINDOW_S}")
        if self.window_max_s > MAX_PROMISE_WINDOW_S:
            raise ValueError(f"window_max_s must be at most {MAX_PROMISE_WINDOW_S}")
        if self.window_min_s > self.window_max_s:
            raise ValueError("window_min_s cannot exceed window_max_s")
        if self.ready_at_delay_min_s > self.ready_at_delay_max_s:
            raise ValueError("ready_at_delay_min_s cannot exceed ready_at_delay_max_s")
        if self.ready_at_delay_max_s >= self.window_min_s:
            raise ValueError("ready_at_delay_max_s must be less than window_min_s")
        return self


class TravelTimeConfig(_ConfigModel):
    base_travel_time_s: StrictPositiveInt = Field(le=86_400)
    congestion_by_hour: tuple[FiniteFloat, ...] = Field(min_length=24, max_length=24)
    noise_sigma_s: FiniteFloat = Field(ge=0, le=86_400)
    weather_factor: FiniteFloat = Field(gt=0)

    @model_validator(mode="after")
    def validate_congestion(self) -> TravelTimeConfig:
        if any(factor <= 0 for factor in self.congestion_by_hour):
            raise ValueError("congestion factors must be positive")
        return self


class WeatherHolidayConfig(_ConfigModel):
    enabled: StrictBool
    friday_multiplier: FiniteFloat = Field(gt=0)
    ramadan_multiplier: FiniteFloat = Field(gt=0)
    ramadan_window_start: date | None = None
    ramadan_window_end: date | None = None

    @model_validator(mode="after")
    def validate_ramadan_window(self) -> WeatherHolidayConfig:
        if (self.ramadan_window_start is None) != (self.ramadan_window_end is None):
            raise ValueError("Ramadan window requires both start and end dates")
        if (
            self.ramadan_window_start is not None
            and self.ramadan_window_end is not None
            and self.ramadan_window_start > self.ramadan_window_end
        ):
            raise ValueError("Ramadan window start cannot follow its end")
        return self


class ScaleConfig(_ConfigModel):
    store_multiplier: FiniteFloat = Field(gt=0, le=100)
    rider_multiplier: FiniteFloat = Field(gt=0, le=100)
    order_multiplier: FiniteFloat = Field(gt=0, le=100)


class SimulatorConfig(_ConfigModel):
    config_version: StrictPositiveInt
    description: StrictStr = Field(min_length=1, max_length=256)
    geography: GeographyConfig
    stores: StoresConfig
    riders: RidersConfig
    demand: DemandConfig
    baskets: BasketConfig
    promise: PromiseConfig
    travel_time: TravelTimeConfig
    weather_holiday: WeatherHolidayConfig
    scales: dict[StrictStr, ScaleConfig]
    default_scale: StrictStr = Field(min_length=1)
    seed: StrictNonNegativeInt

    @model_validator(mode="after")
    def validate_cross_section_constraints(self) -> SimulatorConfig:
        if self.config_version != 1:
            raise ValueError(f"unsupported config_version {self.config_version}; expected 1")
        if not self.scales:
            raise ValueError("at least one scale must be configured")
        if self.default_scale not in self.scales:
            raise ValueError("default_scale must name a configured scale")
        maximum_basket_weight = self.baskets.items_max * self.baskets.unit_weight_g_max
        if maximum_basket_weight > self.riders.capacity.max_weight_g:
            raise ValueError("maximum configured basket weight cannot exceed rider max_weight_g")
        if self.promise.ready_at_delay_min_s < self.stores.prep_time_s:
            raise ValueError("ready_at_delay_min_s cannot be less than the store prep_time_s")
        for scale_name, scale in self.scales.items():
            store_count = max(1, math.floor(self.stores.count * scale.store_multiplier + 0.5))
            rider_count = store_count * max(
                1,
                math.floor(self.riders.count_per_store * scale.rider_multiplier + 0.5),
            )
            order_count = max(
                1,
                math.floor(self.demand.orders_per_day * scale.order_multiplier + 0.5),
            )
            if store_count > MAX_STORES_PER_RUN:
                raise ValueError(f"scale {scale_name!r} exceeds {MAX_STORES_PER_RUN} stores")
            if rider_count > MAX_RIDERS_PER_RUN:
                raise ValueError(f"scale {scale_name!r} exceeds {MAX_RIDERS_PER_RUN} riders")
            if order_count > MAX_ORDERS_PER_RUN:
                raise ValueError(f"scale {scale_name!r} exceeds {MAX_ORDERS_PER_RUN} orders")
        return self

    @property
    def config_hash(self) -> str:
        """SHA-256 of canonical configuration data, independent of mapping order."""
        canonical = json.dumps(
            self.model_dump(mode="json"),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _strip_inline_comment(line: str) -> str:
    quote: str | None = None
    escaped = False
    for index, character in enumerate(line):
        if escaped:
            escaped = False
        elif character == "\\" and quote == '"':
            escaped = True
        elif quote is not None and character == quote:
            quote = None
        elif quote is None and character in ("'", '"'):
            quote = character
        elif quote is None and character == "#":
            return line[:index].rstrip()
    return line.rstrip()


def _parse_scalar(raw: str, line_number: int) -> Any:
    value = raw.strip()
    if value in ("", "null", "Null", "NULL", "~"):
        return None
    if value in ("true", "True", "TRUE"):
        return True
    if value in ("false", "False", "FALSE"):
        return False
    if value.startswith('"'):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError as exc:
            raise SimulatorConfigError(
                f"line {line_number}: invalid quoted string",
                code="config_parse_error",
                details={"line": line_number},
            ) from exc
        if not isinstance(parsed, str):
            raise SimulatorConfigError(
                f"line {line_number}: expected a string scalar",
                code="config_parse_error",
                details={"line": line_number},
            )
        return parsed
    if value.startswith("'"):
        if len(value) < 2 or not value.endswith("'"):
            raise SimulatorConfigError(
                f"line {line_number}: unterminated quoted string",
                code="config_parse_error",
                details={"line": line_number},
            )
        return value[1:-1].replace("''", "'")
    if _INT_RE.fullmatch(value):
        return int(value)
    if _FLOAT_RE.fullmatch(value):
        return float(value)
    if any(character in value for character in "[]{}"):
        raise SimulatorConfigError(
            f"line {line_number}: inline YAML collections are not supported",
            code="config_parse_error",
            details={"line": line_number},
        )
    return value


def _tokenize(text: str) -> list[tuple[int, int, str]]:
    tokens: list[tuple[int, int, str]] = []
    for line_number, raw in enumerate(text.splitlines(), start=1):
        if "\t" in raw[: len(raw) - len(raw.lstrip())]:
            raise SimulatorConfigError(
                f"line {line_number}: tab indentation is not allowed",
                code="config_parse_error",
                details={"line": line_number},
            )
        content = _strip_inline_comment(raw).strip()
        if not content:
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        if indent % 2:
            raise SimulatorConfigError(
                f"line {line_number}: indentation must use pairs of spaces",
                code="config_parse_error",
                details={"line": line_number},
            )
        tokens.append((line_number, indent, content))
    return tokens


def _parse_block(tokens: list[tuple[int, int, str]], start: int, indent: int) -> tuple[Any, int]:
    if start >= len(tokens) or tokens[start][1] != indent:
        line = tokens[start][0] if start < len(tokens) else 1
        raise SimulatorConfigError(
            f"line {line}: invalid indentation",
            code="config_parse_error",
            details={"line": line},
        )
    is_sequence = tokens[start][2] == "-" or tokens[start][2].startswith("- ")
    if is_sequence:
        sequence: list[Any] = []
        index = start
        while index < len(tokens):
            line_number, line_indent, content = tokens[index]
            if line_indent < indent:
                break
            if line_indent > indent:
                raise SimulatorConfigError(
                    f"line {line_number}: unexpected indentation",
                    code="config_parse_error",
                    details={"line": line_number},
                )
            if content != "-" and not content.startswith("- "):
                break
            scalar = content[1:].strip()
            if not scalar:
                raise SimulatorConfigError(
                    f"line {line_number}: empty sequence entries are not supported",
                    code="config_parse_error",
                    details={"line": line_number},
                )
            sequence.append(_parse_scalar(scalar, line_number))
            index += 1
        return sequence, index

    mapping: dict[str, Any] = {}
    index = start
    while index < len(tokens):
        line_number, line_indent, content = tokens[index]
        if line_indent < indent:
            break
        if line_indent > indent:
            raise SimulatorConfigError(
                f"line {line_number}: unexpected indentation",
                code="config_parse_error",
                details={"line": line_number},
            )
        if content == "-" or content.startswith("- "):
            break
        key, separator, raw_value = content.partition(":")
        key = key.strip()
        if not separator or not _KEY_RE.fullmatch(key):
            raise SimulatorConfigError(
                f"line {line_number}: expected a valid 'key: value' entry",
                code="config_parse_error",
                details={"line": line_number},
            )
        if key in mapping:
            raise SimulatorConfigError(
                f"line {line_number}: duplicate key {key!r}",
                code="config_parse_error",
                details={"line": line_number, "key": key},
            )
        raw_value = raw_value.strip()
        next_index = index + 1
        if raw_value:
            mapping[key] = _parse_scalar(raw_value, line_number)
        elif next_index < len(tokens) and tokens[next_index][1] > indent:
            child_indent = tokens[next_index][1]
            if child_indent != indent + 2:
                raise SimulatorConfigError(
                    f"line {tokens[next_index][0]}: nested indentation must increase by two spaces",
                    code="config_parse_error",
                    details={"line": tokens[next_index][0]},
                )
            mapping[key], next_index = _parse_block(tokens, next_index, child_indent)
        else:
            mapping[key] = None
        index = next_index
    return mapping, index


def load_yaml_subset(text: str) -> dict[str, Any]:
    """Parse the documented YAML subset: nested mappings and scalar sequences."""
    tokens = _tokenize(text)
    if not tokens:
        raise SimulatorConfigError(
            "simulator configuration is empty",
            code="config_parse_error",
            details={"line": 1},
        )
    if tokens[0][1] != 0:
        raise SimulatorConfigError(
            f"line {tokens[0][0]}: top-level keys cannot be indented",
            code="config_parse_error",
            details={"line": tokens[0][0]},
        )
    parsed, index = _parse_block(tokens, 0, 0)
    if index != len(tokens):
        raise SimulatorConfigError(
            f"line {tokens[index][0]}: unexpected trailing content",
            code="config_parse_error",
            details={"line": tokens[index][0]},
        )
    if not isinstance(parsed, dict):
        raise SimulatorConfigError(
            "simulator configuration must be a YAML mapping",
            code="config_parse_error",
        )
    return parsed


def validate_config_data(data: Mapping[str, Any]) -> SimulatorConfig:
    """Validate parsed configuration data and return an immutable config."""
    try:
        return SimulatorConfig.model_validate(data)
    except ValidationError as exc:
        errors = [
            {"location": ".".join(str(part) for part in item["loc"]), "message": item["msg"]}
            for item in exc.errors()
        ]
        raise SimulatorConfigError(
            "Invalid simulator configuration",
            code="config_validation_error",
            details={"errors": errors},
        ) from exc


def load_config(
    path: Path | str | None = None,
    *,
    env: Mapping[str, str] | None = None,
) -> SimulatorConfig:
    """Load YAML config, apply supported environment overrides, and validate it.

    Supported overrides are ``DISPATCHIQ_SIM_CONFIG``,
    ``DISPATCHIQ_SIM_SEED``, and ``DISPATCHIQ_SIM_DEFAULT_SCALE``.
    """
    environment = os.environ if env is None else env
    selected_path = path or environment.get("DISPATCHIQ_SIM_CONFIG") or DEFAULT_CONFIG_PATH
    config_path = Path(selected_path)
    try:
        parsed = load_yaml_subset(config_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError) as exc:
        raise SimulatorConfigError(
            f"Cannot read simulator config at {config_path}: {exc}",
            code="config_file_error",
            details={"path": str(config_path)},
        ) from exc

    parsed = deepcopy(parsed)
    seed_override = environment.get("DISPATCHIQ_SIM_SEED")
    if seed_override is not None:
        if not _INT_RE.fullmatch(seed_override):
            raise SimulatorConfigError(
                "DISPATCHIQ_SIM_SEED must be a non-negative integer",
                code="config_override_error",
                details={"variable": "DISPATCHIQ_SIM_SEED"},
            )
        override_seed = int(seed_override)
        if override_seed < 0:
            raise SimulatorConfigError(
                "DISPATCHIQ_SIM_SEED must be a non-negative integer",
                code="config_override_error",
                details={"variable": "DISPATCHIQ_SIM_SEED"},
            )
        parsed["seed"] = override_seed
    scale_override = environment.get("DISPATCHIQ_SIM_DEFAULT_SCALE")
    if scale_override is not None:
        parsed["default_scale"] = scale_override
    return validate_config_data(parsed)
