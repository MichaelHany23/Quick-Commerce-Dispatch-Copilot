"""Contract tests for DispatchIQ API schemas and generated OpenAPI specification."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from dispatchiq_api.schemas import (
    GeoJSONPointDTO,
    KPIResponse,
    OrderCreateRequest,
    OrderItemDTO,
    OrderResponse,
    ProblemDetails,
    RiderAvailabilityRequest,
    RiderCapacityDTO,
    RiderCapacityPatchRequest,
    build_openapi_spec,
    render_openapi_yaml,
)
from dispatchiq_core.models import FreshnessStatus, RiderStatus
from pydantic import ValidationError


def _utc(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, 8, hour, minute, tzinfo=UTC)


def test_geojson_point_preserves_lon_lat_wire_order() -> None:
    dto = GeoJSONPointDTO(coordinates=(31.2357, 30.0444))
    domain_point = dto.to_domain()
    assert domain_point.longitude == pytest.approx(31.2357)
    assert domain_point.latitude == pytest.approx(30.0444)
    assert GeoJSONPointDTO.from_domain(domain_point).coordinates == (31.2357, 30.0444)


def test_order_create_and_response_round_trip() -> None:
    order_id = uuid4()
    store_id = uuid4()
    req = OrderCreateRequest(
        order_id=order_id,
        store_id=store_id,
        customer_location=GeoJSONPointDTO(coordinates=(31.33, 30.06)),
        created_at=_utc(12, 0),
        ready_at=_utc(12, 5),
        promised_by=_utc(12, 35),
        items=[OrderItemDTO(sku="SKU-1", name="Water 1.5L", quantity=2, unit_weight_g=1500)],
        weight_g=3000,
    )
    order = req.to_domain(assigned_id=uuid4())
    resp = OrderResponse.from_domain(order)
    assert resp.id == order_id
    assert resp.customer_location.coordinates == (31.33, 30.06)


def test_rider_availability_forbids_manual_offline_and_capacity_requires_both_units() -> None:
    with pytest.raises(ValidationError):
        RiderAvailabilityRequest(
            expected_plan_version=1,
            status=RiderStatus.OFFLINE,  # type: ignore[arg-type]
        )

    patch = RiderCapacityPatchRequest(
        expected_plan_version=2,
        capacity=RiderCapacityDTO(max_orders=4, max_weight_g=15000),
    )
    assert patch.capacity.to_domain().max_weight_g == 15000


def test_kpi_no_data_keeps_null_rates_and_problem_details_serializes() -> None:
    kpis = KPIResponse(
        status="no_data",
        from_utc=_utc(9, 0),
        to_utc=_utc(10, 0),
        total_orders=0,
        delivered_orders=0,
        late_orders=0,
        freshness_status=FreshnessStatus.FRESH,
        generated_at=_utc(10, 0),
    )
    assert kpis.on_time_rate is None

    problem = ProblemDetails(
        title="Plan version conflict",
        status=409,
        detail="The current plan changed after this proposal was created.",
        code="stale_plan_version",
        request_id=uuid4(),
    )
    assert problem.status == 409


def test_checked_in_openapi_yaml_matches_schemas_without_drift() -> None:
    repo_root = Path(__file__).resolve().parents[4]
    openapi_path = repo_root / "docs" / "api" / "openapi.yaml"
    assert openapi_path.exists(), "docs/api/openapi.yaml must be generated and tracked"
    assert openapi_path.read_text(encoding="utf-8") == render_openapi_yaml()

    spec = build_openapi_spec()
    assert spec["openapi"] == "3.1.0"
    for required_path in (
        "/health",
        "/ready",
        "/api/v1/orders",
        "/api/v1/riders",
        "/api/v1/plan/current",
        "/api/v1/plan/replan",
        "/api/v1/jobs/{job_id}",
        "/api/v1/kpis",
        "/api/v1/forecast",
        "/api/v1/stream",
    ):
        assert required_path in spec["paths"]
