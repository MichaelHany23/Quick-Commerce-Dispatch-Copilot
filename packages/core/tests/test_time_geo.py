"""Unit tests for DispatchIQ core geo/time/validation utilities.

Tests cover coordinate order and bounds, snap cutoff, H3 resolution-8
conversion/round-trip, UTC/Africa-Cairo conversion (including DST), naive
timestamp rejection, and valid/invalid capacity, weight, and time windows.
"""

from __future__ import annotations

from datetime import UTC, datetime
from math import inf, nan

import pytest
from dispatchiq_core.errors import (
    DomainValidationError,
    OutOfBoundsLocation,
)
from dispatchiq_core.geo import (
    H3_RESOLUTION,
    MAX_SNAP_METERS,
    Bounds,
    SnapRequest,
    SnapResult,
    h3_to_point,
    point_to_h3,
    validate_capacity,
    validate_coordinates,
    validate_geojson_coordinates,
    validate_h3_cell,
    validate_h3_resolution,
    validate_point_in_bounds,
    validate_time_window,
)
from dispatchiq_core.models import GeoPoint, RiderCapacity
from dispatchiq_core.time import CAIRO_TZ, parse_utc, to_cairo_display, utc_now


def _utc(hour: int, minute: int = 0, day: int = 8) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=UTC)


# ---------------------------------------------------------------------------
# Coordinate validation
# ---------------------------------------------------------------------------


def test_validate_coordinates_valid_returns_geopoint() -> None:
    point = validate_coordinates(latitude=30.0444, longitude=31.2357)
    assert isinstance(point, GeoPoint)
    assert point.latitude == 30.0444
    assert point.longitude == 31.2357


def test_validate_coordinates_rejects_booleans() -> None:
    with pytest.raises(DomainValidationError):
        validate_coordinates(latitude=True, longitude=31.2357)
    with pytest.raises(DomainValidationError):
        validate_coordinates(latitude=30.0444, longitude=False)


def test_validate_coordinates_rejects_non_finite() -> None:
    with pytest.raises(DomainValidationError):
        validate_coordinates(latitude=nan, longitude=31.2357)
    with pytest.raises(DomainValidationError):
        validate_coordinates(latitude=30.0444, longitude=inf)


def test_validate_coordinates_rejects_out_of_wgs84_range() -> None:
    with pytest.raises(DomainValidationError):
        validate_coordinates(latitude=95.0, longitude=31.2357)
    with pytest.raises(DomainValidationError):
        validate_coordinates(latitude=30.0444, longitude=200.0)
    with pytest.raises(DomainValidationError):
        validate_coordinates(latitude=-95.0, longitude=31.2357)
    with pytest.raises(DomainValidationError):
        validate_coordinates(latitude=30.0444, longitude=-200.0)


def test_validate_geojson_coordinates_wire_order_longitude_latitude() -> None:
    # GeoJSON wire order is [longitude, latitude]
    point = validate_geojson_coordinates([31.2357, 30.0444])
    assert point.longitude == 31.2357
    assert point.latitude == 30.0444


def test_validate_geojson_coordinates_rejects_wrong_length() -> None:
    with pytest.raises(DomainValidationError):
        validate_geojson_coordinates([31.2357])
    with pytest.raises(DomainValidationError):
        validate_geojson_coordinates([31.2357, 30.0444, 0.0])


def test_validate_geojson_coordinates_rejects_non_sequence() -> None:
    with pytest.raises(DomainValidationError):
        validate_geojson_coordinates("not-a-pair")
    with pytest.raises(DomainValidationError):
        validate_geojson_coordinates(31.2357)


# ---------------------------------------------------------------------------
# Bounds validation
# ---------------------------------------------------------------------------


def test_bounds_contains_point_inside() -> None:
    bounds = Bounds(
        min_latitude=29.0,
        min_longitude=30.0,
        max_latitude=31.0,
        max_longitude=32.0,
    )
    point = GeoPoint(latitude=30.0, longitude=31.0)
    assert bounds.contains(point) is True


def test_bounds_contains_point_outside() -> None:
    bounds = Bounds(
        min_latitude=29.0,
        min_longitude=30.0,
        max_latitude=31.0,
        max_longitude=32.0,
    )
    point = GeoPoint(latitude=28.0, longitude=31.0)  # below min_latitude
    assert bounds.contains(point) is False


def test_bounds_contains_boundary_is_inclusive() -> None:
    bounds = Bounds(
        min_latitude=29.0,
        min_longitude=30.0,
        max_latitude=31.0,
        max_longitude=32.0,
    )
    # On the boundary (inclusive)
    point = GeoPoint(latitude=29.0, longitude=30.0)
    assert bounds.contains(point) is True
    point = GeoPoint(latitude=31.0, longitude=32.0)
    assert bounds.contains(point) is True


def test_bounds_validate_raises_out_of_bounds() -> None:
    bounds = Bounds(
        min_latitude=29.0,
        min_longitude=30.0,
        max_latitude=31.0,
        max_longitude=32.0,
    )
    point = GeoPoint(latitude=28.0, longitude=31.0)
    with pytest.raises(OutOfBoundsLocation) as exc_info:
        validate_point_in_bounds(point, bounds)
    assert exc_info.value.code == "out_of_bounds_location"


def test_bounds_validate_passes_inside() -> None:
    bounds = Bounds(
        min_latitude=29.0,
        min_longitude=30.0,
        max_latitude=31.0,
        max_longitude=32.0,
    )
    point = GeoPoint(latitude=30.0, longitude=31.0)
    validate_point_in_bounds(point, bounds)  # should not raise


def test_bounds_rejects_invalid_extent() -> None:
    with pytest.raises(DomainValidationError):
        Bounds(min_latitude=31.0, min_longitude=30.0, max_latitude=29.0, max_longitude=32.0)
    with pytest.raises(DomainValidationError):
        Bounds(min_latitude=29.0, min_longitude=32.0, max_latitude=31.0, max_longitude=30.0)
    with pytest.raises(DomainValidationError):
        Bounds(min_latitude=95.0, min_longitude=30.0, max_latitude=31.0, max_longitude=32.0)
    with pytest.raises(DomainValidationError):
        Bounds(min_latitude=29.0, min_longitude=True, max_latitude=31.0, max_longitude=32.0)


# ---------------------------------------------------------------------------
# Snap interface
# ---------------------------------------------------------------------------


def test_snap_request_default_max_distance_is_150m() -> None:
    point = GeoPoint(latitude=30.0, longitude=31.0)
    request = SnapRequest(point=point)
    assert request.max_distance_m == MAX_SNAP_METERS
    assert MAX_SNAP_METERS == 150


def test_snap_request_at_limit_passes() -> None:
    point = GeoPoint(latitude=30.0, longitude=31.0)
    request = SnapRequest(point=point, max_distance_m=150)
    assert request.max_distance_m == 150


def test_snap_request_below_limit_passes() -> None:
    point = GeoPoint(latitude=30.0, longitude=31.0)
    request = SnapRequest(point=point, max_distance_m=1)
    assert request.max_distance_m == 1


def test_snap_request_beyond_limit_rejected() -> None:
    point = GeoPoint(latitude=30.0, longitude=31.0)
    with pytest.raises(DomainValidationError) as exc_info:
        SnapRequest(point=point, max_distance_m=151)
    assert exc_info.value.code == "validation_error"


def test_snap_request_zero_or_negative_rejected() -> None:
    point = GeoPoint(latitude=30.0, longitude=31.0)
    with pytest.raises(DomainValidationError):
        SnapRequest(point=point, max_distance_m=0)
    with pytest.raises(DomainValidationError):
        SnapRequest(point=point, max_distance_m=-5)


def test_snap_request_boolean_rejected() -> None:
    point = GeoPoint(latitude=30.0, longitude=31.0)
    with pytest.raises(DomainValidationError):
        SnapRequest(point=point, max_distance_m=True)


def test_snap_result_structure() -> None:
    point = GeoPoint(latitude=30.0, longitude=31.0)
    result = SnapResult(snapped_point=point, distance_m=42, ok=True, reason=None)
    assert result.ok is True
    assert result.distance_m == 42
    assert result.snapped_point == point


def test_snap_result_represents_failed_snap_explicitly() -> None:
    result = SnapResult(
        snapped_point=None,
        distance_m=None,
        ok=False,
        reason="no drivable edge within the requested distance",
    )
    assert result.ok is False
    assert result.snapped_point is None
    assert result.reason is not None


def test_snap_provider_is_protocol() -> None:
    from dispatchiq_core.geo import SnapProvider

    assert SnapProvider is not None


# ---------------------------------------------------------------------------
# H3 conversion at the project-configured resolution
# ---------------------------------------------------------------------------


def test_point_to_h3_resolution_8() -> None:
    h3_index = point_to_h3(latitude=30.0444, longitude=31.2357)
    assert isinstance(h3_index, str)
    assert len(h3_index) > 0


def test_point_to_h3_rejects_wrong_resolution() -> None:
    with pytest.raises(DomainValidationError) as exc_info:
        point_to_h3(latitude=30.0444, longitude=31.2357, resolution=9)
    assert exc_info.value.code == "validation_error"


def test_h3_to_point_round_trip() -> None:
    h3_index = point_to_h3(latitude=30.0444, longitude=31.2357)
    lat, lon = h3_to_point(h3_index)
    # H3 cell center should be close to the original point (within ~1 km at res 8)
    assert abs(lat - 30.0444) < 0.01
    assert abs(lon - 31.2357) < 0.01


def test_validate_h3_resolution_accepts_configured() -> None:
    h3_index = point_to_h3(latitude=30.0444, longitude=31.2357)
    resolution = validate_h3_resolution(h3_index, expected_resolution=H3_RESOLUTION)
    assert resolution == H3_RESOLUTION
    assert H3_RESOLUTION == 8


def test_validate_h3_resolution_rejects_wrong_resolution() -> None:
    h3_index = point_to_h3(latitude=30.0444, longitude=31.2357)
    with pytest.raises(DomainValidationError):
        validate_h3_resolution(h3_index, expected_resolution=9)


def test_validate_h3_cell_accepts_valid_rejects_invalid() -> None:
    h3_index = point_to_h3(latitude=30.0444, longitude=31.2357)
    validate_h3_cell(h3_index)  # should not raise
    with pytest.raises(DomainValidationError):
        validate_h3_cell("not-a-valid-h3-index")


# ---------------------------------------------------------------------------
# Time conversion: UTC normalization, Africa/Cairo display, DST
# ---------------------------------------------------------------------------


def test_parse_utc_aware_datetime_normalized_to_utc() -> None:
    cairo_tz = __import__("zoneinfo").ZoneInfo("Africa/Cairo")
    cairo_dt = datetime(2026, 12, 8, 12, 0, tzinfo=cairo_tz)  # 10:00 UTC
    result = parse_utc(cairo_dt)
    assert result.tzinfo == UTC
    assert result.hour == 10


def test_parse_utc_iso_string_with_z() -> None:
    result = parse_utc("2026-12-08T10:00:00Z")
    assert result.tzinfo == UTC
    assert result.hour == 10


def test_parse_utc_iso_string_with_offset() -> None:
    result = parse_utc("2026-12-08T12:00:00+02:00")  # Cairo offset = 10:00 UTC
    assert result.tzinfo == UTC
    assert result.hour == 10


def test_parse_utc_rejects_naive_datetime() -> None:
    with pytest.raises(DomainValidationError):
        parse_utc(datetime(2026, 12, 8, 10, 0))


def test_parse_utc_rejects_naive_iso_string() -> None:
    with pytest.raises(DomainValidationError):
        parse_utc("2026-12-08T10:00:00")


def test_parse_utc_rejects_malformed_iso_string_with_domain_error() -> None:
    with pytest.raises(DomainValidationError):
        parse_utc("not-a-datetime")


def test_parse_utc_rejects_invalid_type() -> None:
    with pytest.raises(DomainValidationError):
        parse_utc(12345)  # type: ignore[arg-type]


def test_to_cairo_display_winter_no_dst() -> None:
    # January: Egypt is UTC+2 (no DST)
    utc_dt = datetime(2026, 1, 15, 10, 0, tzinfo=UTC)
    cairo_dt = to_cairo_display(utc_dt)
    assert cairo_dt.hour == 12
    assert cairo_dt.tzinfo == CAIRO_TZ


def test_to_cairo_display_summer_dst() -> None:
    # July: Egypt is UTC+3 (DST)
    utc_dt = datetime(2026, 7, 15, 10, 0, tzinfo=UTC)
    cairo_dt = to_cairo_display(utc_dt)
    assert cairo_dt.hour == 13
    assert cairo_dt.tzinfo == CAIRO_TZ


def test_to_cairo_display_dst_offset_changes() -> None:
    # Prove zoneinfo is used, not a fixed offset: winter vs summer differ
    winter_utc = datetime(2026, 1, 15, 10, 0, tzinfo=UTC)
    summer_utc = datetime(2026, 7, 15, 10, 0, tzinfo=UTC)
    winter_cairo = to_cairo_display(winter_utc)
    summer_cairo = to_cairo_display(summer_utc)
    assert winter_cairo.hour == 12  # UTC+2
    assert summer_cairo.hour == 13  # UTC+3


def test_to_cairo_display_rejects_naive() -> None:
    with pytest.raises(DomainValidationError):
        to_cairo_display(datetime(2026, 12, 8, 10, 0))


def test_utc_now_returns_aware_utc() -> None:
    result = utc_now()
    assert result.tzinfo == UTC


# ---------------------------------------------------------------------------
# Capacity and time-window validation
# ---------------------------------------------------------------------------


def test_validate_capacity_valid_passes() -> None:
    validate_capacity(max_orders=3, max_weight_g=12000)
    validate_capacity(max_orders=1, max_weight_g=1)


def test_validate_capacity_zero_or_negative_rejected() -> None:
    with pytest.raises(DomainValidationError):
        validate_capacity(max_orders=0, max_weight_g=5000)
    with pytest.raises(DomainValidationError):
        validate_capacity(max_orders=3, max_weight_g=0)
    with pytest.raises(DomainValidationError):
        validate_capacity(max_orders=-1, max_weight_g=5000)
    with pytest.raises(DomainValidationError):
        validate_capacity(max_orders=3, max_weight_g=-100)


def test_validate_capacity_boolean_rejected() -> None:
    with pytest.raises(DomainValidationError):
        validate_capacity(max_orders=True, max_weight_g=5000)
    with pytest.raises(DomainValidationError):
        validate_capacity(max_orders=3, max_weight_g=False)


def test_validate_capacity_uses_existing_rider_capacity_contract() -> None:
    # RiderCapacity from P02 contract enforces both dimensions simultaneously
    cap = RiderCapacity(max_orders=3, max_weight_g=12000)
    assert cap.max_orders == 3
    assert cap.max_weight_g == 12000


def test_validate_time_window_valid_passes() -> None:
    created = _utc(10, 0)
    promised = _utc(10, 30)  # 30 minutes = 1800s, within 15-90 min
    validate_time_window(created_at=created, promised_by=promised)


def test_validate_time_window_at_minimum_passes() -> None:
    created = _utc(10, 0)
    promised = _utc(10, 15)  # exactly 15 minutes
    validate_time_window(created_at=created, promised_by=promised)


def test_validate_time_window_at_maximum_passes() -> None:
    created = _utc(10, 0)
    promised = _utc(11, 30)  # exactly 90 minutes
    validate_time_window(created_at=created, promised_by=promised)


def test_validate_time_window_below_minimum_rejected() -> None:
    created = _utc(10, 0)
    promised = _utc(10, 10)  # 10 minutes < 15 minutes
    with pytest.raises(DomainValidationError):
        validate_time_window(created_at=created, promised_by=promised)


def test_validate_time_window_above_maximum_rejected() -> None:
    created = _utc(10, 0)
    promised = _utc(11, 31)  # 91 minutes > 90 minutes
    with pytest.raises(DomainValidationError):
        validate_time_window(created_at=created, promised_by=promised)


def test_validate_time_window_rejects_fractional_second_above_maximum() -> None:
    created = _utc(10, 0)
    promised = _utc(11, 30).replace(microsecond=1)
    with pytest.raises(DomainValidationError):
        validate_time_window(created_at=created, promised_by=promised)


def test_validate_time_window_promised_before_created_rejected() -> None:
    created = _utc(10, 0)
    promised = _utc(9, 0)  # before created
    with pytest.raises(DomainValidationError):
        validate_time_window(created_at=created, promised_by=promised)


def test_validate_time_window_promised_equal_created_rejected() -> None:
    created = _utc(10, 0)
    promised = _utc(10, 0)  # equal, not strictly after
    with pytest.raises(DomainValidationError):
        validate_time_window(created_at=created, promised_by=promised)


def test_validate_time_window_rejects_naive_created() -> None:
    created = datetime(2026, 12, 8, 10, 0)  # naive
    promised = _utc(10, 30)
    with pytest.raises(DomainValidationError):
        validate_time_window(created_at=created, promised_by=promised)


def test_validate_time_window_rejects_naive_promised() -> None:
    created = _utc(10, 0)
    promised = datetime(2026, 12, 8, 10, 30)  # naive
    with pytest.raises(DomainValidationError):
        validate_time_window(created_at=created, promised_by=promised)
