"""Versioned event envelope and typed domain event payloads."""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal
from uuid import UUID

from pydantic import Field, StrictStr, model_validator

from dispatchiq_core.models import (
    ActorRef,
    DomainModel,
    GeoPoint,
    OrderItem,
    OrderStatus,
    PlanStatus,
    RiderCapacity,
    RiderStatus,
    StrictNonNegativeInt,
    StrictPositiveInt,
    TriggerType,
    UTCDatetime,
)


class EventType(StrEnum):
    """Initial versioned domain event types."""

    ORDER_CREATED = "order.created"
    ORDER_ACCEPTED = "order.accepted"
    ORDER_PICKED_UP = "order.picked_up"
    ORDER_DELIVERED = "order.delivered"
    ORDER_CANCELLED = "order.cancelled"
    ORDER_PRIORITY_CHANGED = "order.priority_changed"
    RIDER_STATUS_CHANGED = "rider.status_changed"
    RIDER_CAPACITY_CHANGED = "rider.capacity_changed"
    PLAN_REPLAN_REQUESTED = "plan.replan_requested"
    PLAN_PUBLISHED = "plan.published"
    PLAN_APPLY_CONFIRMED = "plan.apply_confirmed"
    SCENARIO_COMPLETED = "scenario.completed"


class AggregateType(StrEnum):
    """Supported event-sourced aggregate types."""

    ORDER = "order"
    RIDER = "rider"
    PLAN = "plan"
    SCENARIO = "scenario"


class OrderCreatedPayload(DomainModel):
    order_id: UUID
    store_id: UUID
    customer_location: GeoPoint
    created_at: UTCDatetime
    ready_at: UTCDatetime
    promised_by: UTCDatetime
    items: tuple[OrderItem, ...] = Field(min_length=1)
    weight_g: StrictPositiveInt
    priority: StrictPositiveInt = 1


class OrderAcceptedPayload(DomainModel):
    order_id: UUID
    store_id: UUID
    accepted_at: UTCDatetime


class OrderPickedUpPayload(DomainModel):
    order_id: UUID
    rider_id: UUID
    plan_id: UUID
    picked_up_at: UTCDatetime


class OrderDeliveredPayload(DomainModel):
    order_id: UUID
    rider_id: UUID
    plan_id: UUID
    delivered_at: UTCDatetime


class OrderCancelledPayload(DomainModel):
    order_id: UUID
    store_id: UUID
    previous_status: OrderStatus
    reason: StrictStr = Field(min_length=1, max_length=256)
    requires_return: bool = False


class OrderPriorityChangedPayload(DomainModel):
    order_id: UUID
    previous_priority: StrictPositiveInt
    new_priority: StrictPositiveInt
    expected_plan_version: StrictNonNegativeInt


class RiderStatusChangedPayload(DomainModel):
    rider_id: UUID
    store_id: UUID
    previous_status: RiderStatus
    new_status: RiderStatus
    expected_plan_version: StrictNonNegativeInt
    unavailable_until: UTCDatetime | None = None
    reason: StrictStr | None = Field(default=None, max_length=256)


class RiderCapacityChangedPayload(DomainModel):
    rider_id: UUID
    store_id: UUID
    previous_capacity: RiderCapacity
    new_capacity: RiderCapacity
    expected_plan_version: StrictNonNegativeInt


class PlanReplanRequestedPayload(DomainModel):
    job_id: UUID
    store_id: UUID
    trigger: TriggerType
    expected_plan_version: StrictNonNegativeInt | None = None


class PlanPublishedPayload(DomainModel):
    plan_id: UUID
    store_id: UUID
    version: StrictPositiveInt
    status: PlanStatus
    solver_name: StrictStr = Field(min_length=1, max_length=64)
    solver_time_ms: StrictNonNegativeInt


class PlanApplyConfirmedPayload(DomainModel):
    proposal_id: UUID
    job_id: UUID
    store_id: UUID
    expected_plan_version: StrictNonNegativeInt
    audit_id: UUID


class ScenarioCompletedPayload(DomainModel):
    scenario_id: UUID
    store_id: UUID
    base_plan_version: StrictPositiveInt
    status: PlanStatus


EVENT_PAYLOAD_MODELS: dict[EventType, type[DomainModel]] = {
    EventType.ORDER_CREATED: OrderCreatedPayload,
    EventType.ORDER_ACCEPTED: OrderAcceptedPayload,
    EventType.ORDER_PICKED_UP: OrderPickedUpPayload,
    EventType.ORDER_DELIVERED: OrderDeliveredPayload,
    EventType.ORDER_CANCELLED: OrderCancelledPayload,
    EventType.ORDER_PRIORITY_CHANGED: OrderPriorityChangedPayload,
    EventType.RIDER_STATUS_CHANGED: RiderStatusChangedPayload,
    EventType.RIDER_CAPACITY_CHANGED: RiderCapacityChangedPayload,
    EventType.PLAN_REPLAN_REQUESTED: PlanReplanRequestedPayload,
    EventType.PLAN_PUBLISHED: PlanPublishedPayload,
    EventType.PLAN_APPLY_CONFIRMED: PlanApplyConfirmedPayload,
    EventType.SCENARIO_COMPLETED: ScenarioCompletedPayload,
}

_EVENT_AGGREGATE_MAP: dict[EventType, AggregateType] = {
    EventType.ORDER_CREATED: AggregateType.ORDER,
    EventType.ORDER_ACCEPTED: AggregateType.ORDER,
    EventType.ORDER_PICKED_UP: AggregateType.ORDER,
    EventType.ORDER_DELIVERED: AggregateType.ORDER,
    EventType.ORDER_CANCELLED: AggregateType.ORDER,
    EventType.ORDER_PRIORITY_CHANGED: AggregateType.ORDER,
    EventType.RIDER_STATUS_CHANGED: AggregateType.RIDER,
    EventType.RIDER_CAPACITY_CHANGED: AggregateType.RIDER,
    EventType.PLAN_REPLAN_REQUESTED: AggregateType.PLAN,
    EventType.PLAN_PUBLISHED: AggregateType.PLAN,
    EventType.PLAN_APPLY_CONFIRMED: AggregateType.PLAN,
    EventType.SCENARIO_COMPLETED: AggregateType.SCENARIO,
}


class EventEnvelope(DomainModel):
    """Canonical versioned event envelope shared across ingestion, simulator, and replay."""

    event_id: UUID
    schema_version: Literal[1] = 1
    event_type: EventType
    aggregate_type: AggregateType
    aggregate_id: UUID
    aggregate_version: StrictPositiveInt = 1
    occurred_at: UTCDatetime
    received_at: UTCDatetime
    idempotency_key: StrictStr = Field(min_length=1, max_length=256)
    actor: ActorRef
    payload: dict[str, Any]

    @model_validator(mode="after")
    def _validate_envelope_consistency(self) -> EventEnvelope:
        expected_aggregate = _EVENT_AGGREGATE_MAP[self.event_type]
        if self.aggregate_type != expected_aggregate:
            raise ValueError(
                f"event_type '{self.event_type.value}' requires aggregate_type "
                f"'{expected_aggregate.value}', got '{self.aggregate_type.value}'"
            )
        payload_model = EVENT_PAYLOAD_MODELS[self.event_type]
        payload_model.model_validate(self.payload)
        return self

    def parse_payload(self) -> DomainModel:
        """Return the typed payload model corresponding to event_type."""
        payload_model = EVENT_PAYLOAD_MODELS[self.event_type]
        return payload_model.model_validate(self.payload)
