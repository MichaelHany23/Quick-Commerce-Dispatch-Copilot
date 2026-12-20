"""Offline-focused tests for the DispatchIQ travel-time providers."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Sequence
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import TracebackType
from typing import Any, cast

import pytest
from dispatchiq_core.errors import DomainValidationError, OutOfBoundsLocation
from dispatchiq_core.geo import Bounds
from dispatchiq_core.models import GeoPoint
from dispatchiq_core.ports import TravelTimeProvider
from dispatchiq_worker.travel_time import (
    IN_MEMORY_SOURCE_NAME,
    MAX_MATRIX_LOCATIONS,
    OSRM_SOURCE_NAME,
    InMemoryTravelTimeProvider,
    OsrmTableConfig,
    OsrmTableTravelTimeProvider,
    TravelTimeProviderError,
    TravelTimeProviderInvalidResponse,
    TravelTimeProviderUnavailable,
)

STORE_POINT = GeoPoint(latitude=30.0, longitude=31.0)
NORTH_POINT = GeoPoint(latitude=30.001, longitude=31.0)
EAST_POINT = GeoPoint(latitude=30.0, longitude=31.001)
OUTSIDE_POINT = GeoPoint(latitude=30.5, longitude=31.5)


class _StubOsrmServer:
    """Tiny loopback HTTP server returning a configured OSRM response."""

    def __init__(self, body: bytes, *, status: int = 200, delay_s: float = 0.0) -> None:
        self._body = body
        self._status = status
        self._delay_s = delay_s
        self.requests: list[str] = []
        outer = self

        class _Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                outer.requests.append(self.path)
                if outer._delay_s > 0:
                    time.sleep(outer._delay_s)
                self.send_response(outer._status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(outer._body)))
                self.end_headers()
                try:
                    self.wfile.write(outer._body)
                except OSError:
                    return

            def log_message(self, format: str, *args: Any) -> None:
                return

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        port = int(self._server.server_address[1])
        return f"http://127.0.0.1:{port}"

    def __enter__(self) -> _StubOsrmServer:
        self._thread.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)


def _json_body(value: object) -> bytes:
    return json.dumps(value).encode("utf-8")


def _osrm_provider(
    base_url: str,
    bounds: Bounds,
    *,
    timeout_s: int = 5,
    max_locations: int = MAX_MATRIX_LOCATIONS,
    source_version: str = "manifest-v1",
) -> OsrmTableTravelTimeProvider:
    return OsrmTableTravelTimeProvider(
        OsrmTableConfig(
            base_url=base_url,
            bounds=bounds,
            timeout_s=timeout_s,
            source_version=source_version,
            max_locations=max_locations,
        )
    )


@pytest.fixture
def cairo_bounds() -> Bounds:
    return Bounds(
        min_latitude=29.9,
        min_longitude=30.9,
        max_latitude=30.2,
        max_longitude=31.1,
    )


def test_in_memory_provider_is_deterministic_and_uses_integer_seconds(
    cairo_bounds: Bounds,
) -> None:
    provider = InMemoryTravelTimeProvider(
        bounds=cairo_bounds,
        speed_mps=100,
        source_version="test-v1",
    )

    points = (STORE_POINT, NORTH_POINT, EAST_POINT)
    first = provider.compute_matrix(points)
    second = provider.compute_matrix(points)

    assert isinstance(provider, TravelTimeProvider)
    assert first == second
    assert first.source_name == IN_MEMORY_SOURCE_NAME
    assert first.source_version == "test-v1"
    assert first.matrix_s == (
        (0, 2, 1),
        (2, 0, 2),
        (1, 2, 0),
    )


def test_in_memory_provider_same_point_and_duplicate_coordinates_are_zero(
    cairo_bounds: Bounds,
) -> None:
    provider = InMemoryTravelTimeProvider(bounds=cairo_bounds, speed_mps=100)

    result = provider.compute_matrix((STORE_POINT, STORE_POINT, NORTH_POINT))

    assert result.matrix_s[0][0] == 0
    assert result.matrix_s[0][1] == 0
    assert result.matrix_s[1][0] == 0
    assert result.matrix_s[1][1] == 0
    assert result.matrix_s[2][2] == 0
    assert result.matrix_s[0][2] == result.matrix_s[1][2]


def test_in_memory_provider_marks_unreachable_pairs_explicitly(
    cairo_bounds: Bounds,
) -> None:
    provider = InMemoryTravelTimeProvider(
        bounds=cairo_bounds,
        speed_mps=100,
        max_range_m=100,
    )

    result = provider.compute_matrix((STORE_POINT, NORTH_POINT, EAST_POINT))

    assert result.matrix_s == (
        (0, None, 1),
        (None, 0, None),
        (1, None, 0),
    )


def test_in_memory_provider_rejects_out_of_bounds_point(cairo_bounds: Bounds) -> None:
    provider = InMemoryTravelTimeProvider(bounds=cairo_bounds)

    with pytest.raises(OutOfBoundsLocation) as exc_info:
        provider.compute_matrix((STORE_POINT, OUTSIDE_POINT))

    assert exc_info.value.code == "out_of_bounds_location"


def test_in_memory_provider_validates_inputs(cairo_bounds: Bounds) -> None:
    provider = InMemoryTravelTimeProvider(bounds=cairo_bounds)

    with pytest.raises(DomainValidationError):
        provider.compute_matrix(())
    with pytest.raises(DomainValidationError):
        provider.compute_matrix(cast(Sequence[GeoPoint], ["not-a-point"]))


def test_in_memory_provider_enforces_configured_and_hard_matrix_caps(
    cairo_bounds: Bounds,
) -> None:
    limited = InMemoryTravelTimeProvider(bounds=cairo_bounds, max_locations=2)

    accepted = limited.compute_matrix((STORE_POINT, NORTH_POINT))
    assert len(accepted.matrix_s) == 2
    with pytest.raises(DomainValidationError) as exc_info:
        limited.compute_matrix((STORE_POINT, NORTH_POINT, EAST_POINT))
    assert exc_info.value.details["location_count"] == 3
    assert exc_info.value.details["max_locations"] == 2

    hard_limit_points = tuple(STORE_POINT for _ in range(MAX_MATRIX_LOCATIONS))
    maximum = InMemoryTravelTimeProvider(bounds=cairo_bounds)
    result = maximum.compute_matrix(hard_limit_points)
    assert len(result.matrix_s) == MAX_MATRIX_LOCATIONS
    assert all(len(row) == MAX_MATRIX_LOCATIONS for row in result.matrix_s)
    assert result.matrix_s[0][0] == 0
    assert result.matrix_s[-1][-1] == 0

    with pytest.raises(DomainValidationError):
        maximum.compute_matrix((*hard_limit_points, STORE_POINT))


def test_in_memory_provider_rejects_invalid_config(cairo_bounds: Bounds) -> None:
    with pytest.raises(DomainValidationError):
        InMemoryTravelTimeProvider(bounds=cast(Any, object()))
    with pytest.raises(DomainValidationError):
        InMemoryTravelTimeProvider(
            bounds=cairo_bounds,
            max_locations=MAX_MATRIX_LOCATIONS + 1,
        )
    with pytest.raises(DomainValidationError):
        InMemoryTravelTimeProvider(bounds=cairo_bounds, max_locations=True)
    with pytest.raises(DomainValidationError):
        InMemoryTravelTimeProvider(bounds=cairo_bounds, speed_mps=0)
    with pytest.raises(DomainValidationError):
        InMemoryTravelTimeProvider(bounds=cairo_bounds, speed_mps=True)
    with pytest.raises(DomainValidationError):
        InMemoryTravelTimeProvider(bounds=cairo_bounds, max_range_m=0)
    with pytest.raises(DomainValidationError):
        InMemoryTravelTimeProvider(bounds=cairo_bounds, source_version="  ")


def test_osrm_adapter_requests_table_and_converts_seconds_with_ceil(
    cairo_bounds: Bounds,
) -> None:
    payload = {
        "code": "Ok",
        "durations": [
            [0.0, 12.2, None],
            [7.9, 0.9, 4.0],
            [3.0, None, 0.0],
        ],
    }
    with _StubOsrmServer(_json_body(payload)) as stub:
        provider = _osrm_provider(stub.base_url, cairo_bounds)
        result = provider.compute_matrix((STORE_POINT, NORTH_POINT, EAST_POINT))

    assert isinstance(provider, TravelTimeProvider)
    assert len(stub.requests) == 1
    request_path = stub.requests[0]
    assert request_path.startswith("/table/v1/driving/")
    assert "31.0,30.0" in request_path
    assert "31.0,30.001" in request_path
    assert "31.001,30.0" in request_path
    assert request_path.endswith("?annotations=duration")
    assert result.matrix_s == (
        (0, 13, None),
        (8, 0, 4),
        (3, None, 0),
    )
    assert result.source_name == OSRM_SOURCE_NAME
    assert result.source_version == "manifest-v1"


def test_osrm_adapter_handles_duplicate_and_same_point_coordinates(
    cairo_bounds: Bounds,
) -> None:
    payload = {
        "code": "Ok",
        "durations": [
            [0.0, 12.1],
            [7.1, 0.0],
        ],
    }
    with _StubOsrmServer(_json_body(payload)) as stub:
        provider = _osrm_provider(stub.base_url, cairo_bounds)
        result = provider.compute_matrix((STORE_POINT, NORTH_POINT, STORE_POINT))

    assert len(stub.requests) == 1
    table_path = stub.requests[0].split("?", maxsplit=1)[0]
    assert table_path.count(";") == 1
    assert result.matrix_s == (
        (0, 13, 0),
        (8, 0, 8),
        (0, 13, 0),
    )


def test_osrm_adapter_single_location_returns_zero_without_request(
    cairo_bounds: Bounds,
) -> None:
    with _StubOsrmServer(_json_body({"code": "Ok", "durations": [[1.0]]})) as stub:
        provider = _osrm_provider(stub.base_url, cairo_bounds)
        result = provider.compute_matrix((STORE_POINT,))

    assert stub.requests == []
    assert result.matrix_s == ((0,),)


def test_osrm_adapter_rejects_out_of_bounds_and_oversize_before_request(
    cairo_bounds: Bounds,
) -> None:
    with _StubOsrmServer(_json_body({"code": "Ok", "durations": []})) as stub:
        provider = _osrm_provider(stub.base_url, cairo_bounds, max_locations=2)

        with pytest.raises(OutOfBoundsLocation):
            provider.compute_matrix((STORE_POINT, OUTSIDE_POINT))
        with pytest.raises(DomainValidationError) as exc_info:
            provider.compute_matrix((STORE_POINT, NORTH_POINT, EAST_POINT))
        assert exc_info.value.details["max_locations"] == 2

    assert stub.requests == []


@pytest.mark.parametrize(
    "body",
    [
        b"{not-json",
        _json_body([1, 2]),
        _json_body({"code": "Ok"}),
        _json_body({"code": "Ok", "durations": [[0]]}),
        _json_body({"code": "Ok", "durations": [[0, -1], [1, 0]]}),
        _json_body({"code": "Ok", "durations": [[0, True], [1, 0]]}),
        _json_body({"code": "Ok", "durations": [[0, "1"], [1, 0]]}),
        b'{"code":"Ok","durations":[[0,NaN],[1,0]]}',
    ],
)
def test_osrm_adapter_rejects_malformed_or_invalid_responses(
    cairo_bounds: Bounds,
    body: bytes,
) -> None:
    with _StubOsrmServer(body) as stub:
        provider = _osrm_provider(stub.base_url, cairo_bounds)
        with pytest.raises(TravelTimeProviderInvalidResponse):
            provider.compute_matrix((STORE_POINT, NORTH_POINT))


def test_osrm_adapter_maps_non_ok_and_missing_code_explicitly(
    cairo_bounds: Bounds,
) -> None:
    with _StubOsrmServer(_json_body({"code": "NoRoute"})) as stub:
        provider = _osrm_provider(stub.base_url, cairo_bounds)
        with pytest.raises(TravelTimeProviderError) as exc_info:
            provider.compute_matrix((STORE_POINT, NORTH_POINT))
    assert type(exc_info.value) is TravelTimeProviderError
    assert exc_info.value.code == "travel_time_provider_error"
    assert exc_info.value.details == {"osrm_code": "NoRoute"}

    with _StubOsrmServer(_json_body({"code": ""})) as stub:
        provider = _osrm_provider(stub.base_url, cairo_bounds)
        with pytest.raises(TravelTimeProviderInvalidResponse):
            provider.compute_matrix((STORE_POINT, NORTH_POINT))


def test_osrm_adapter_maps_http_and_timeout_failures_to_unavailable(
    cairo_bounds: Bounds,
) -> None:
    with _StubOsrmServer(b"{}", status=500) as stub:
        provider = _osrm_provider(stub.base_url, cairo_bounds)
        with pytest.raises(TravelTimeProviderUnavailable) as exc_info:
            provider.compute_matrix((STORE_POINT, NORTH_POINT))
    assert exc_info.value.details == {"status_code": 500}

    with _StubOsrmServer(
        _json_body({"code": "Ok", "durations": [[0, 1], [1, 0]]}),
        delay_s=1.5,
    ) as stub:
        provider = _osrm_provider(stub.base_url, cairo_bounds, timeout_s=1)
        with pytest.raises(TravelTimeProviderUnavailable):
            provider.compute_matrix((STORE_POINT, NORTH_POINT))


def test_osrm_adapter_rejects_invalid_config(cairo_bounds: Bounds) -> None:
    base: dict[str, Any] = {
        "base_url": "http://127.0.0.1:5000",
        "bounds": cairo_bounds,
        "timeout_s": 5,
        "source_version": "manifest-v1",
    }
    with pytest.raises(DomainValidationError):
        OsrmTableTravelTimeProvider(cast(Any, object()))

    invalid_overrides: list[dict[str, Any]] = [
        {"base_url": ""},
        {"base_url": "ftp://127.0.0.1:5000"},
        {"base_url": "http://"},
        {"base_url": "http://user:secret@127.0.0.1:5000"},
        {"base_url": "http://127.0.0.1:5000?x=1"},
        {"bounds": object()},
        {"timeout_s": 0},
        {"timeout_s": True},
        {"source_version": ""},
        {"source_version": "   "},
        {"max_locations": 0},
        {"max_locations": MAX_MATRIX_LOCATIONS + 1},
        {"max_locations": True},
        {"profile": ""},
        {"profile": "driving/other"},
        {"profile": "driving profile"},
    ]
    for overrides in invalid_overrides:
        config_values = {**base, **overrides}
        with pytest.raises(DomainValidationError):
            OsrmTableConfig(**config_values)


def test_osrm_adapter_accepts_configured_maximum_size(cairo_bounds: Bounds) -> None:
    payload = {
        "code": "Ok",
        "durations": [
            [0, 4],
            [3, 0],
        ],
    }
    with _StubOsrmServer(_json_body(payload)) as stub:
        provider = _osrm_provider(stub.base_url, cairo_bounds, max_locations=2)
        result = provider.compute_matrix((STORE_POINT, NORTH_POINT))

    assert result.matrix_s == ((0, 4), (3, 0))
    assert len(stub.requests) == 1
