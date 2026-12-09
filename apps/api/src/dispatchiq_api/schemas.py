"""API boundary Pydantic DTOs, domain converters, and deterministic OpenAPI builder."""

from __future__ import annotations

import json
import math
from typing import Any, Literal
from uuid import UUID

from dispatchiq_core.models import (
    Assignment,
    DegradedReason,
    Forecast,
    FreshnessStatus,
    GeoPoint,
    Order,
    OrderItem,
    OrderStatus,
    Plan,
    PlanStatus,
    Principal,
    Rider,
    RiderCapacity,
    RiderStatus,
    StrictNonNegativeInt,
    StrictPositiveInt,
    TriggerType,
    UserRole,
    UTCDatetime,
    VehicleType,
)
from pydantic import BaseModel, ConfigDict, Field, StrictStr, model_validator


class ApiModel(BaseModel):
    """Strict API DTO base model."""

    model_config = ConfigDict(
        extra="forbid",
        ser_json_timedelta="iso8601",
    )


class GeoJSONPointDTO(ApiModel):
    """GeoJSON Point wire representation in [longitude, latitude] order."""

    type: Literal["Point"] = "Point"
    coordinates: tuple[float, float] = Field(
        description="GeoJSON coordinates in [longitude, latitude] order (WGS84 / SRID 4326).",
        json_schema_extra={"example": [31.2357, 30.0444]},
    )

    @model_validator(mode="after")
    def _validate_coordinates(self) -> GeoJSONPointDTO:
        lon, lat = self.coordinates
        if isinstance(lon, bool) or isinstance(lat, bool):
            raise ValueError("Coordinates cannot be boolean values")
        if not (math.isfinite(lon) and math.isfinite(lat)):
            raise ValueError("Coordinates must be finite numbers")
        if not (-180.0 <= lon <= 180.0) or not (-90.0 <= lat <= 90.0):
            raise ValueError("Coordinates out of WGS84 [longitude, latitude] range")
        return self

    def to_domain(self) -> GeoPoint:
        """Convert GeoJSON [longitude, latitude] to internal GeoPoint."""
        return GeoPoint.from_geojson(self.coordinates)

    @classmethod
    def from_domain(cls, point: GeoPoint) -> GeoJSONPointDTO:
        """Convert internal GeoPoint to GeoJSON [longitude, latitude]."""
        return cls(coordinates=point.to_geojson())


class FieldError(ApiModel):
    """Field-level validation error entry inside RFC 7807 problem details."""

    field: StrictStr
    message: StrictStr
    code: StrictStr


class ProblemDetails(ApiModel):
    """RFC 7807 error response body."""

    type: StrictStr = "about:blank"
    title: StrictStr
    status: StrictPositiveInt
    detail: StrictStr
    code: StrictStr
    request_id: UUID
    errors: list[FieldError] = Field(default_factory=list)


class OrderItemDTO(ApiModel):
    """Order line item wire DTO."""

    sku: StrictStr = Field(min_length=1, max_length=64)
    name: StrictStr = Field(min_length=1, max_length=160)
    quantity: StrictPositiveInt
    unit_weight_g: StrictPositiveInt

    def to_domain(self) -> OrderItem:
        return OrderItem(
            sku=self.sku,
            name=self.name,
            quantity=self.quantity,
            unit_weight_g=self.unit_weight_g,
        )

    @classmethod
    def from_domain(cls, item: OrderItem) -> OrderItemDTO:
        return cls(
            sku=item.sku,
            name=item.name,
            quantity=item.quantity,
            unit_weight_g=item.unit_weight_g,
        )


class OrderCreateRequest(ApiModel):
    """Request body for POST /api/v1/orders."""

    order_id: UUID | None = None
    store_id: UUID
    customer_location: GeoJSONPointDTO
    created_at: UTCDatetime
    ready_at: UTCDatetime
    promised_by: UTCDatetime
    items: list[OrderItemDTO] = Field(min_length=1)
    weight_g: StrictPositiveInt
    priority: StrictPositiveInt = 1

    def to_domain(self, *, assigned_id: UUID) -> Order:
        """Convert boundary DTO to validated domain Order."""
        return Order(
            id=self.order_id or assigned_id,
            store_id=self.store_id,
            customer_location=self.customer_location.to_domain(),
            created_at=self.created_at,
            ready_at=self.ready_at,
            promised_by=self.promised_by,
            items=tuple(item.to_domain() for item in self.items),
            weight_g=self.weight_g,
            status=OrderStatus.CREATED,
            priority=self.priority,
        )


class OrderResponse(ApiModel):
    """Order wire summary."""

    id: UUID
    store_id: UUID
    customer_location: GeoJSONPointDTO
    created_at: UTCDatetime
    ready_at: UTCDatetime
    promised_by: UTCDatetime
    items: list[OrderItemDTO]
    weight_g: StrictPositiveInt
    status: OrderStatus
    priority: StrictPositiveInt

    @classmethod
    def from_domain(cls, order: Order) -> OrderResponse:
        return cls(
            id=order.id,
            store_id=order.store_id,
            customer_location=GeoJSONPointDTO.from_domain(order.customer_location),
            created_at=order.created_at,
            ready_at=order.ready_at,
            promised_by=order.promised_by,
            items=[OrderItemDTO.from_domain(item) for item in order.items],
            weight_g=order.weight_g,
            status=order.status,
            priority=order.priority,
        )


class OrderListResponse(ApiModel):
    """Cursor-paginated list of orders."""

    items: list[OrderResponse]
    next_cursor: StrictStr | None = None


class AssignmentExplanationDTO(ApiModel):
    """Assignment explainability metrics."""

    marginal_cost_s: int
    next_best_rider_id: UUID | None = None
    slack_s: int
    binding_constraints: list[StrictStr] = Field(default_factory=list)


class AssignmentDTO(ApiModel):
    """Single order assignment within a plan."""

    plan_id: UUID
    plan_version: StrictPositiveInt
    order_id: UUID
    rider_id: UUID
    sequence: StrictPositiveInt
    planned_pickup_at: UTCDatetime
    planned_delivery_at: UTCDatetime
    explanation: AssignmentExplanationDTO

    @classmethod
    def from_domain(cls, assignment: Assignment) -> AssignmentDTO:
        return cls(
            plan_id=assignment.plan_id,
            plan_version=assignment.plan_version,
            order_id=assignment.order_id,
            rider_id=assignment.rider_id,
            sequence=assignment.sequence,
            planned_pickup_at=assignment.planned_pickup_at,
            planned_delivery_at=assignment.planned_delivery_at,
            explanation=AssignmentExplanationDTO(
                marginal_cost_s=assignment.explanation.marginal_cost_s,
                next_best_rider_id=assignment.explanation.next_best_rider_id,
                slack_s=assignment.explanation.slack_s,
                binding_constraints=list(assignment.explanation.binding_constraints),
            ),
        )


class OrderDetailResponse(ApiModel):
    """Detailed order response including active assignment and late-risk score."""

    order: OrderResponse
    assignment: AssignmentDTO | None = None
    late_risk_score: float | None = Field(default=None, ge=0.0, le=1.0)


class OrderPriorityPatchRequest(ApiModel):
    """Request body for PATCH /api/v1/orders/{order_id}/priority."""

    expected_plan_version: StrictNonNegativeInt
    priority: StrictPositiveInt = Field(le=10)


class RiderCapacityDTO(ApiModel):
    """P02 frozen rider capacity wire representation."""

    max_orders: StrictPositiveInt
    max_weight_g: StrictPositiveInt

    def to_domain(self) -> RiderCapacity:
        return RiderCapacity(max_orders=self.max_orders, max_weight_g=self.max_weight_g)

    @classmethod
    def from_domain(cls, capacity: RiderCapacity) -> RiderCapacityDTO:
        return cls(max_orders=capacity.max_orders, max_weight_g=capacity.max_weight_g)


class RiderResponse(ApiModel):
    """Rider projection DTO."""

    id: UUID
    store_id: UUID
    vehicle_type: VehicleType
    capacity: RiderCapacityDTO
    shift_start: UTCDatetime
    shift_end: UTCDatetime
    status: RiderStatus
    is_busy: bool = False
    active_orders_count: StrictNonNegativeInt = 0
    active_weight_g: StrictNonNegativeInt = 0
    current_location: GeoJSONPointDTO
    active_plan_id: UUID | None = None
    location_updated_at: UTCDatetime | None = None

    @classmethod
    def from_domain(
        cls,
        rider: Rider,
        *,
        active_orders_count: int = 0,
        active_weight_g: int = 0,
        location_updated_at: UTCDatetime | None = None,
    ) -> RiderResponse:
        return cls(
            id=rider.id,
            store_id=rider.store_id,
            vehicle_type=rider.vehicle_type,
            capacity=RiderCapacityDTO.from_domain(rider.capacity),
            shift_start=rider.shift_start,
            shift_end=rider.shift_end,
            status=rider.status,
            is_busy=active_orders_count > 0,
            active_orders_count=active_orders_count,
            active_weight_g=active_weight_g,
            current_location=GeoJSONPointDTO.from_domain(rider.current_location),
            active_plan_id=rider.active_plan_id,
            location_updated_at=location_updated_at,
        )


class RiderListResponse(ApiModel):
    """Cursor-paginated list of riders."""

    items: list[RiderResponse]
    next_cursor: StrictStr | None = None


class RiderAvailabilityRequest(ApiModel):
    """Request body for POST /api/v1/riders/{rider_id}/availability."""

    expected_plan_version: StrictNonNegativeInt
    status: Literal[RiderStatus.AVAILABLE, RiderStatus.UNAVAILABLE]
    unavailable_until: UTCDatetime | None = None
    reason: StrictStr | None = Field(default=None, max_length=256)


class RiderCapacityPatchRequest(ApiModel):
    """Request body for PATCH /api/v1/riders/{rider_id}/capacity."""

    expected_plan_version: StrictNonNegativeInt
    capacity: RiderCapacityDTO


class UnassignedOrderDTO(ApiModel):
    """Unassigned order entry in a published plan."""

    order_id: UUID
    reason_code: StrictStr
    detail: StrictStr


class ObjectiveBreakdownDTO(ApiModel):
    """Decomposed plan objective components."""

    lateness_s: StrictNonNegativeInt
    travel_time_s: StrictNonNegativeInt
    unassigned_count: StrictNonNegativeInt
    workload_imbalance_s: StrictNonNegativeInt
    total_cost: StrictNonNegativeInt


class PlanSummaryDTO(ApiModel):
    """Published immutable plan DTO."""

    id: UUID
    store_id: UUID
    version: StrictPositiveInt
    created_at: UTCDatetime
    trigger: TriggerType
    status: PlanStatus
    degraded: bool
    degraded_reason: DegradedReason | None = None
    solver_name: StrictStr
    solver_time_ms: StrictNonNegativeInt
    input_event_watermark: StrictNonNegativeInt
    objective: ObjectiveBreakdownDTO | None = None
    assignments: list[AssignmentDTO]
    unassigned_orders: list[UnassignedOrderDTO]

    @classmethod
    def from_domain(cls, plan: Plan) -> PlanSummaryDTO:
        return cls(
            id=plan.id,
            store_id=plan.store_id,
            version=plan.version,
            created_at=plan.created_at,
            trigger=plan.trigger,
            status=plan.status,
            degraded=plan.status == PlanStatus.DEGRADED,
            degraded_reason=plan.degraded_reason,
            solver_name=plan.solver_name,
            solver_time_ms=plan.solver_time_ms,
            input_event_watermark=plan.input_event_watermark,
            objective=(
                ObjectiveBreakdownDTO(
                    lateness_s=plan.objective.lateness_s,
                    travel_time_s=plan.objective.travel_time_s,
                    unassigned_count=plan.objective.unassigned_count,
                    workload_imbalance_s=plan.objective.workload_imbalance_s,
                    total_cost=plan.objective.total_cost,
                )
                if plan.objective is not None
                else None
            ),
            assignments=[AssignmentDTO.from_domain(a) for a in plan.assignments],
            unassigned_orders=[
                UnassignedOrderDTO(
                    order_id=u.order_id,
                    reason_code=u.reason_code,
                    detail=u.detail,
                )
                for u in plan.unassigned_orders
            ],
        )


class PlanCurrentResponse(ApiModel):
    """Response for GET /api/v1/plan/current."""

    status: Literal["no_plan", "queued", "running", "succeeded", "degraded", "failed"]
    server_time: UTCDatetime
    plan: PlanSummaryDTO | None = None


class ReplanRequest(ApiModel):
    """Request body for POST /api/v1/plan/replan."""

    store_id: UUID
    trigger: TriggerType = TriggerType.MANUAL_REPLAN
    expected_plan_version: StrictNonNegativeInt | None = None


class ReplanAcceptedResponse(ApiModel):
    """Async 202 response when a re-plan job is queued."""

    job_id: UUID
    status: PlanStatus
    store_id: UUID
    expected_plan_version: StrictNonNegativeInt | None = None


class JobStatusResponse(ApiModel):
    """Response for GET /api/v1/jobs/{job_id}."""

    job_id: UUID
    job_type: StrictStr
    store_id: UUID
    status: PlanStatus
    expected_plan_version: StrictNonNegativeInt | None = None
    result_plan_id: UUID | None = None
    error_code: StrictStr | None = None
    error_detail: StrictStr | None = None
    attempts: StrictNonNegativeInt
    created_at: UTCDatetime
    updated_at: UTCDatetime


class KPIResponse(ApiModel):
    """Response for GET /api/v1/kpis; empty windows use status='no_data' and null rates."""

    status: Literal["ok", "no_data"]
    store_id: UUID | None = None
    plan_version: StrictPositiveInt | None = None
    from_utc: UTCDatetime
    to_utc: UTCDatetime
    total_orders: StrictNonNegativeInt
    delivered_orders: StrictNonNegativeInt
    late_orders: StrictNonNegativeInt
    on_time_rate: float | None = Field(default=None, ge=0.0, le=1.0)
    avg_lateness_s: float | None = Field(default=None, ge=0.0)
    total_distance_m: StrictNonNegativeInt | None = None
    distance_per_order_m: float | None = Field(default=None, ge=0.0)
    rider_utilization: float | None = Field(default=None, ge=0.0, le=1.0)
    freshness_status: FreshnessStatus
    generated_at: UTCDatetime


class ForecastBucketDTO(ApiModel):
    """Single 15-minute H3 demand forecast bucket."""

    zone_id: StrictStr
    h3_resolution: StrictPositiveInt = Field(le=15)
    bucket_start: UTCDatetime
    horizon_minutes: StrictPositiveInt
    yhat: float = Field(ge=0.0)
    yhat_lower: float | None = Field(default=None, ge=0.0)
    yhat_upper: float | None = Field(default=None, ge=0.0)

    @classmethod
    def from_domain(cls, forecast: Forecast) -> ForecastBucketDTO:
        return cls(
            zone_id=forecast.zone_id,
            h3_resolution=forecast.h3_resolution,
            bucket_start=forecast.bucket_start,
            horizon_minutes=forecast.horizon_minutes,
            yhat=forecast.yhat,
            yhat_lower=forecast.yhat_lower,
            yhat_upper=forecast.yhat_upper,
        )


class ForecastResponse(ApiModel):
    """Response for GET /api/v1/forecast."""

    model_version: StrictStr | None = None
    generated_at: UTCDatetime | None = None
    freshness_status: FreshnessStatus
    buckets: list[ForecastBucketDTO]


class AuthMeResponse(ApiModel):
    """Authenticated caller identity without echoing bearer tokens."""

    actor_id: StrictStr
    roles: list[UserRole]
    store_ids: list[UUID] | None = None
    expires_at: UTCDatetime

    @classmethod
    def from_principal(cls, principal: Principal) -> AuthMeResponse:
        return cls(
            actor_id=principal.actor_id,
            roles=sorted(principal.roles, key=lambda r: r.value),
            store_ids=sorted(principal.store_ids) if principal.store_ids is not None else None,
            expires_at=principal.expires_at,
        )


class HealthResponse(ApiModel):
    """Liveness probe response (never queries DB)."""

    status: Literal["ok"] = "ok"


class ReadinessResponse(ApiModel):
    """Readiness probe response reporting dependency status."""

    status: Literal["ready", "not_ready"]
    database: Literal["ok", "unavailable"]
    worker_queue: Literal["ok", "degraded", "unavailable"]


class SSEEventData(ApiModel):
    """JSON payload carried by GET /api/v1/stream events."""

    schema_version: Literal[1] = 1
    event_type: StrictStr
    occurred_at: UTCDatetime
    store_id: UUID | None = None
    resource_id: UUID | None = None
    plan_version: StrictPositiveInt | None = None
    job_id: UUID | None = None


_OPENAPI_MODELS: tuple[type[BaseModel], ...] = (
    ProblemDetails,
    FieldError,
    GeoJSONPointDTO,
    OrderItemDTO,
    OrderCreateRequest,
    OrderResponse,
    OrderListResponse,
    OrderDetailResponse,
    OrderPriorityPatchRequest,
    RiderCapacityDTO,
    RiderResponse,
    RiderListResponse,
    RiderAvailabilityRequest,
    RiderCapacityPatchRequest,
    AssignmentExplanationDTO,
    AssignmentDTO,
    UnassignedOrderDTO,
    ObjectiveBreakdownDTO,
    PlanSummaryDTO,
    PlanCurrentResponse,
    ReplanRequest,
    ReplanAcceptedResponse,
    JobStatusResponse,
    KPIResponse,
    ForecastBucketDTO,
    ForecastResponse,
    AuthMeResponse,
    HealthResponse,
    ReadinessResponse,
    SSEEventData,
)


def _rewrite_openapi_refs(node: Any) -> Any:
    """Rewrite Pydantic $defs references to OpenAPI #/components/schemas/."""
    if isinstance(node, dict):
        rewritten: dict[str, Any] = {}
        for key, value in node.items():
            if key == "$defs":
                continue
            if key == "$ref" and isinstance(value, str) and value.startswith("#/$defs/"):
                rewritten[key] = "#/components/schemas/" + value.removeprefix("#/$defs/")
            else:
                rewritten[key] = _rewrite_openapi_refs(value)
        return rewritten
    if isinstance(node, list):
        return [_rewrite_openapi_refs(item) for item in node]
    return node


def build_openapi_components() -> dict[str, Any]:
    """Generate deterministic OpenAPI component schemas directly from Pydantic DTOs."""
    schemas: dict[str, Any] = {}
    for model_cls in _OPENAPI_MODELS:
        raw_schema = model_cls.model_json_schema(ref_template="#/components/schemas/{model}")
        defs = raw_schema.pop("$defs", {})
        for def_name, def_schema in defs.items():
            if def_name not in schemas:
                schemas[def_name] = _rewrite_openapi_refs(def_schema)
        schemas[model_cls.__name__] = _rewrite_openapi_refs(raw_schema)
    return dict(sorted(schemas.items()))


def build_openapi_spec() -> dict[str, Any]:
    """Build the P02 versioned OpenAPI 3.1.0 specification from API boundary DTOs."""

    def _ref(name: str) -> dict[str, str]:
        return {"$ref": f"#/components/schemas/{name}"}

    def _problem_response(description: str) -> dict[str, Any]:
        return {
            "description": description,
            "content": {"application/problem+json": {"schema": _ref("ProblemDetails")}},
        }

    idempotency_header = {
        "name": "Idempotency-Key",
        "in": "header",
        "required": True,
        "schema": {"type": "string", "minLength": 1, "maxLength": 256},
        "description": "Client-supplied idempotency key for safe mutation retries.",
    }
    bearer_security: list[dict[str, list[str]]] = [{"BearerAuth": []}]

    return {
        "openapi": "3.1.0",
        "info": {
            "title": "DispatchIQ API",
            "version": "0.1.0",
            "summary": "Quick-Commerce Dispatch Copilot HTTP & SSE Contract (P02)",
            "description": (
                "Versioned OpenAPI contract for orders, riders, dispatch plans, jobs, KPIs, "
                "forecasts, SSE stream, and health probes. UTC RFC 3339 timestamps and "
                "GeoJSON [longitude, latitude] coordinates are required."
            ),
        },
        "servers": [{"url": "/", "description": "Configured API origin"}],
        "paths": {
            "/health": {
                "get": {
                    "operationId": "getHealth",
                    "summary": "Process liveness probe",
                    "responses": {
                        "200": {
                            "description": "Process is alive",
                            "content": {"application/json": {"schema": _ref("HealthResponse")}},
                        }
                    },
                }
            },
            "/ready": {
                "get": {
                    "operationId": "getReadiness",
                    "summary": "Dependency readiness probe",
                    "responses": {
                        "200": {
                            "description": "Dependencies ready",
                            "content": {"application/json": {"schema": _ref("ReadinessResponse")}},
                        },
                        "503": _problem_response("Required dependency unavailable"),
                    },
                }
            },
            "/api/v1/auth/me": {
                "get": {
                    "operationId": "getAuthMe",
                    "summary": "Inspect authenticated caller principal",
                    "security": bearer_security,
                    "responses": {
                        "200": {
                            "description": "Authenticated principal",
                            "content": {"application/json": {"schema": _ref("AuthMeResponse")}},
                        },
                        "401": _problem_response("Unauthenticated"),
                    },
                }
            },
            "/api/v1/orders": {
                "post": {
                    "operationId": "createOrder",
                    "summary": "Ingest an order idempotently",
                    "security": bearer_security,
                    "parameters": [idempotency_header],
                    "requestBody": {
                        "required": True,
                        "content": {"application/json": {"schema": _ref("OrderCreateRequest")}},
                    },
                    "responses": {
                        "201": {
                            "description": "Order ingested (or idempotent replay)",
                            "content": {"application/json": {"schema": _ref("OrderResponse")}},
                        },
                        "401": _problem_response("Unauthenticated"),
                        "403": _problem_response("Forbidden"),
                        "409": _problem_response("Idempotency conflict"),
                        "422": _problem_response("Validation failure"),
                    },
                },
                "get": {
                    "operationId": "listOrders",
                    "summary": "List orders with cursor pagination",
                    "security": bearer_security,
                    "parameters": [
                        {
                            "name": "store_id",
                            "in": "query",
                            "schema": {"type": "string", "format": "uuid"},
                        },
                        {"name": "status", "in": "query", "schema": {"type": "string"}},
                        {"name": "cursor", "in": "query", "schema": {"type": "string"}},
                        {
                            "name": "limit",
                            "in": "query",
                            "schema": {
                                "type": "integer",
                                "minimum": 1,
                                "maximum": 200,
                                "default": 50,
                            },
                        },
                    ],
                    "responses": {
                        "200": {
                            "description": "Paginated order list",
                            "content": {"application/json": {"schema": _ref("OrderListResponse")}},
                        },
                        "401": _problem_response("Unauthenticated"),
                    },
                },
            },
            "/api/v1/orders/{order_id}": {
                "get": {
                    "operationId": "getOrderDetail",
                    "summary": "Get order detail, assignment, and late-risk score",
                    "security": bearer_security,
                    "parameters": [
                        {
                            "name": "order_id",
                            "in": "path",
                            "required": True,
                            "schema": {"type": "string", "format": "uuid"},
                        }
                    ],
                    "responses": {
                        "200": {
                            "description": "Order detail",
                            "content": {
                                "application/json": {"schema": _ref("OrderDetailResponse")}
                            },
                        },
                        "401": _problem_response("Unauthenticated"),
                        "404": _problem_response("Order not found"),
                    },
                }
            },
            "/api/v1/orders/{order_id}/priority": {
                "patch": {
                    "operationId": "patchOrderPriority",
                    "summary": "Update order dispatch priority",
                    "security": bearer_security,
                    "parameters": [
                        {
                            "name": "order_id",
                            "in": "path",
                            "required": True,
                            "schema": {"type": "string", "format": "uuid"},
                        },
                        idempotency_header,
                    ],
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {"schema": _ref("OrderPriorityPatchRequest")}
                        },
                    },
                    "responses": {
                        "200": {
                            "description": "Updated order",
                            "content": {"application/json": {"schema": _ref("OrderResponse")}},
                        },
                        "401": _problem_response("Unauthenticated"),
                        "403": _problem_response("Dispatcher role required"),
                        "404": _problem_response("Order not found"),
                        "409": _problem_response("Stale plan version or idempotency conflict"),
                        "422": _problem_response("Invalid priority"),
                    },
                }
            },
            "/api/v1/riders": {
                "get": {
                    "operationId": "listRiders",
                    "summary": "List riders with load and shift state",
                    "security": bearer_security,
                    "parameters": [
                        {
                            "name": "store_id",
                            "in": "query",
                            "schema": {"type": "string", "format": "uuid"},
                        },
                        {"name": "status", "in": "query", "schema": {"type": "string"}},
                        {"name": "cursor", "in": "query", "schema": {"type": "string"}},
                        {
                            "name": "limit",
                            "in": "query",
                            "schema": {
                                "type": "integer",
                                "minimum": 1,
                                "maximum": 200,
                                "default": 50,
                            },
                        },
                    ],
                    "responses": {
                        "200": {
                            "description": "Paginated rider list",
                            "content": {"application/json": {"schema": _ref("RiderListResponse")}},
                        },
                        "401": _problem_response("Unauthenticated"),
                    },
                }
            },
            "/api/v1/riders/{rider_id}/availability": {
                "post": {
                    "operationId": "setRiderAvailability",
                    "summary": "Set rider operational availability (available or unavailable)",
                    "security": bearer_security,
                    "parameters": [
                        {
                            "name": "rider_id",
                            "in": "path",
                            "required": True,
                            "schema": {"type": "string", "format": "uuid"},
                        },
                        idempotency_header,
                    ],
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {"schema": _ref("RiderAvailabilityRequest")}
                        },
                    },
                    "responses": {
                        "200": {
                            "description": "Updated rider",
                            "content": {"application/json": {"schema": _ref("RiderResponse")}},
                        },
                        "401": _problem_response("Unauthenticated"),
                        "403": _problem_response("Dispatcher role required"),
                        "404": _problem_response("Rider not found"),
                        "409": _problem_response("Stale plan version or idempotency conflict"),
                        "422": _problem_response("Invalid status change"),
                    },
                }
            },
            "/api/v1/riders/{rider_id}/capacity": {
                "patch": {
                    "operationId": "patchRiderCapacity",
                    "summary": "Update rider max_orders and max_weight_g capacity",
                    "security": bearer_security,
                    "parameters": [
                        {
                            "name": "rider_id",
                            "in": "path",
                            "required": True,
                            "schema": {"type": "string", "format": "uuid"},
                        },
                        idempotency_header,
                    ],
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {"schema": _ref("RiderCapacityPatchRequest")}
                        },
                    },
                    "responses": {
                        "200": {
                            "description": "Updated rider",
                            "content": {"application/json": {"schema": _ref("RiderResponse")}},
                        },
                        "401": _problem_response("Unauthenticated"),
                        "403": _problem_response("Dispatcher role required"),
                        "404": _problem_response("Rider not found"),
                        "409": _problem_response("Stale plan version or picked-up load conflict"),
                        "422": _problem_response("Invalid capacity values"),
                    },
                }
            },
            "/api/v1/plan/current": {
                "get": {
                    "operationId": "getCurrentPlan",
                    "summary": "Get current immutable dispatch plan",
                    "security": bearer_security,
                    "parameters": [
                        {
                            "name": "store_id",
                            "in": "query",
                            "schema": {"type": "string", "format": "uuid"},
                        }
                    ],
                    "responses": {
                        "200": {
                            "description": "Current plan or no_plan state",
                            "content": {
                                "application/json": {"schema": _ref("PlanCurrentResponse")}
                            },
                        },
                        "401": _problem_response("Unauthenticated"),
                    },
                }
            },
            "/api/v1/plan/replan": {
                "post": {
                    "operationId": "enqueueReplan",
                    "summary": "Queue asynchronous dispatch re-plan job",
                    "security": bearer_security,
                    "parameters": [idempotency_header],
                    "requestBody": {
                        "required": True,
                        "content": {"application/json": {"schema": _ref("ReplanRequest")}},
                    },
                    "responses": {
                        "202": {
                            "description": "Re-plan job queued",
                            "content": {
                                "application/json": {"schema": _ref("ReplanAcceptedResponse")}
                            },
                        },
                        "401": _problem_response("Unauthenticated"),
                        "403": _problem_response("Dispatcher role required"),
                        "409": _problem_response("Stale plan version or idempotency conflict"),
                        "422": _problem_response("Invalid re-plan request"),
                    },
                }
            },
            "/api/v1/jobs/{job_id}": {
                "get": {
                    "operationId": "getJobStatus",
                    "summary": "Read asynchronous job execution status",
                    "security": bearer_security,
                    "parameters": [
                        {
                            "name": "job_id",
                            "in": "path",
                            "required": True,
                            "schema": {"type": "string", "format": "uuid"},
                        }
                    ],
                    "responses": {
                        "200": {
                            "description": "Job status",
                            "content": {"application/json": {"schema": _ref("JobStatusResponse")}},
                        },
                        "401": _problem_response("Unauthenticated"),
                        "404": _problem_response("Job not found"),
                    },
                }
            },
            "/api/v1/kpis": {
                "get": {
                    "operationId": "getKpis",
                    "summary": "Get dispatch KPIs for a UTC time range",
                    "security": bearer_security,
                    "parameters": [
                        {
                            "name": "from_utc",
                            "in": "query",
                            "required": True,
                            "schema": {"type": "string", "format": "date-time"},
                        },
                        {
                            "name": "to_utc",
                            "in": "query",
                            "required": True,
                            "schema": {"type": "string", "format": "date-time"},
                        },
                        {
                            "name": "store_id",
                            "in": "query",
                            "schema": {"type": "string", "format": "uuid"},
                        },
                        {
                            "name": "plan_version",
                            "in": "query",
                            "schema": {"type": "integer", "minimum": 1},
                        },
                    ],
                    "responses": {
                        "200": {
                            "description": "KPI summary or explicit no_data response",
                            "content": {"application/json": {"schema": _ref("KPIResponse")}},
                        },
                        "401": _problem_response("Unauthenticated"),
                        "422": _problem_response("Invalid time range"),
                    },
                }
            },
            "/api/v1/forecast": {
                "get": {
                    "operationId": "getForecast",
                    "summary": "Get 15-minute H3 zone demand forecasts",
                    "security": bearer_security,
                    "parameters": [
                        {"name": "zone_id", "in": "query", "schema": {"type": "string"}},
                        {
                            "name": "store_id",
                            "in": "query",
                            "schema": {"type": "string", "format": "uuid"},
                        },
                        {
                            "name": "start_utc",
                            "in": "query",
                            "required": True,
                            "schema": {"type": "string", "format": "date-time"},
                        },
                        {
                            "name": "horizon_minutes",
                            "in": "query",
                            "schema": {
                                "type": "integer",
                                "minimum": 15,
                                "maximum": 240,
                                "default": 60,
                            },
                        },
                    ],
                    "responses": {
                        "200": {
                            "description": "Forecast buckets with freshness metadata",
                            "content": {"application/json": {"schema": _ref("ForecastResponse")}},
                        },
                        "401": _problem_response("Unauthenticated"),
                        "422": _problem_response("Invalid query parameters"),
                    },
                }
            },
            "/api/v1/stream": {
                "get": {
                    "operationId": "streamEvents",
                    "summary": "Resumable Server-Sent Events stream (24h replay window)",
                    "security": bearer_security,
                    "parameters": [
                        {
                            "name": "store_id",
                            "in": "query",
                            "schema": {"type": "string", "format": "uuid"},
                        },
                        {"name": "Last-Event-ID", "in": "header", "schema": {"type": "string"}},
                    ],
                    "responses": {
                        "200": {
                            "description": "SSE stream carrying SSEEventData JSON payloads",
                            "content": {"text/event-stream": {"schema": _ref("SSEEventData")}},
                        },
                        "401": _problem_response("Unauthenticated"),
                        "410": _problem_response("SSE cursor expired beyond 24h retention"),
                    },
                }
            },
        },
        "components": {
            "securitySchemes": {
                "BearerAuth": {
                    "type": "http",
                    "scheme": "bearer",
                    "bearerFormat": "JWT",
                }
            },
            "schemas": build_openapi_components(),
        },
    }


def _yaml_scalar(value: Any) -> str:
    """Render a scalar YAML token deterministically."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return str(value)
    return json.dumps(str(value), ensure_ascii=False)


def _empty_or_scalar(item: Any) -> str:
    """Render an inline scalar or empty container for YAML output."""
    if isinstance(item, dict):
        return "{}"
    if isinstance(item, list):
        return "[]"
    return _yaml_scalar(item)


def _dump_yaml_lines(value: Any, indent: int = 0) -> list[str]:
    """Serialize JSON-compatible Python data structures as clean readable YAML."""
    prefix = "  " * indent
    if isinstance(value, dict):
        if not value:
            return [f"{prefix}{{}}"]
        lines: list[str] = []
        for key, item in value.items():
            key_str = str(key)
            if not key_str or any(ch in key_str for ch in ":#{}[],&*!|>'\"%@` "):
                rendered_key = json.dumps(key_str, ensure_ascii=False)
            else:
                rendered_key = key_str
            if (isinstance(item, dict) and item) or (isinstance(item, list) and item):
                lines.append(f"{prefix}{rendered_key}:")
                lines.extend(_dump_yaml_lines(item, indent + 1))
            else:
                lines.append(f"{prefix}{rendered_key}: {_empty_or_scalar(item)}")
        return lines
    if isinstance(value, list):
        if not value:
            return [f"{prefix}[]"]
        lines = []
        for item in value:
            if isinstance(item, dict) and item:
                nested = _dump_yaml_lines(item, indent + 1)
                first = nested[0].lstrip()
                lines.append(f"{prefix}- {first}")
                lines.extend(nested[1:])
            elif isinstance(item, list) and item:
                lines.append(f"{prefix}-")
                lines.extend(_dump_yaml_lines(item, indent + 1))
            else:
                lines.append(f"{prefix}- {_empty_or_scalar(item)}")
        return lines
    return [f"{prefix}{_yaml_scalar(value)}"]


def render_openapi_yaml() -> str:
    """Render the deterministic OpenAPI 3.1.0 YAML document."""
    lines = [
        "# Generated from apps/api/src/dispatchiq_api/schemas.py — do not hand-edit.",
        *_dump_yaml_lines(build_openapi_spec()),
    ]
    return "\n".join(lines) + "\n"
