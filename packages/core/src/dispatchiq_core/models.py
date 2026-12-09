"""Canonical domain value objects, entities, and solver contracts for DispatchIQ."""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import UTC, datetime, time
from enum import StrEnum
from typing import Annotated, Any
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictFloat,
    StrictInt,
    StrictStr,
    model_validator,
)

from dispatchiq_core.errors import InvalidTransition

MIN_PROMISE_WINDOW_S = 15 * 60
MAX_PROMISE_WINDOW_S = 90 * 60


def _normalize_utc(value: datetime) -> datetime:
    """Ensure aware datetime is normalized to UTC."""
    return value.astimezone(UTC)


def _validate_finite_float(value: float) -> float:
    """Reject NaN and infinity."""
    if not math.isfinite(value):
        raise ValueError("Floating-point value must be finite")
    return value


def _validate_timezone(value: str) -> str:
    """Verify an IANA timezone name."""
    try:
        ZoneInfo(value)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"Unknown IANA timezone: {value}") from exc
    return value


UTCDatetime = Annotated[AwareDatetime, AfterValidator(_normalize_utc)]
StrictPositiveInt = Annotated[StrictInt, Field(gt=0)]
StrictNonNegativeInt = Annotated[StrictInt, Field(ge=0)]
FiniteFloat = Annotated[StrictFloat | StrictInt, AfterValidator(_validate_finite_float)]
IANATimezone = Annotated[StrictStr, AfterValidator(_validate_timezone)]


class VehicleType(StrEnum):
    """Supported delivery fleet vehicle types."""

    SCOOTER = "scooter"
    MOTORBIKE = "motorbike"
    BICYCLE = "bicycle"
    CAR = "car"


class RiderStatus(StrEnum):
    """Persisted operational rider status ('busy' is derived, never persisted)."""

    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    OFFLINE = "offline"


class OrderStatus(StrEnum):
    """Order lifecycle states."""

    CREATED = "created"
    ACCEPTED = "accepted"
    PICKED_UP = "picked_up"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"


class PlanStatus(StrEnum):
    """Dispatch plan and job execution states."""

    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    DEGRADED = "degraded"
    FAILED = "failed"


class TriggerType(StrEnum):
    """Events that can trigger a dispatch plan calculation."""

    SCHEDULED = "scheduled"
    ORDER_INGESTED = "order_ingested"
    RIDER_UNAVAILABLE = "rider_unavailable"
    ORDER_CANCELLED = "order_cancelled"
    MANUAL_REPLAN = "manual_replan"
    COPILOT_CONFIRMED = "copilot_confirmed"
    SIMULATOR = "simulator"


class DegradedReason(StrEnum):
    """Explicit reason codes when a plan is published in degraded mode."""

    TIMEOUT_INCUMBENT = "timeout_incumbent"
    HEURISTIC_FALLBACK = "heuristic_fallback"
    PRIOR_PLAN_RETAINED = "prior_plan_retained"
    TRAVEL_TIME_FALLBACK = "travel_time_fallback"


class FreshnessStatus(StrEnum):
    """Freshness status for forecasts and metrics."""

    FRESH = "fresh"
    STALE = "stale"
    MISSING = "missing"
    BASELINE_FALLBACK = "baseline_fallback"


class UserRole(StrEnum):
    """Application authorization roles."""

    VIEWER = "viewer"
    DISPATCHER = "dispatcher"
    ADMIN = "admin"


class ActorType(StrEnum):
    """Source actor categories for events and audit logs."""

    SYSTEM = "system"
    USER = "user"
    SIMULATOR = "simulator"
    WORKER = "worker"
    COPILOT = "copilot"


_ALLOWED_ORDER_TRANSITIONS: dict[OrderStatus, frozenset[OrderStatus]] = {
    OrderStatus.CREATED: frozenset({OrderStatus.ACCEPTED, OrderStatus.CANCELLED}),
    OrderStatus.ACCEPTED: frozenset({OrderStatus.PICKED_UP, OrderStatus.CANCELLED}),
    OrderStatus.PICKED_UP: frozenset({OrderStatus.DELIVERED}),
    OrderStatus.DELIVERED: frozenset(),
    OrderStatus.CANCELLED: frozenset(),
}


def validate_order_transition(current: OrderStatus, target: OrderStatus) -> None:
    """Validate an order lifecycle transition, raising InvalidTransition when illegal."""
    allowed = _ALLOWED_ORDER_TRANSITIONS[current]
    if target not in allowed:
        raise InvalidTransition(
            f"Cannot transition order from '{current.value}' to '{target.value}'",
            details={"current_status": current.value, "target_status": target.value},
        )


class DomainModel(BaseModel):
    """Immutable base model rejecting unknown fields and silent NaN/coercion."""

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        ser_json_timedelta="iso8601",
    )


class GeoPoint(DomainModel):
    """Internal WGS84 geographic point (wire format uses GeoJSON [longitude, latitude])."""

    latitude: float = Field(ge=-90.0, le=90.0)
    longitude: float = Field(ge=-180.0, le=180.0)

    @model_validator(mode="before")
    @classmethod
    def _reject_booleans_and_non_finite(cls, data: Any) -> Any:
        if isinstance(data, dict):
            for key in ("latitude", "longitude"):
                val = data.get(key)
                if isinstance(val, bool) or not isinstance(val, int | float):
                    raise ValueError(f"{key} must be a finite number")
                if not math.isfinite(float(val)):
                    raise ValueError(f"{key} must be finite")
        return data

    def to_geojson(self) -> tuple[float, float]:
        """Return GeoJSON coordinate order [longitude, latitude]."""
        return (self.longitude, self.latitude)

    @classmethod
    def from_geojson(cls, coordinates: Sequence[float]) -> GeoPoint:
        """Construct GeoPoint from GeoJSON [longitude, latitude] coordinates."""
        if len(coordinates) != 2:
            raise ValueError("GeoJSON coordinates must contain exactly [longitude, latitude]")
        lon, lat = coordinates[0], coordinates[1]
        if isinstance(lon, bool) or isinstance(lat, bool):
            raise ValueError("GeoJSON coordinates cannot be booleans")
        return cls(latitude=float(lat), longitude=float(lon))


class ActorRef(DomainModel):
    """Identity of the system or user actor emitting an event or audit entry."""

    type: ActorType
    id: StrictStr = Field(min_length=1, max_length=128)


class Principal(DomainModel):
    """Authenticated caller principal passed into application services."""

    actor_id: StrictStr = Field(min_length=1, max_length=128)
    roles: frozenset[UserRole] = Field(min_length=1)
    store_ids: frozenset[UUID] | None = None
    expires_at: UTCDatetime


class RiderCapacity(DomainModel):
    """Frozen P02 capacity contract: both order count and weight in grams are enforced."""

    max_orders: StrictPositiveInt
    max_weight_g: StrictPositiveInt


class OrderItem(DomainModel):
    """Line item inside a quick-commerce order."""

    sku: StrictStr = Field(min_length=1, max_length=64)
    name: StrictStr = Field(min_length=1, max_length=160)
    quantity: StrictPositiveInt
    unit_weight_g: StrictPositiveInt

    @property
    def total_weight_g(self) -> int:
        """Total line-item weight in positive integer grams."""
        return self.quantity * self.unit_weight_g


class Store(DomainModel):
    """Dark store entity."""

    id: UUID
    name: StrictStr = Field(min_length=1, max_length=160)
    location: GeoPoint
    opens_at: time
    closes_at: time
    prep_time_s: StrictNonNegativeInt
    timezone: IANATimezone = "Africa/Cairo"

    @model_validator(mode="after")
    def _validate_hours(self) -> Store:
        if self.opens_at == self.closes_at:
            raise ValueError("opens_at and closes_at cannot be identical")
        return self


class Rider(DomainModel):
    """Delivery rider entity."""

    id: UUID
    store_id: UUID
    vehicle_type: VehicleType
    capacity: RiderCapacity
    shift_start: UTCDatetime
    shift_end: UTCDatetime
    status: RiderStatus
    current_location: GeoPoint
    active_plan_id: UUID | None = None

    @model_validator(mode="after")
    def _validate_shift(self) -> Rider:
        if self.shift_end <= self.shift_start:
            raise ValueError("shift_end must be strictly after shift_start")
        return self


class Order(DomainModel):
    """Customer order entity with validated timestamps, weight, and promise window."""

    id: UUID
    store_id: UUID
    customer_location: GeoPoint
    created_at: UTCDatetime
    ready_at: UTCDatetime
    promised_by: UTCDatetime
    items: tuple[OrderItem, ...] = Field(min_length=1)
    weight_g: StrictPositiveInt
    status: OrderStatus = OrderStatus.CREATED
    priority: StrictPositiveInt = 1

    @model_validator(mode="after")
    def _validate_order_invariants(self) -> Order:
        if self.ready_at < self.created_at:
            raise ValueError("ready_at cannot precede created_at")
        if self.promised_by <= self.created_at:
            raise ValueError("promised_by must be strictly after created_at")
        if self.promised_by < self.ready_at:
            raise ValueError("promised_by cannot precede ready_at")
        promise_s = int((self.promised_by - self.created_at).total_seconds())
        if promise_s < MIN_PROMISE_WINDOW_S or promise_s > MAX_PROMISE_WINDOW_S:
            raise ValueError(
                f"promised_by must be within {MIN_PROMISE_WINDOW_S}–{MAX_PROMISE_WINDOW_S} seconds "
                f"of created_at (got {promise_s}s)"
            )
        items_weight_g = sum(item.total_weight_g for item in self.items)
        if self.weight_g < items_weight_g:
            raise ValueError(
                f"order weight_g ({self.weight_g}) cannot be less than item sum ({items_weight_g})"
            )
        return self


class AssignmentExplanation(DomainModel):
    """Deterministic explanation fields derived from solver state."""

    marginal_cost_s: StrictInt
    next_best_rider_id: UUID | None = None
    slack_s: StrictInt
    binding_constraints: tuple[StrictStr, ...] = ()


class Assignment(DomainModel):
    """Single order-to-rider assignment inside an immutable plan."""

    plan_id: UUID
    plan_version: StrictPositiveInt
    order_id: UUID
    rider_id: UUID
    sequence: StrictPositiveInt
    planned_pickup_at: UTCDatetime
    planned_delivery_at: UTCDatetime
    explanation: AssignmentExplanation

    @model_validator(mode="after")
    def _validate_times(self) -> Assignment:
        if self.planned_delivery_at < self.planned_pickup_at:
            raise ValueError("planned_delivery_at cannot precede planned_pickup_at")
        return self


class UnassignedOrderReason(DomainModel):
    """Explicit reason an eligible order was left unassigned."""

    order_id: UUID
    reason_code: StrictStr = Field(min_length=1, max_length=64)
    detail: StrictStr = Field(min_length=1, max_length=256)


class ObjectiveBreakdown(DomainModel):
    """Decomposed solver objective components in integer units."""

    lateness_s: StrictNonNegativeInt
    travel_time_s: StrictNonNegativeInt
    unassigned_count: StrictNonNegativeInt
    workload_imbalance_s: StrictNonNegativeInt
    total_cost: StrictNonNegativeInt


class Plan(DomainModel):
    """Immutable published dispatch plan snapshot."""

    id: UUID
    store_id: UUID
    version: StrictPositiveInt
    created_at: UTCDatetime
    trigger: TriggerType
    status: PlanStatus
    solver_name: StrictStr = Field(min_length=1, max_length=64)
    solver_time_ms: StrictNonNegativeInt
    objective: ObjectiveBreakdown | None = None
    degraded_reason: DegradedReason | None = None
    input_event_watermark: StrictNonNegativeInt
    assignments: tuple[Assignment, ...] = ()
    unassigned_orders: tuple[UnassignedOrderReason, ...] = ()

    @model_validator(mode="after")
    def _validate_plan(self) -> Plan:
        seen_orders: set[UUID] = set()
        for assignment in self.assignments:
            if assignment.plan_id != self.id or assignment.plan_version != self.version:
                raise ValueError("Assignment plan_id/plan_version must match parent Plan")
            if assignment.order_id in seen_orders:
                raise ValueError(f"Duplicate order_id in plan assignments: {assignment.order_id}")
            seen_orders.add(assignment.order_id)
        for unassigned in self.unassigned_orders:
            if unassigned.order_id in seen_orders:
                raise ValueError(
                    f"Order {unassigned.order_id} cannot be both assigned and unassigned"
                )
        if self.status == PlanStatus.DEGRADED and self.degraded_reason is None:
            raise ValueError("degraded_reason is required when status is degraded")
        return self


class Forecast(DomainModel):
    """Zone demand forecast bucket in UTC-aligned 15-minute intervals."""

    zone_id: StrictStr = Field(min_length=1, max_length=32)
    h3_resolution: StrictPositiveInt = Field(le=15)
    bucket_start: UTCDatetime
    horizon_minutes: StrictPositiveInt
    yhat: FiniteFloat = Field(ge=0.0)
    yhat_lower: FiniteFloat | None = Field(default=None, ge=0.0)
    yhat_upper: FiniteFloat | None = Field(default=None, ge=0.0)
    model_version: StrictStr = Field(min_length=1, max_length=128)
    generated_at: UTCDatetime
    freshness_status: FreshnessStatus

    @model_validator(mode="after")
    def _validate_intervals(self) -> Forecast:
        if (
            self.yhat_lower is not None
            and self.yhat_upper is not None
            and self.yhat_lower > self.yhat_upper
        ):
            raise ValueError("yhat_lower cannot exceed yhat_upper")
        if self.yhat_lower is not None and self.yhat < self.yhat_lower:
            raise ValueError("yhat cannot be below yhat_lower")
        if self.yhat_upper is not None and self.yhat > self.yhat_upper:
            raise ValueError("yhat cannot exceed yhat_upper")
        return self


class StopAction(StrEnum):
    """Stop type inside a rider route."""

    PICKUP = "pickup"
    DELIVERY = "delivery"


class RouteStop(DomainModel):
    """Single stop along a rider's planned route."""

    order_id: UUID
    action: StopAction
    matrix_index: StrictNonNegativeInt
    planned_at: UTCDatetime
    frozen: bool = False


class RiderRoute(DomainModel):
    """Ordered sequence of pickup/delivery stops for one rider."""

    rider_id: UUID
    stops: tuple[RouteStop, ...] = ()

    @model_validator(mode="after")
    def _validate_route_order(self) -> RiderRoute:
        prev_time: datetime | None = None
        picked_up_orders: set[UUID] = set()
        for stop in self.stops:
            if prev_time is not None and stop.planned_at < prev_time:
                raise ValueError("Route stop times must be non-decreasing")
            prev_time = stop.planned_at
            if stop.action == StopAction.PICKUP:
                picked_up_orders.add(stop.order_id)
            elif stop.order_id not in picked_up_orders:
                raise ValueError(
                    f"Delivery stop for order {stop.order_id} cannot precede its pickup stop"
                )
        return self


class SolverConfig(DomainModel):
    """Validated solver weights and resource bounds."""

    time_limit_ms: StrictPositiveInt = 6000
    lateness_weight: StrictPositiveInt = 100
    travel_time_weight: StrictPositiveInt = 1
    unassigned_penalty: StrictPositiveInt = 100_000
    stability_penalty: StrictNonNegativeInt = 120
    workload_imbalance_weight: StrictNonNegativeInt = 5


class DispatchProblem(DomainModel):
    """Read-only optimization snapshot passed into baselines and VRPTW solvers."""

    decision_time: UTCDatetime
    store: Store
    riders: tuple[Rider, ...]
    orders: tuple[Order, ...]
    frozen_assignments: tuple[Assignment, ...] = ()
    matrix_locations: tuple[GeoPoint, ...]
    travel_time_matrix_s: tuple[tuple[StrictNonNegativeInt | None, ...], ...]
    current_plan_version: StrictNonNegativeInt = 0
    solver_config: SolverConfig = SolverConfig()

    @model_validator(mode="after")
    def _validate_matrix_shape(self) -> DispatchProblem:
        n = len(self.matrix_locations)
        if n == 0:
            raise ValueError("matrix_locations must contain at least the store location")
        if len(self.travel_time_matrix_s) != n:
            raise ValueError("travel_time_matrix_s row count must match matrix_locations")
        for row in self.travel_time_matrix_s:
            if len(row) != n:
                raise ValueError("travel_time_matrix_s must be square")
        return self


class DispatchPlan(DomainModel):
    """Candidate optimization result produced by an optimizer before persistence."""

    store_id: UUID
    based_on_plan_version: StrictNonNegativeInt
    solver_name: StrictStr = Field(min_length=1, max_length=64)
    solver_time_ms: StrictNonNegativeInt
    status: PlanStatus
    degraded_reason: DegradedReason | None = None
    routes: tuple[RiderRoute, ...] = ()
    assignments: tuple[Assignment, ...] = ()
    unassigned_orders: tuple[UnassignedOrderReason, ...] = ()
    objective: ObjectiveBreakdown

    @model_validator(mode="after")
    def _validate_candidate(self) -> DispatchPlan:
        if self.status == PlanStatus.DEGRADED and self.degraded_reason is None:
            raise ValueError("degraded_reason is required when candidate status is degraded")
        return self
