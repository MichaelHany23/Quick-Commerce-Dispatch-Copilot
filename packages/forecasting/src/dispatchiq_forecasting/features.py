"""Leakage-safe H3 zone demand bucket aggregation and shared offline/serving features."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from dispatchiq_core.errors import DomainValidationError
from dispatchiq_core.events import EventEnvelope, EventType, OrderCreatedPayload
from dispatchiq_core.geo import H3_RESOLUTION, point_to_h3, validate_h3_resolution
from dispatchiq_core.time import to_cairo_display

FEATURE_SCHEMA_VERSION = 1
BUCKET_MINUTES = 15
BUCKET_SECONDS = 900
BUCKET_DELTA = timedelta(minutes=BUCKET_MINUTES)

_VALID_CAIRO_MINUTES = frozenset({0, 15, 30, 45})


def _require_strict_int(value: Any, *, field_name: str) -> int:
    """Validate that value is an integer and not a boolean."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise DomainValidationError(
            f"{field_name} must be an integer",
            details={"field": field_name, "value": value},
        )
    return int(value)


def _require_non_negative_int(value: Any, *, field_name: str) -> int:
    """Validate that value is a non-negative integer and not a boolean."""
    checked = _require_strict_int(value, field_name=field_name)
    if checked < 0:
        raise DomainValidationError(
            f"{field_name} must be non-negative",
            details={"field": field_name, "value": checked},
        )
    return checked


def _require_bool(value: Any, *, field_name: str) -> bool:
    """Validate that value is strictly a boolean."""
    if not isinstance(value, bool):
        raise DomainValidationError(
            f"{field_name} must be a boolean",
            details={"field": field_name, "value": value},
        )
    return value


def _require_finite_float(value: Any, *, field_name: str) -> float:
    """Validate that value is a finite int/float (rejecting booleans, NaN, and infinity)."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise DomainValidationError(
            f"{field_name} must be a finite number",
            details={"field": field_name, "value": value},
        )
    as_float = float(value)
    if not math.isfinite(as_float):
        raise DomainValidationError(
            f"{field_name} must be finite",
            details={"field": field_name, "value": value},
        )
    return as_float


def _validate_configured_h3_resolution(resolution: Any) -> int:
    """Validate that H3 resolution matches explicit project configuration."""
    checked = _require_strict_int(resolution, field_name="h3_resolution")
    if checked != H3_RESOLUTION:
        raise DomainValidationError(
            f"h3_resolution {checked} does not match configured H3_RESOLUTION {H3_RESOLUTION}",
            details={
                "h3_resolution": checked,
                "configured_h3_resolution": H3_RESOLUTION,
            },
        )
    return checked


def format_utc_iso(ts: datetime) -> str:
    """Format an aware UTC datetime in canonical ISO-8601 Z representation."""
    utc_ts = ts.astimezone(UTC)
    return utc_ts.isoformat().replace("+00:00", "Z")


def align_bucket_start_utc(ts: datetime) -> datetime:
    """Normalize an aware timestamp to UTC and floor to its 15-minute bucket boundary.

    Naive datetimes and non-datetime inputs raise DomainValidationError.
    """
    if isinstance(ts, bool) or not isinstance(ts, datetime):
        raise DomainValidationError(
            f"Expected aware datetime, got {type(ts).__name__}",
        )
    if ts.tzinfo is None or ts.utcoffset() is None:
        raise DomainValidationError(
            "Naive datetime rejected; timezone-aware timestamp required for UTC bucket alignment"
        )
    utc_ts = ts.astimezone(UTC)
    floored_minute = (utc_ts.minute // BUCKET_MINUTES) * BUCKET_MINUTES
    return utc_ts.replace(minute=floored_minute, second=0, microsecond=0)


def require_aligned_bucket_utc(ts: datetime, *, field_name: str = "timestamp") -> datetime:
    """Require an aware timestamp already aligned to an exact 15-minute UTC boundary."""
    if isinstance(ts, bool) or not isinstance(ts, datetime):
        raise DomainValidationError(
            f"{field_name} must be an aware datetime, got {type(ts).__name__}",
            details={"field": field_name},
        )
    if ts.tzinfo is None or ts.utcoffset() is None:
        raise DomainValidationError(
            f"{field_name} cannot be naive; timezone-aware UTC timestamp required",
            details={"field": field_name},
        )
    utc_ts = ts.astimezone(UTC)
    aligned = align_bucket_start_utc(utc_ts)
    if utc_ts != aligned:
        raise DomainValidationError(
            f"{field_name} must align to a {BUCKET_MINUTES}-minute UTC boundary "
            f"(:00, :15, :30, :45 with zero seconds/microseconds)",
            details={"field": field_name, "value": format_utc_iso(utc_ts)},
        )
    return utc_ts


def validate_horizon_minutes(horizon_minutes: int) -> int:
    """Validate forecast horizon as a positive integer multiple of 15 minutes."""
    checked = _require_strict_int(horizon_minutes, field_name="horizon_minutes")
    if checked <= 0 or checked % BUCKET_MINUTES != 0:
        raise DomainValidationError(
            f"horizon_minutes must be a positive multiple of {BUCKET_MINUTES}, got {checked}",
            details={"horizon_minutes": checked, "bucket_minutes": BUCKET_MINUTES},
        )
    return checked


@dataclass(frozen=True)
class ZoneBucketObservation:
    """Observed or explicitly missing 15-minute UTC demand bucket for one H3 zone."""

    zone_id: str
    h3_resolution: int
    bucket_start: datetime
    order_count: int
    total_weight_g: int
    is_observed: bool = True

    def __post_init__(self) -> None:
        checked_res = _validate_configured_h3_resolution(self.h3_resolution)
        validate_h3_resolution(self.zone_id, expected_resolution=checked_res)
        aligned_bucket = require_aligned_bucket_utc(self.bucket_start, field_name="bucket_start")
        object.__setattr__(self, "bucket_start", aligned_bucket)

        order_count = _require_non_negative_int(self.order_count, field_name="order_count")
        total_weight_g = _require_non_negative_int(self.total_weight_g, field_name="total_weight_g")
        is_observed = _require_bool(self.is_observed, field_name="is_observed")

        if not is_observed and (order_count != 0 or total_weight_g != 0):
            raise DomainValidationError(
                "Unobserved bucket (is_observed=False) must have zero order_count "
                "and total_weight_g",
                details={
                    "zone_id": self.zone_id,
                    "bucket_start": format_utc_iso(aligned_bucket),
                    "order_count": order_count,
                    "total_weight_g": total_weight_g,
                },
            )

    def to_canonical_dict(self) -> dict[str, Any]:
        """Return canonical JSON-serializable representation for deterministic hashing."""
        return {
            "bucket_start": format_utc_iso(self.bucket_start),
            "h3_resolution": self.h3_resolution,
            "is_observed": self.is_observed,
            "order_count": self.order_count,
            "total_weight_g": self.total_weight_g,
            "zone_id": self.zone_id,
        }


@dataclass(frozen=True)
class CalendarWeatherContext:
    """Optional external calendar/weather signal keyed by bucket_start <= as_of."""

    bucket_start: datetime
    is_friday_cairo: bool
    is_ramadan: bool | None = None
    weather_factor: float | None = None

    def __post_init__(self) -> None:
        aligned_bucket = require_aligned_bucket_utc(self.bucket_start, field_name="bucket_start")
        object.__setattr__(self, "bucket_start", aligned_bucket)
        _require_bool(self.is_friday_cairo, field_name="is_friday_cairo")

        if self.is_ramadan is not None:
            _require_bool(self.is_ramadan, field_name="is_ramadan")

        if self.weather_factor is not None:
            checked_weather = _require_finite_float(
                self.weather_factor, field_name="weather_factor"
            )
            if checked_weather < 0.0:
                raise DomainValidationError(
                    "weather_factor must be non-negative",
                    details={"weather_factor": checked_weather},
                )
            object.__setattr__(self, "weather_factor", checked_weather)


@dataclass(frozen=True)
class DemandFeatureRow:
    """Leakage-safe feature vector shared identically across offline training and online serving."""

    feature_version: int
    zone_id: str
    h3_resolution: int
    as_of: datetime
    target_bucket_start: datetime
    horizon_minutes: int
    cairo_hour: int
    cairo_minute: int
    cairo_day_of_week: int
    is_friday: bool
    hour_sin: float
    hour_cos: float
    is_new_zone: bool
    missing_lag_count: int
    lag_1_bucket: int | None
    lag_4_buckets: int | None
    lag_96_buckets: int | None
    lag_672_buckets: int | None
    rolling_mean_4: float | None
    rolling_mean_16: float | None
    rolling_observed_count_16: int
    is_ramadan: bool | None = None
    weather_factor: float | None = None

    def __post_init__(self) -> None:
        feature_version = _require_strict_int(self.feature_version, field_name="feature_version")
        if feature_version != FEATURE_SCHEMA_VERSION:
            raise DomainValidationError(
                f"Unsupported feature_version {feature_version}; expected {FEATURE_SCHEMA_VERSION}",
                details={"feature_version": feature_version},
            )

        checked_res = _validate_configured_h3_resolution(self.h3_resolution)
        validate_h3_resolution(self.zone_id, expected_resolution=checked_res)

        as_of_utc = require_aligned_bucket_utc(self.as_of, field_name="as_of")
        target_utc = require_aligned_bucket_utc(
            self.target_bucket_start, field_name="target_bucket_start"
        )
        object.__setattr__(self, "as_of", as_of_utc)
        object.__setattr__(self, "target_bucket_start", target_utc)

        horizon = validate_horizon_minutes(self.horizon_minutes)
        expected_target = as_of_utc + timedelta(minutes=horizon - BUCKET_MINUTES)
        if target_utc < as_of_utc or target_utc != expected_target:
            raise DomainValidationError(
                "target_bucket_start must equal as_of + (horizon_minutes - 15m) and be >= as_of",
                details={
                    "as_of": format_utc_iso(as_of_utc),
                    "target_bucket_start": format_utc_iso(target_utc),
                    "expected_target_bucket_start": format_utc_iso(expected_target),
                    "horizon_minutes": horizon,
                },
            )

        cairo_hour = _require_strict_int(self.cairo_hour, field_name="cairo_hour")
        if not 0 <= cairo_hour <= 23:
            raise DomainValidationError("cairo_hour must be in 0..23")

        cairo_minute = _require_strict_int(self.cairo_minute, field_name="cairo_minute")
        if cairo_minute not in _VALID_CAIRO_MINUTES:
            raise DomainValidationError("cairo_minute must be one of 0, 15, 30, 45")

        cairo_dow = _require_strict_int(self.cairo_day_of_week, field_name="cairo_day_of_week")
        if not 0 <= cairo_dow <= 6:
            raise DomainValidationError("cairo_day_of_week must be in 0..6")

        is_friday = _require_bool(self.is_friday, field_name="is_friday")
        if is_friday != (cairo_dow == 4):
            raise DomainValidationError("is_friday must equal (cairo_day_of_week == 4)")

        object.__setattr__(
            self, "hour_sin", _require_finite_float(self.hour_sin, field_name="hour_sin")
        )
        object.__setattr__(
            self, "hour_cos", _require_finite_float(self.hour_cos, field_name="hour_cos")
        )

        _require_bool(self.is_new_zone, field_name="is_new_zone")

        lags = (
            ("lag_1_bucket", self.lag_1_bucket),
            ("lag_4_buckets", self.lag_4_buckets),
            ("lag_96_buckets", self.lag_96_buckets),
            ("lag_672_buckets", self.lag_672_buckets),
        )
        computed_missing = 0
        for lag_name, lag_val in lags:
            if lag_val is None:
                computed_missing += 1
            else:
                _require_non_negative_int(lag_val, field_name=lag_name)

        missing_lag_count = _require_non_negative_int(
            self.missing_lag_count, field_name="missing_lag_count"
        )
        if missing_lag_count != computed_missing:
            raise DomainValidationError(
                f"missing_lag_count ({missing_lag_count}) does not match actual None lags "
                f"({computed_missing})"
            )

        if self.is_new_zone and computed_missing != 4:
            raise DomainValidationError("is_new_zone=True requires all historical lags to be None")

        for mean_name, mean_val in (
            ("rolling_mean_4", self.rolling_mean_4),
            ("rolling_mean_16", self.rolling_mean_16),
        ):
            if mean_val is not None:
                checked_mean = _require_finite_float(mean_val, field_name=mean_name)
                if checked_mean < 0.0:
                    raise DomainValidationError(f"{mean_name} must be non-negative")
                object.__setattr__(self, mean_name, checked_mean)

        obs_16 = _require_non_negative_int(
            self.rolling_observed_count_16, field_name="rolling_observed_count_16"
        )
        if obs_16 > 16:
            raise DomainValidationError("rolling_observed_count_16 cannot exceed 16")
        if obs_16 == 0 and self.rolling_mean_16 is not None:
            raise DomainValidationError(
                "rolling_mean_16 must be None when rolling_observed_count_16 == 0"
            )
        if obs_16 > 0 and self.rolling_mean_16 is None:
            raise DomainValidationError(
                "rolling_mean_16 cannot be None when rolling_observed_count_16 > 0"
            )
        if self.is_new_zone and (obs_16 != 0 or self.rolling_mean_4 is not None):
            raise DomainValidationError(
                "is_new_zone=True requires zero observed rolling counts and None rolling means"
            )

        if self.is_ramadan is not None:
            _require_bool(self.is_ramadan, field_name="is_ramadan")
        if self.weather_factor is not None:
            checked_weather = _require_finite_float(
                self.weather_factor, field_name="weather_factor"
            )
            if checked_weather < 0.0:
                raise DomainValidationError("weather_factor must be non-negative")
            object.__setattr__(self, "weather_factor", checked_weather)

    def to_canonical_dict(self) -> dict[str, Any]:
        """Return canonical JSON-serializable representation for deterministic hashing."""
        return {
            "as_of": format_utc_iso(self.as_of),
            "cairo_day_of_week": self.cairo_day_of_week,
            "cairo_hour": self.cairo_hour,
            "cairo_minute": self.cairo_minute,
            "feature_version": self.feature_version,
            "h3_resolution": self.h3_resolution,
            "horizon_minutes": self.horizon_minutes,
            "hour_cos": self.hour_cos,
            "hour_sin": self.hour_sin,
            "is_friday": self.is_friday,
            "is_new_zone": self.is_new_zone,
            "is_ramadan": self.is_ramadan,
            "lag_1_bucket": self.lag_1_bucket,
            "lag_4_buckets": self.lag_4_buckets,
            "lag_96_buckets": self.lag_96_buckets,
            "lag_672_buckets": self.lag_672_buckets,
            "missing_lag_count": self.missing_lag_count,
            "rolling_mean_4": self.rolling_mean_4,
            "rolling_mean_16": self.rolling_mean_16,
            "rolling_observed_count_16": self.rolling_observed_count_16,
            "target_bucket_start": format_utc_iso(self.target_bucket_start),
            "weather_factor": self.weather_factor,
            "zone_id": self.zone_id,
        }


def aggregate_order_events_to_buckets(
    events: Sequence[EventEnvelope],
    *,
    h3_resolution: int = H3_RESOLUTION,
    start_utc: datetime | None = None,
    end_utc: datetime | None = None,
) -> tuple[ZoneBucketObservation, ...]:
    """Aggregate canonical order.created events into 15-minute UTC H3 zone buckets.

    Zero-count observed buckets are filled ONLY within an explicitly bounded
    [start_utc, end_utc) observation window for zones observed in the events,
    never fabricating future or unbounded buckets.
    """
    checked_res = _validate_configured_h3_resolution(h3_resolution)

    aligned_start: datetime | None = None
    aligned_end: datetime | None = None
    if start_utc is not None:
        aligned_start = require_aligned_bucket_utc(start_utc, field_name="start_utc")
    if end_utc is not None:
        aligned_end = require_aligned_bucket_utc(end_utc, field_name="end_utc")
    if aligned_start is not None and aligned_end is not None and aligned_start >= aligned_end:
        raise DomainValidationError(
            "start_utc must be strictly before end_utc",
            details={
                "start_utc": format_utc_iso(aligned_start),
                "end_utc": format_utc_iso(aligned_end),
            },
        )

    seen_event_ids: set[UUID] = set()
    seen_order_ids: set[UUID] = set()
    counts: dict[tuple[str, datetime], int] = {}
    weights: dict[tuple[str, datetime], int] = {}
    known_zones: set[str] = set()

    for event in events:
        if not isinstance(event, EventEnvelope):
            raise DomainValidationError(
                f"Expected EventEnvelope instance, got {type(event).__name__}"
            )
        if event.event_id in seen_event_ids:
            raise DomainValidationError(
                f"Duplicate event_id in event stream: {event.event_id}",
                details={"event_id": str(event.event_id)},
            )
        seen_event_ids.add(event.event_id)

        if event.event_type != EventType.ORDER_CREATED:
            continue

        parsed = event.parse_payload()
        if not isinstance(parsed, OrderCreatedPayload):
            raise DomainValidationError("Invalid payload type for order.created event")
        if parsed.order_id in seen_order_ids:
            raise DomainValidationError(
                f"Duplicate order.created event for order_id: {parsed.order_id}",
                details={"order_id": str(parsed.order_id)},
            )
        seen_order_ids.add(parsed.order_id)

        bucket_start = align_bucket_start_utc(event.occurred_at)
        if aligned_start is not None and bucket_start < aligned_start:
            continue
        if aligned_end is not None and bucket_start >= aligned_end:
            continue

        zone_id = point_to_h3(
            latitude=parsed.customer_location.latitude,
            longitude=parsed.customer_location.longitude,
            resolution=checked_res,
        )
        known_zones.add(zone_id)
        key = (zone_id, bucket_start)
        counts[key] = counts.get(key, 0) + 1
        weights[key] = weights.get(key, 0) + parsed.weight_g

    observations: list[ZoneBucketObservation] = []
    if aligned_start is not None and aligned_end is not None:
        sorted_zones = sorted(known_zones)
        cursor = aligned_start
        while cursor < aligned_end:
            for zone_id in sorted_zones:
                key = (zone_id, cursor)
                observations.append(
                    ZoneBucketObservation(
                        zone_id=zone_id,
                        h3_resolution=checked_res,
                        bucket_start=cursor,
                        order_count=counts.get(key, 0),
                        total_weight_g=weights.get(key, 0),
                        is_observed=True,
                    )
                )
            cursor += BUCKET_DELTA
    else:
        for zone_id, bucket_start in sorted(counts, key=lambda pair: (pair[1], pair[0])):
            key = (zone_id, bucket_start)
            observations.append(
                ZoneBucketObservation(
                    zone_id=zone_id,
                    h3_resolution=checked_res,
                    bucket_start=bucket_start,
                    order_count=counts[key],
                    total_weight_g=weights[key],
                    is_observed=True,
                )
            )

    return tuple(observations)


def build_feature_row(
    history: Sequence[ZoneBucketObservation],
    *,
    zone_id: str,
    as_of: datetime,
    horizon_minutes: int,
    h3_resolution: int = H3_RESOLUTION,
    context: CalendarWeatherContext | None = None,
) -> DemandFeatureRow:
    """Build a leakage-safe demand feature row at cutoff `as_of` for `zone_id`.

    Single shared feature function for both offline dataset construction and
    online serving. Strictly ignores any observation with `bucket_start >= as_of`
    or `is_observed == False`, and represents missing historical lags as `None`
    (never silently substituting `0.0`).
    """
    checked_res = _validate_configured_h3_resolution(h3_resolution)
    validate_h3_resolution(zone_id, expected_resolution=checked_res)
    as_of_utc = require_aligned_bucket_utc(as_of, field_name="as_of")
    checked_horizon = validate_horizon_minutes(horizon_minutes)

    is_ramadan: bool | None = None
    weather_factor: float | None = None
    if context is not None:
        if not isinstance(context, CalendarWeatherContext):
            raise DomainValidationError(
                f"Expected CalendarWeatherContext, got {type(context).__name__}"
            )
        if context.bucket_start > as_of_utc:
            raise DomainValidationError(
                "CalendarWeatherContext bucket_start cannot be after as_of",
                details={
                    "context_bucket_start": format_utc_iso(context.bucket_start),
                    "as_of": format_utc_iso(as_of_utc),
                },
            )
        is_ramadan = context.is_ramadan
        weather_factor = context.weather_factor

    seen_zone_buckets: set[datetime] = set()
    observed_counts: dict[datetime, int] = {}

    for obs in history:
        if not isinstance(obs, ZoneBucketObservation):
            raise DomainValidationError(
                f"Expected ZoneBucketObservation in history, got {type(obs).__name__}"
            )
        if obs.h3_resolution != checked_res:
            raise DomainValidationError(
                f"Observation h3_resolution {obs.h3_resolution} does not match {checked_res}",
                details={"zone_id": obs.zone_id, "h3_resolution": obs.h3_resolution},
            )
        # Strict causal cutoff: never inspect or depend on buckets at or after as_of.
        if obs.zone_id != zone_id or obs.bucket_start >= as_of_utc:
            continue
        if obs.bucket_start in seen_zone_buckets:
            raise DomainValidationError(
                f"Duplicate historical observation for zone {zone_id} at "
                f"{format_utc_iso(obs.bucket_start)}",
                details={
                    "zone_id": zone_id,
                    "bucket_start": format_utc_iso(obs.bucket_start),
                },
            )
        seen_zone_buckets.add(obs.bucket_start)
        if obs.is_observed:
            observed_counts[obs.bucket_start] = obs.order_count

    is_new_zone = len(observed_counts) == 0

    lag_1 = observed_counts.get(as_of_utc - BUCKET_DELTA)
    lag_4 = observed_counts.get(as_of_utc - 4 * BUCKET_DELTA)
    lag_96 = observed_counts.get(as_of_utc - 96 * BUCKET_DELTA)
    lag_672 = observed_counts.get(as_of_utc - 672 * BUCKET_DELTA)
    missing_lag_count = sum(1 for lag in (lag_1, lag_4, lag_96, lag_672) if lag is None)

    window_4_values = [
        observed_counts[bucket_ts]
        for step in range(1, 5)
        if (bucket_ts := as_of_utc - step * BUCKET_DELTA) in observed_counts
    ]
    rolling_mean_4 = sum(window_4_values) / len(window_4_values) if window_4_values else None

    window_16_values = [
        observed_counts[bucket_ts]
        for step in range(1, 17)
        if (bucket_ts := as_of_utc - step * BUCKET_DELTA) in observed_counts
    ]
    rolling_observed_count_16 = len(window_16_values)
    rolling_mean_16 = (
        sum(window_16_values) / rolling_observed_count_16 if rolling_observed_count_16 > 0 else None
    )

    target_bucket_start = as_of_utc + timedelta(minutes=checked_horizon - BUCKET_MINUTES)
    cairo_dt = to_cairo_display(target_bucket_start)
    cairo_hour = cairo_dt.hour
    cairo_minute = cairo_dt.minute
    cairo_day_of_week = cairo_dt.weekday()
    is_friday = cairo_day_of_week == 4

    fractional_hour = (cairo_hour + cairo_minute / 60.0) / 24.0
    angle = 2.0 * math.pi * fractional_hour
    hour_sin = math.sin(angle)
    hour_cos = math.cos(angle)

    return DemandFeatureRow(
        feature_version=FEATURE_SCHEMA_VERSION,
        zone_id=zone_id,
        h3_resolution=checked_res,
        as_of=as_of_utc,
        target_bucket_start=target_bucket_start,
        horizon_minutes=checked_horizon,
        cairo_hour=cairo_hour,
        cairo_minute=cairo_minute,
        cairo_day_of_week=cairo_day_of_week,
        is_friday=is_friday,
        hour_sin=hour_sin,
        hour_cos=hour_cos,
        is_new_zone=is_new_zone,
        missing_lag_count=missing_lag_count,
        lag_1_bucket=lag_1,
        lag_4_buckets=lag_4,
        lag_96_buckets=lag_96,
        lag_672_buckets=lag_672,
        rolling_mean_4=rolling_mean_4,
        rolling_mean_16=rolling_mean_16,
        rolling_observed_count_16=rolling_observed_count_16,
        is_ramadan=is_ramadan,
        weather_factor=weather_factor,
    )
