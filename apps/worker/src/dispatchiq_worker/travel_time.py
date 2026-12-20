"""Travel-time provider implementations for the DispatchIQ worker.

The public contract is the P02 ``TravelTimeProvider`` port: callers supply
validated ``GeoPoint`` values and receive a bounded integer-seconds matrix with
explicit ``None`` entries for unreachable pairs and source/version metadata.

Two implementations are provided:

- ``InMemoryTravelTimeProvider`` is a deterministic, network-free provider for
  tests and local wiring.
- ``OsrmTableTravelTimeProvider`` calls a locally run OSRM table service built
  from the approved Cairo asset (ADR-003). It never calls a public routing
  endpoint.

All durations are integer seconds. Floating OSRM durations are rounded up with
``math.ceil`` so routing costs never understate travel time. Explicit bounds are
required by both providers; no Cairo bounding box is hard-coded here because
D03/ADR-003 require bounds to be configured explicitly.
"""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

from dispatchiq_core.errors import DispatchIQError, DomainValidationError
from dispatchiq_core.geo import Bounds
from dispatchiq_core.models import GeoPoint
from dispatchiq_core.ports import TravelTimeMatrixResult

MAX_MATRIX_LOCATIONS = 512
IN_MEMORY_SOURCE_NAME = "in_memory_deterministic"
OSRM_SOURCE_NAME = "osrm_table"
EARTH_RADIUS_M = 6_371_000.0
_MAX_RESPONSE_BYTES = 16 * 1024 * 1024

__all__ = [
    "EARTH_RADIUS_M",
    "IN_MEMORY_SOURCE_NAME",
    "MAX_MATRIX_LOCATIONS",
    "OSRM_SOURCE_NAME",
    "InMemoryTravelTimeProvider",
    "OsrmTableConfig",
    "OsrmTableTravelTimeProvider",
    "TravelTimeProviderError",
    "TravelTimeProviderInvalidResponse",
    "TravelTimeProviderUnavailable",
]


class TravelTimeProviderError(DispatchIQError):
    """Base typed failure for routing provider operations."""

    code = "travel_time_provider_error"


class TravelTimeProviderUnavailable(TravelTimeProviderError):
    """Raised when the local routing service is unreachable or errors."""

    code = "travel_time_provider_unavailable"


class TravelTimeProviderInvalidResponse(TravelTimeProviderError):
    """Raised when a routing provider returns a malformed response."""

    code = "travel_time_invalid_response"


def _positive_int(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise DomainValidationError(
            f"{name} must be a positive integer",
            details={name: value},
        )
    return value


def _validated_max_locations(value: object) -> int:
    max_locations = _positive_int(value, "max_locations")
    if max_locations > MAX_MATRIX_LOCATIONS:
        raise DomainValidationError(
            f"max_locations cannot exceed {MAX_MATRIX_LOCATIONS}",
            details={
                "max_locations": max_locations,
                "hard_limit": MAX_MATRIX_LOCATIONS,
            },
        )
    return max_locations


def _non_empty_string(value: object, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise DomainValidationError(f"{name} must be a non-empty string")
    return value


def _validate_bounds(bounds: object) -> Bounds:
    if not isinstance(bounds, Bounds):
        raise DomainValidationError("bounds must be an explicit Bounds instance")
    return bounds


def _validate_base_url(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise DomainValidationError("base_url must be a non-empty http(s) URL")
    normalized = value.strip().rstrip("/")
    parsed = urlsplit(normalized)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise DomainValidationError("base_url must be an absolute http(s) URL with a host")
    if parsed.username is not None or parsed.password is not None:
        raise DomainValidationError("base_url must not contain credentials")
    if parsed.query or parsed.fragment:
        raise DomainValidationError("base_url must not contain a query or fragment")
    return normalized


def _validate_profile(value: object) -> str:
    if not isinstance(value, str) or not value:
        raise DomainValidationError("profile must be a non-empty routing profile name")
    if any(not (character.isalnum() or character in "_-") for character in value):
        raise DomainValidationError("profile must contain only letters, digits, '_' or '-'")
    return value


def _validate_locations(
    locations: Sequence[GeoPoint],
    *,
    bounds: Bounds,
    max_locations: int,
) -> tuple[GeoPoint, ...]:
    if isinstance(locations, (str, bytes, bytearray)):
        raise DomainValidationError("locations must be a sequence of GeoPoint values")
    try:
        items = tuple(locations)
    except TypeError as exc:
        raise DomainValidationError("locations must be a sequence of GeoPoint values") from exc
    if not items:
        raise DomainValidationError("locations must contain at least one point")
    if len(items) > max_locations:
        raise DomainValidationError(
            f"location count {len(items)} exceeds matrix limit {max_locations}",
            details={
                "location_count": len(items),
                "max_locations": max_locations,
            },
        )
    for index, point in enumerate(items):
        if not isinstance(point, GeoPoint):
            raise DomainValidationError(
                f"locations[{index}] must be a GeoPoint",
                details={"index": index},
            )
        bounds.validate(point)
    return items


def _haversine_distance_m(first: GeoPoint, second: GeoPoint) -> float:
    lat1 = math.radians(first.latitude)
    lat2 = math.radians(second.latitude)
    delta_lat = math.radians(second.latitude - first.latitude)
    delta_lon = math.radians(second.longitude - first.longitude)
    sin_lat = math.sin(delta_lat / 2.0)
    sin_lon = math.sin(delta_lon / 2.0)
    haversine = sin_lat * sin_lat + math.cos(lat1) * math.cos(lat2) * sin_lon * sin_lon
    clamped = min(1.0, max(0.0, haversine))
    return 2.0 * EARTH_RADIUS_M * math.asin(math.sqrt(clamped))


class InMemoryTravelTimeProvider:
    """Deterministic, network-free travel-time provider for tests.

    The provider uses great-circle distance divided by a configured constant
    speed and rounded up to integer seconds. It is an explicitly synthetic test
    double, not a road-network estimate for production decisions.
    """

    def __init__(
        self,
        *,
        bounds: Bounds,
        max_locations: int = MAX_MATRIX_LOCATIONS,
        speed_mps: int = 10,
        max_range_m: int | None = None,
        source_version: str = "1",
    ) -> None:
        self._bounds = _validate_bounds(bounds)
        self._max_locations = _validated_max_locations(max_locations)
        self._speed_mps = _positive_int(speed_mps, "speed_mps")
        if max_range_m is not None:
            self._max_range_m: int | None = _positive_int(max_range_m, "max_range_m")
        else:
            self._max_range_m = None
        self._source_version = _non_empty_string(source_version, "source_version")

    def compute_matrix(self, locations: Sequence[GeoPoint]) -> TravelTimeMatrixResult:
        points = _validate_locations(
            locations,
            bounds=self._bounds,
            max_locations=self._max_locations,
        )
        rows: list[tuple[int | None, ...]] = []
        for source in points:
            row: list[int | None] = []
            for target in points:
                if source.latitude == target.latitude and source.longitude == target.longitude:
                    row.append(0)
                    continue
                distance_m = _haversine_distance_m(source, target)
                if self._max_range_m is not None and distance_m > self._max_range_m:
                    row.append(None)
                    continue
                row.append(math.ceil(distance_m / self._speed_mps))
            rows.append(tuple(row))
        return TravelTimeMatrixResult(
            matrix_s=tuple(rows),
            source_name=IN_MEMORY_SOURCE_NAME,
            source_version=self._source_version,
        )


@dataclass(frozen=True)
class OsrmTableConfig:
    """Validated configuration for a local OSRM table-service adapter."""

    base_url: str
    bounds: Bounds
    timeout_s: int
    source_version: str
    max_locations: int = MAX_MATRIX_LOCATIONS
    profile: str = "driving"

    def __post_init__(self) -> None:
        object.__setattr__(self, "base_url", _validate_base_url(self.base_url))
        _validate_bounds(self.bounds)
        _positive_int(self.timeout_s, "timeout_s")
        _non_empty_string(self.source_version, "source_version")
        _validated_max_locations(self.max_locations)
        _validate_profile(self.profile)


def _parse_duration_cell(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TravelTimeProviderInvalidResponse(
            "OSRM table durations must contain numbers or null",
        )
    try:
        numeric = float(value)
    except (OverflowError, ValueError) as exc:
        raise TravelTimeProviderInvalidResponse(
            "OSRM table duration is not a finite number",
        ) from exc
    if not math.isfinite(numeric) or numeric < 0:
        raise TravelTimeProviderInvalidResponse(
            "OSRM table durations must be finite and non-negative",
        )
    return math.ceil(numeric)


class OsrmTableTravelTimeProvider:
    """Adapter for a locally hosted OSRM ``/table`` service (ADR-003)."""

    def __init__(self, config: OsrmTableConfig) -> None:
        if not isinstance(config, OsrmTableConfig):
            raise DomainValidationError("config must be an OsrmTableConfig instance")
        self._config = config

    def compute_matrix(self, locations: Sequence[GeoPoint]) -> TravelTimeMatrixResult:
        points = _validate_locations(
            locations,
            bounds=self._config.bounds,
            max_locations=self._config.max_locations,
        )
        unique_points: list[GeoPoint] = []
        original_to_unique: list[int] = []
        point_indices: dict[tuple[float, float], int] = {}
        for point in points:
            key = (point.latitude, point.longitude)
            unique_index = point_indices.get(key)
            if unique_index is None:
                unique_index = len(unique_points)
                point_indices[key] = unique_index
                unique_points.append(point)
            original_to_unique.append(unique_index)

        if len(unique_points) == 1:
            unique_matrix: list[list[int | None]] = [[0]]
        else:
            unique_matrix = self._request_durations(unique_points)

        matrix_s = tuple(
            tuple(
                unique_matrix[original_to_unique[row_index]][original_to_unique[column_index]]
                for column_index in range(len(points))
            )
            for row_index in range(len(points))
        )
        return TravelTimeMatrixResult(
            matrix_s=matrix_s,
            source_name=OSRM_SOURCE_NAME,
            source_version=self._config.source_version,
        )

    def _request_durations(self, points: Sequence[GeoPoint]) -> list[list[int | None]]:
        coordinate_text = ";".join(f"{point.longitude!r},{point.latitude!r}" for point in points)
        path = (
            f"/table/v1/{quote(self._config.profile, safe='')}/{quote(coordinate_text, safe=',;')}"
        )
        url = f"{self._config.base_url}{path}?annotations=duration"
        request = Request(
            url,
            headers={
                "Accept": "application/json",
                "User-Agent": "DispatchIQ/0.1",
            },
            method="GET",
        )
        try:
            with urlopen(request, timeout=self._config.timeout_s) as response:
                body = response.read(_MAX_RESPONSE_BYTES + 1)
        except HTTPError as exc:
            raise TravelTimeProviderUnavailable(
                "OSRM table service returned an HTTP error",
                details={"status_code": exc.code},
            ) from exc
        except (TimeoutError, URLError, OSError) as exc:
            raise TravelTimeProviderUnavailable(
                "OSRM table service is unavailable",
            ) from exc
        if len(body) > _MAX_RESPONSE_BYTES:
            raise TravelTimeProviderInvalidResponse(
                "OSRM table response exceeds the maximum allowed size",
            )
        try:
            payload: Any = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise TravelTimeProviderInvalidResponse(
                "OSRM table response is not valid UTF-8 JSON",
            ) from exc
        if not isinstance(payload, dict):
            raise TravelTimeProviderInvalidResponse(
                "OSRM table response must be a JSON object",
            )
        code = payload.get("code")
        if code != "Ok":
            if isinstance(code, str) and code:
                raise TravelTimeProviderError(
                    "OSRM table service could not compute the requested matrix",
                    details={"osrm_code": code[:64]},
                )
            raise TravelTimeProviderInvalidResponse(
                "OSRM table response is missing a valid code",
            )
        durations: Any = payload.get("durations")
        expected = len(points)
        if not isinstance(durations, list) or len(durations) != expected:
            raise TravelTimeProviderInvalidResponse(
                "OSRM table response has an invalid durations shape",
            )
        parsed: list[list[int | None]] = []
        for row in durations:
            if not isinstance(row, list) or len(row) != expected:
                raise TravelTimeProviderInvalidResponse(
                    "OSRM table response has an invalid durations shape",
                )
            parsed.append([_parse_duration_cell(value) for value in row])
        for index in range(expected):
            parsed[index][index] = 0
        return parsed
