"""Shared geographic validation, bounds checking, snapping interface, and H3 conversion.

Initial D03 geographic validation scope is Cairo Governorate only (OSM relation
4103336, per ADR-003). This is not Greater Cairo and does not include Giza or
Qalyubia. Concrete numeric bounds are not hard-coded here; they are supplied
through the explicitly configured Bounds interface. ADR-003 fixes the geographic
scope but does not publish a concrete lat/lon bounding box, so no default bounds
are provided. D06 owns broader geography/simulator documentation.

Wire format uses GeoJSON [longitude, latitude]; internal fields use named
latitude/longitude.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol, runtime_checkable

from pydantic import ValidationError

from dispatchiq_core.errors import DomainValidationError, OutOfBoundsLocation
from dispatchiq_core.models import (
    MAX_PROMISE_WINDOW_S,
    MIN_PROMISE_WINDOW_S,
    GeoPoint,
    RiderCapacity,
)

# Project-configured H3 resolution. Explicit configuration; never inferred from
# an H3 index.
H3_RESOLUTION = 8

# Maximum snap distance in meters (domain contract).
MAX_SNAP_METERS = 150


class Bounds:
    """Explicitly configured geographic validation bounds.

    The bounds extent is supplied by the caller or configuration. No default
    Cairo Governorate extent is provided because ADR-003 does not publish a
    concrete lat/lon bounding box and D03 must not approximate it.
    """

    def __init__(
        self,
        min_latitude: float,
        min_longitude: float,
        max_latitude: float,
        max_longitude: float,
    ) -> None:
        import math

        for name, value in (
            ("min_latitude", min_latitude),
            ("min_longitude", min_longitude),
            ("max_latitude", max_latitude),
            ("max_longitude", max_longitude),
        ):
            if isinstance(value, bool):
                raise DomainValidationError(f"{name} cannot be a boolean")
            if not isinstance(value, int | float):
                raise DomainValidationError(f"{name} must be a number")
            value = float(value)
            if not math.isfinite(value):
                raise DomainValidationError(f"{name} must be finite")

        if not (-90.0 <= min_latitude <= 90.0):
            raise DomainValidationError(
                f"min_latitude {min_latitude} outside WGS84 range [-90, 90]"
            )
        if not (-180.0 <= min_longitude <= 180.0):
            raise DomainValidationError(
                f"min_longitude {min_longitude} outside WGS84 range [-180, 180]"
            )
        if not (-90.0 <= max_latitude <= 90.0):
            raise DomainValidationError(
                f"max_latitude {max_latitude} outside WGS84 range [-90, 90]"
            )
        if not (-180.0 <= max_longitude <= 180.0):
            raise DomainValidationError(
                f"max_longitude {max_longitude} outside WGS84 range [-180, 180]"
            )
        if min_latitude > max_latitude:
            raise DomainValidationError("min_latitude cannot exceed max_latitude")
        if min_longitude > max_longitude:
            raise DomainValidationError("min_longitude cannot exceed max_longitude")

        self.min_latitude = float(min_latitude)
        self.min_longitude = float(min_longitude)
        self.max_latitude = float(max_latitude)
        self.max_longitude = float(max_longitude)

    def contains(self, point: GeoPoint) -> bool:
        """Return True if point falls within the configured bounds (inclusive)."""
        return (
            self.min_latitude <= point.latitude <= self.max_latitude
            and self.min_longitude <= point.longitude <= self.max_longitude
        )

    def validate(self, point: GeoPoint) -> None:
        """Raise OutOfBoundsLocation if point falls outside configured bounds."""
        if not self.contains(point):
            raise OutOfBoundsLocation(
                f"Point [{point.longitude}, {point.latitude}] is outside configured bounds "
                f"[{self.min_longitude}, {self.min_latitude}, "
                f"{self.max_longitude}, {self.max_latitude}]",
                details={
                    "longitude": point.longitude,
                    "latitude": point.latitude,
                    "min_longitude": self.min_longitude,
                    "min_latitude": self.min_latitude,
                    "max_longitude": self.max_longitude,
                    "max_latitude": self.max_latitude,
                },
            )


def validate_coordinates(latitude: float, longitude: float) -> GeoPoint:
    """Validate WGS84 latitude/longitude and return a GeoPoint.

    Internal fields use named latitude/longitude. Rejects booleans, non-finite
    values, and out-of-WGS84-range coordinates with DomainValidationError.
    Wire format remains GeoJSON [longitude, latitude].
    """
    if isinstance(latitude, bool) or isinstance(longitude, bool):
        raise DomainValidationError("Latitude and longitude cannot be booleans")
    try:
        return GeoPoint(latitude=float(latitude), longitude=float(longitude))
    except (ValueError, TypeError, ValidationError) as exc:
        raise DomainValidationError(
            f"Invalid coordinates: latitude={latitude!r}, longitude={longitude!r}",
            details={"latitude": latitude, "longitude": longitude},
        ) from exc


def validate_geojson_coordinates(coordinates: Any) -> GeoPoint:
    """Validate a GeoJSON [longitude, latitude] coordinate pair.

    Rejects wrong length, non-sequence input, booleans, non-finite values,
    and out-of-WGS84-range values.
    """
    if not isinstance(coordinates, (list, tuple)) or len(coordinates) != 2:
        raise DomainValidationError(
            "GeoJSON coordinates must be a [longitude, latitude] pair",
            details={"coordinates": coordinates},
        )
    lon, lat = coordinates[0], coordinates[1]
    return validate_coordinates(latitude=lat, longitude=lon)


def validate_point_in_bounds(point: GeoPoint, bounds: Bounds) -> None:
    """Validate that a GeoPoint falls within explicitly configured bounds."""
    bounds.validate(point)


@dataclass(frozen=True)
class SnapRequest:
    """Typed request to snap a point to the nearest drivable edge.

    The actual snapping is implemented by a routing adapter (T02/D02) behind the
    SnapProvider interface. D03 defines only the request/result contract and does
    not call a live routing service or fabricate snap results.
    """

    point: GeoPoint
    max_distance_m: int = MAX_SNAP_METERS

    def __post_init__(self) -> None:
        if isinstance(self.max_distance_m, bool) or not isinstance(self.max_distance_m, int):
            raise DomainValidationError("max_distance_m must be an integer")
        if self.max_distance_m <= 0:
            raise DomainValidationError("max_distance_m must be positive")
        if self.max_distance_m > MAX_SNAP_METERS:
            raise DomainValidationError(
                f"max_distance_m {self.max_distance_m} exceeds maximum {MAX_SNAP_METERS}m",
                details={
                    "max_distance_m": self.max_distance_m,
                    "max_allowed_m": MAX_SNAP_METERS,
                },
            )


@dataclass(frozen=True)
class SnapResult:
    """Typed result of a point-to-edge snap operation."""

    snapped_point: GeoPoint | None
    distance_m: int | None
    ok: bool
    reason: str | None = None


@runtime_checkable
class SnapProvider(Protocol):
    """Interface for road-network snapping; implemented by the routing adapter.

    D03 does not implement or call a live routing service.
    """

    def snap_to_edge(self, request: SnapRequest) -> SnapResult: ...


def _import_h3() -> Any:
    """Import h3-py lazily; raise a clear error if the dependency is missing."""
    try:
        import h3  # type: ignore[import-untyped]
    except ImportError as exc:
        raise ImportError(
            "The declared h3 dependency is unavailable. Run `uv sync --locked` "
            "to install the project dependencies."
        ) from exc
    return h3


def point_to_h3(latitude: float, longitude: float, resolution: int = H3_RESOLUTION) -> str:
    """Convert WGS84 lat/lon to an H3 cell index at the configured resolution.

    Resolution is explicit project configuration (H3_RESOLUTION = 8); it is never
    inferred from an H3 index.
    """
    h3 = _import_h3()
    if isinstance(resolution, bool) or not isinstance(resolution, int):
        raise DomainValidationError("H3 resolution must be an integer")
    if resolution != H3_RESOLUTION:
        raise DomainValidationError(
            f"H3 resolution {resolution} is not the configured resolution {H3_RESOLUTION}",
            details={
                "resolution": resolution,
                "configured_resolution": H3_RESOLUTION,
            },
        )
    point = validate_coordinates(latitude=latitude, longitude=longitude)
    return h3.latlng_to_cell(point.latitude, point.longitude, resolution)  # type: ignore[no-any-return]


def h3_to_point(h3_index: str) -> tuple[float, float]:
    """Convert an H3 cell index back to its WGS84 (latitude, longitude) center."""
    h3 = _import_h3()
    if not isinstance(h3_index, str) or not h3_index:
        raise DomainValidationError("H3 index must be a non-empty string")
    if not h3.is_valid_cell(h3_index):
        raise DomainValidationError(f"Invalid H3 index: {h3_index}")
    lat, lon = h3.cell_to_latlng(h3_index)
    return (lat, lon)


def validate_h3_resolution(h3_index: str, expected_resolution: int = H3_RESOLUTION) -> int:
    """Validate that an H3 index uses the expected resolution; return the resolution.

    The configured resolution is never inferred from an H3 index; the expected
    value is explicit project configuration.
    """
    h3 = _import_h3()
    if not isinstance(h3_index, str) or not h3_index:
        raise DomainValidationError("H3 index must be a non-empty string")
    if not h3.is_valid_cell(h3_index):
        raise DomainValidationError(f"Invalid H3 index: {h3_index}")
    resolution = h3.get_resolution(h3_index)
    if resolution != expected_resolution:
        raise DomainValidationError(
            f"H3 index resolution {resolution} does not match expected {expected_resolution}",
            details={
                "h3_index": h3_index,
                "resolution": resolution,
                "expected_resolution": expected_resolution,
            },
        )
    return resolution  # type: ignore[no-any-return]


def validate_h3_cell(h3_index: str) -> None:
    """Validate that an H3 index is syntactically valid at any resolution."""
    h3 = _import_h3()
    if not isinstance(h3_index, str) or not h3_index:
        raise DomainValidationError("H3 index must be a non-empty string")
    if not h3.is_valid_cell(h3_index):
        raise DomainValidationError(f"Invalid H3 index: {h3_index}")


def validate_capacity(max_orders: int, max_weight_g: int) -> None:
    """Validate rider capacity: both max_orders and max_weight_g must be positive integers.

    Reuses the P02-frozen RiderCapacity contract (both limits enforced
    simultaneously). Weight is in integer grams; count is a positive integer.
    """
    if isinstance(max_orders, bool) or isinstance(max_weight_g, bool):
        raise DomainValidationError("Capacity values cannot be booleans")
    try:
        RiderCapacity(max_orders=max_orders, max_weight_g=max_weight_g)
    except (ValueError, TypeError, ValidationError) as exc:
        raise DomainValidationError(
            f"Invalid rider capacity: max_orders={max_orders!r}, max_weight_g={max_weight_g!r}",
            details={"max_orders": max_orders, "max_weight_g": max_weight_g},
        ) from exc


def validate_time_window(created_at: datetime, promised_by: datetime) -> None:
    """Validate that promised_by is strictly after created_at and within
    15–90 minutes (900–5400 seconds).

    Uses UTC-aware datetimes; rejects naive datetimes. No fixed UTC offsets.
    """
    if created_at.tzinfo is None:
        raise DomainValidationError("created_at must be timezone-aware; naive datetime rejected")
    if promised_by.tzinfo is None:
        raise DomainValidationError("promised_by must be timezone-aware; naive datetime rejected")

    created_utc = created_at.astimezone(UTC)
    promised_utc = promised_by.astimezone(UTC)

    if promised_utc <= created_utc:
        raise DomainValidationError("promised_by must be strictly after created_at")

    window = promised_utc - created_utc
    min_window = timedelta(seconds=MIN_PROMISE_WINDOW_S)
    max_window = timedelta(seconds=MAX_PROMISE_WINDOW_S)
    if window < min_window or window > max_window:
        window_s = window.total_seconds()
        raise DomainValidationError(
            f"Promise window {window_s}s outside allowed "
            f"{MIN_PROMISE_WINDOW_S}-{MAX_PROMISE_WINDOW_S}s",
            details={
                "window_s": window_s,
                "min_s": MIN_PROMISE_WINDOW_S,
                "max_s": MAX_PROMISE_WINDOW_S,
            },
        )
