"""Unit tests for versioned DispatchIQ event envelopes and typed payloads."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

import pytest
from dispatchiq_core.events import (
    AggregateType,
    EventEnvelope,
    EventType,
    OrderCreatedPayload,
    RiderCapacityChangedPayload,
)
from dispatchiq_core.models import ActorRef, ActorType
from pydantic import ValidationError


def _utc(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, 8, hour, minute, tzinfo=UTC)


def test_order_created_envelope_round_trip_and_utc_normalization() -> None:
    order_id = uuid4()
    store_id = uuid4()
    cairo_tz = timezone(timedelta(hours=2))

    envelope = EventEnvelope(
        event_id=uuid4(),
        schema_version=1,
        event_type=EventType.ORDER_CREATED,
        aggregate_type=AggregateType.ORDER,
        aggregate_id=order_id,
        aggregate_version=1,
        occurred_at=datetime(2026, 12, 8, 14, 0, tzinfo=cairo_tz),
        received_at=datetime(2026, 12, 8, 14, 0, 2, tzinfo=cairo_tz),
        idempotency_key="sim-seed-42-order-1",
        actor=ActorRef(type=ActorType.SIMULATOR, id="cairo-sim-v1"),
        payload={
            "order_id": str(order_id),
            "store_id": str(store_id),
            "customer_location": {"latitude": 30.05, "longitude": 31.33},
            "created_at": _utc(12, 0).isoformat(),
            "ready_at": _utc(12, 5).isoformat(),
            "promised_by": _utc(12, 30).isoformat(),
            "items": [
                {
                    "sku": "SKU-10",
                    "name": "Bread",
                    "quantity": 1,
                    "unit_weight_g": 450,
                }
            ],
            "weight_g": 500,
        },
    )

    assert envelope.occurred_at.tzinfo == UTC
    assert envelope.occurred_at.hour == 12
    parsed = envelope.parse_payload()
    assert isinstance(parsed, OrderCreatedPayload)
    assert parsed.order_id == order_id
    assert parsed.weight_g == 500


def test_rider_capacity_changed_envelope_validates_frozen_capacity() -> None:
    rider_id = uuid4()
    store_id = uuid4()
    envelope = EventEnvelope(
        event_id=uuid4(),
        event_type=EventType.RIDER_CAPACITY_CHANGED,
        aggregate_type=AggregateType.RIDER,
        aggregate_id=rider_id,
        occurred_at=_utc(12, 5),
        received_at=_utc(12, 5),
        idempotency_key="dispatcher-1-cap-1",
        actor=ActorRef(type=ActorType.USER, id="dispatcher-1"),
        payload={
            "rider_id": str(rider_id),
            "store_id": str(store_id),
            "previous_capacity": {"max_orders": 3, "max_weight_g": 12000},
            "new_capacity": {"max_orders": 2, "max_weight_g": 8000},
            "expected_plan_version": 4,
        },
    )
    parsed = envelope.parse_payload()
    assert isinstance(parsed, RiderCapacityChangedPayload)
    assert parsed.new_capacity.max_orders == 2
    assert parsed.new_capacity.max_weight_g == 8000


def test_envelope_rejects_mismatched_aggregate_or_bad_version_or_naive_ts() -> None:
    order_id = uuid4()
    base_kwargs: dict[str, Any] = {
        "event_id": uuid4(),
        "schema_version": 1,
        "event_type": EventType.ORDER_ACCEPTED,
        "aggregate_type": AggregateType.ORDER,
        "aggregate_id": order_id,
        "occurred_at": _utc(12, 0),
        "received_at": _utc(12, 0),
        "idempotency_key": "k1",
        "actor": ActorRef(type=ActorType.SYSTEM, id="api"),
        "payload": {
            "order_id": str(order_id),
            "store_id": str(uuid4()),
            "accepted_at": _utc(12, 0).isoformat(),
        },
    }

    # Mismatched aggregate_type
    with pytest.raises(ValidationError):
        EventEnvelope(**{**base_kwargs, "aggregate_type": AggregateType.RIDER})

    # Unsupported schema_version
    with pytest.raises(ValidationError):
        EventEnvelope(**{**base_kwargs, "schema_version": 2})

    # Naive occurred_at
    with pytest.raises(ValidationError):
        EventEnvelope(**{**base_kwargs, "occurred_at": datetime(2026, 12, 8, 12, 0)})

    # Missing required payload field
    with pytest.raises(ValidationError):
        EventEnvelope(**{**base_kwargs, "payload": {"order_id": str(order_id)}})
