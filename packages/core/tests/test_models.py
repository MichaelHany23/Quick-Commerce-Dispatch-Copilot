"""Unit tests for canonical DispatchIQ core domain models, units, and transitions."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta, timezone
from uuid import uuid4

import pytest
from dispatchiq_core.errors import InvalidTransition
from dispatchiq_core.models import (
    Assignment,
    AssignmentExplanation,
    DegradedReason,
    DispatchPlan,
    DispatchProblem,
    Forecast,
    FreshnessStatus,
    GeoPoint,
    ObjectiveBreakdown,
    Order,
    OrderItem,
    OrderStatus,
    Plan,
    PlanStatus,
    Rider,
    RiderCapacity,
    RiderRoute,
    RiderStatus,
    RouteStop,
    StopAction,
    Store,
    TriggerType,
    UnassignedOrderReason,
    VehicleType,
    validate_order_transition,
)
from pydantic import ValidationError


def _utc(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, 8, hour, minute, tzinfo=UTC)


def _sample_item() -> OrderItem:
    return OrderItem(sku="SKU-1", name="Milk 1L", quantity=2, unit_weight_g=1000)


def test_geopoint_geojson_round_trip_and_rejects_booleans() -> None:
    point = GeoPoint.from_geojson([31.2357, 30.0444])
    assert point.latitude == pytest.approx(30.0444)
    assert point.longitude == pytest.approx(31.2357)
    assert point.to_geojson() == (31.2357, 30.0444)

    with pytest.raises(ValueError):
        GeoPoint.from_geojson([31.2357])
    with pytest.raises(ValueError):
        GeoPoint.from_geojson([True, 30.0])
    with pytest.raises(ValidationError):
        GeoPoint(latitude=95.0, longitude=31.0)


def test_store_validates_timezone_and_hours() -> None:
    store = Store(
        id=uuid4(),
        name="Maadi Dark Store",
        location=GeoPoint(latitude=29.9602, longitude=31.2569),
        opens_at=time(8, 0),
        closes_at=time(23, 0),
        prep_time_s=180,
        timezone="Africa/Cairo",
    )
    assert store.timezone == "Africa/Cairo"

    with pytest.raises(ValidationError):
        Store(
            id=uuid4(),
            name="Bad TZ Store",
            location=GeoPoint(latitude=29.9602, longitude=31.2569),
            opens_at=time(8, 0),
            closes_at=time(23, 0),
            prep_time_s=180,
            timezone="Mars/Olympus",
        )


def test_rider_enforces_both_capacity_dimensions_and_shift_order() -> None:
    rider = Rider(
        id=uuid4(),
        store_id=uuid4(),
        vehicle_type=VehicleType.SCOOTER,
        capacity=RiderCapacity(max_orders=3, max_weight_g=12000),
        shift_start=_utc(10),
        shift_end=_utc(18),
        status=RiderStatus.AVAILABLE,
        current_location=GeoPoint(latitude=30.05, longitude=31.24),
    )
    assert rider.capacity.max_orders == 3
    assert rider.capacity.max_weight_g == 12000

    with pytest.raises(ValidationError):
        RiderCapacity(max_orders=0, max_weight_g=5000)
    with pytest.raises(ValidationError):
        RiderCapacity(max_orders=2, max_weight_g=12.5)  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        RiderCapacity(max_orders=True, max_weight_g=5000)
    with pytest.raises(ValidationError):
        Rider(
            id=uuid4(),
            store_id=uuid4(),
            vehicle_type=VehicleType.SCOOTER,
            capacity=RiderCapacity(max_orders=2, max_weight_g=5000),
            shift_start=_utc(18),
            shift_end=_utc(10),
            status=RiderStatus.AVAILABLE,
            current_location=GeoPoint(latitude=30.05, longitude=31.24),
        )


def test_order_normalizes_utc_and_enforces_promise_and_weight() -> None:
    cairo_tz = timezone(timedelta(hours=2))
    created_local = datetime(2026, 12, 8, 12, 0, tzinfo=cairo_tz)
    ready_local = datetime(2026, 12, 8, 12, 5, tzinfo=cairo_tz)
    promised_local = datetime(2026, 12, 8, 12, 30, tzinfo=cairo_tz)

    order = Order(
        id=uuid4(),
        store_id=uuid4(),
        customer_location=GeoPoint(latitude=30.06, longitude=31.33),
        created_at=created_local,
        ready_at=ready_local,
        promised_by=promised_local,
        items=(_sample_item(),),
        weight_g=2100,
    )
    assert order.created_at.tzinfo == UTC
    assert order.created_at.hour == 10

    # Reject naive datetimes
    with pytest.raises(ValidationError):
        Order(
            id=uuid4(),
            store_id=uuid4(),
            customer_location=GeoPoint(latitude=30.06, longitude=31.33),
            created_at=datetime(2026, 12, 8, 10, 0),
            ready_at=_utc(10, 5),
            promised_by=_utc(10, 30),
            items=(_sample_item(),),
            weight_g=2000,
        )

    # Reject promise window under 15 minutes
    with pytest.raises(ValidationError):
        Order(
            id=uuid4(),
            store_id=uuid4(),
            customer_location=GeoPoint(latitude=30.06, longitude=31.33),
            created_at=_utc(10, 0),
            ready_at=_utc(10, 2),
            promised_by=_utc(10, 10),
            items=(_sample_item(),),
            weight_g=2000,
        )

    # Reject weight smaller than item sum
    with pytest.raises(ValidationError):
        Order(
            id=uuid4(),
            store_id=uuid4(),
            customer_location=GeoPoint(latitude=30.06, longitude=31.33),
            created_at=_utc(10, 0),
            ready_at=_utc(10, 5),
            promised_by=_utc(10, 30),
            items=(_sample_item(),),
            weight_g=1500,
        )


def test_order_state_transitions() -> None:
    validate_order_transition(OrderStatus.CREATED, OrderStatus.ACCEPTED)
    validate_order_transition(OrderStatus.ACCEPTED, OrderStatus.PICKED_UP)
    validate_order_transition(OrderStatus.ACCEPTED, OrderStatus.CANCELLED)
    validate_order_transition(OrderStatus.PICKED_UP, OrderStatus.DELIVERED)

    with pytest.raises(InvalidTransition) as exc_info:
        validate_order_transition(OrderStatus.PICKED_UP, OrderStatus.CANCELLED)
    assert exc_info.value.code == "invalid_transition"


def test_plan_and_route_invariants() -> None:
    plan_id = uuid4()
    store_id = uuid4()
    order_id = uuid4()
    rider_id = uuid4()

    assignment = Assignment(
        plan_id=plan_id,
        plan_version=1,
        order_id=order_id,
        rider_id=rider_id,
        sequence=1,
        planned_pickup_at=_utc(10, 5),
        planned_delivery_at=_utc(10, 18),
        explanation=AssignmentExplanation(
            marginal_cost_s=120,
            next_best_rider_id=None,
            slack_s=720,
            binding_constraints=("capacity_ok",),
        ),
    )

    plan = Plan(
        id=plan_id,
        store_id=store_id,
        version=1,
        created_at=_utc(10, 1),
        trigger=TriggerType.MANUAL_REPLAN,
        status=PlanStatus.SUCCEEDED,
        solver_name="greedy_baseline",
        solver_time_ms=12,
        objective=ObjectiveBreakdown(
            lateness_s=0,
            travel_time_s=780,
            unassigned_count=0,
            workload_imbalance_s=0,
            total_cost=780,
        ),
        input_event_watermark=42,
        assignments=(assignment,),
    )
    assert plan.version == 1

    # Degraded plan requires degraded_reason
    with pytest.raises(ValidationError):
        Plan(
            id=uuid4(),
            store_id=store_id,
            version=2,
            created_at=_utc(10, 2),
            trigger=TriggerType.MANUAL_REPLAN,
            status=PlanStatus.DEGRADED,
            solver_name="ortools_vrptw",
            solver_time_ms=6000,
            input_event_watermark=43,
        )

    # Order cannot appear in both assignments and unassigned_orders
    with pytest.raises(ValidationError):
        Plan(
            id=plan_id,
            store_id=store_id,
            version=1,
            created_at=_utc(10, 1),
            trigger=TriggerType.MANUAL_REPLAN,
            status=PlanStatus.DEGRADED,
            degraded_reason=DegradedReason.HEURISTIC_FALLBACK,
            solver_name="greedy_baseline",
            solver_time_ms=15,
            input_event_watermark=42,
            assignments=(assignment,),
            unassigned_orders=(
                UnassignedOrderReason(
                    order_id=order_id,
                    reason_code="capacity",
                    detail="Conflicting entry",
                ),
            ),
        )

    # Route stops must have pickup before delivery and non-decreasing time
    with pytest.raises(ValidationError):
        RiderRoute(
            rider_id=rider_id,
            stops=(
                RouteStop(
                    order_id=order_id,
                    action=StopAction.DELIVERY,
                    matrix_index=1,
                    planned_at=_utc(10, 15),
                ),
            ),
        )


def test_forecast_and_dispatch_problem_validation() -> None:
    forecast = Forecast(
        zone_id="893f4c8d2a3ffff",
        h3_resolution=9,
        bucket_start=_utc(12, 0),
        horizon_minutes=60,
        yhat=4.5,
        yhat_lower=2.0,
        yhat_upper=7.0,
        model_version="lgbm-v1",
        generated_at=_utc(11, 55),
        freshness_status=FreshnessStatus.FRESH,
    )
    assert forecast.yhat == pytest.approx(4.5)

    with pytest.raises(ValidationError):
        Forecast(
            zone_id="893f4c8d2a3ffff",
            h3_resolution=9,
            bucket_start=_utc(12, 0),
            horizon_minutes=60,
            yhat=9.0,
            yhat_lower=2.0,
            yhat_upper=7.0,
            model_version="lgbm-v1",
            generated_at=_utc(11, 55),
            freshness_status=FreshnessStatus.FRESH,
        )

    store = Store(
        id=uuid4(),
        name="Nasr City",
        location=GeoPoint(latitude=30.0561, longitude=31.3301),
        opens_at=time(8, 0),
        closes_at=time(23, 0),
        prep_time_s=120,
    )
    problem = DispatchProblem(
        decision_time=_utc(12, 0),
        store=store,
        riders=(),
        orders=(),
        matrix_locations=(store.location,),
        travel_time_matrix_s=((0,),),
    )
    candidate = DispatchPlan(
        store_id=store.id,
        based_on_plan_version=0,
        solver_name="greedy_baseline",
        solver_time_ms=5,
        status=PlanStatus.SUCCEEDED,
        objective=ObjectiveBreakdown(
            lateness_s=0,
            travel_time_s=0,
            unassigned_count=0,
            workload_imbalance_s=0,
            total_cost=0,
        ),
    )
    assert problem.current_plan_version == 0
    assert candidate.status == PlanStatus.SUCCEEDED
