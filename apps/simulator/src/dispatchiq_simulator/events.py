"""Canonical, deterministic event-envelope construction for simulations."""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID, uuid5

from dispatchiq_core.events import (
    AggregateType,
    EventEnvelope,
    EventType,
    OrderCreatedPayload,
)
from dispatchiq_core.models import ActorRef, ActorType, Order


def build_order_created_events(
    orders: Sequence[Order],
    run_id: UUID,
) -> tuple[EventEnvelope, ...]:
    """Create stable ``order.created`` events in logical event-time order."""
    events: list[EventEnvelope] = []
    ordered_orders = sorted(orders, key=lambda order: (order.created_at, str(order.id)))
    for order in ordered_orders:
        payload = OrderCreatedPayload(
            order_id=order.id,
            store_id=order.store_id,
            customer_location=order.customer_location,
            created_at=order.created_at,
            ready_at=order.ready_at,
            promised_by=order.promised_by,
            items=order.items,
            weight_g=order.weight_g,
            priority=order.priority,
        )
        events.append(
            EventEnvelope(
                event_id=uuid5(run_id, f"event:order.created:{order.id}"),
                event_type=EventType.ORDER_CREATED,
                aggregate_type=AggregateType.ORDER,
                aggregate_id=order.id,
                aggregate_version=1,
                occurred_at=order.created_at,
                # This is simulated receipt time, fixed to event time so runs replay exactly.
                received_at=order.created_at,
                idempotency_key=f"sim:{run_id}:order.created:{order.id}",
                actor=ActorRef(type=ActorType.SIMULATOR, id="dispatchiq-simulator"),
                payload=payload.model_dump(mode="json"),
            )
        )
    return tuple(events)
