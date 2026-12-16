"""Tests for deterministic simulator event generation."""

from __future__ import annotations

from datetime import UTC, date

from dispatchiq_core.events import EventType, OrderCreatedPayload
from dispatchiq_simulator.config import load_config
from dispatchiq_simulator.generate import generate_scenario


def test_generated_events_are_canonical_ordered_and_stable() -> None:
    config = load_config()
    scenario = generate_scenario(config, date(2026, 12, 13), seed=12)
    repeated = generate_scenario(config, date(2026, 12, 13), seed=12)

    events = scenario.events
    assert len(events) == len(scenario.orders)
    assert all(event.event_type == EventType.ORDER_CREATED for event in events)
    assert events == repeated.events
    assert list(events) == sorted(
        events,
        key=lambda event: (event.occurred_at, str(event.aggregate_id)),
    )
    assert len({event.event_id for event in events}) == len(events)
    assert len({event.idempotency_key for event in events}) == len(events)

    for event in events:
        payload = event.parse_payload()
        assert isinstance(payload, OrderCreatedPayload)
        assert event.aggregate_id == payload.order_id
        assert event.occurred_at.tzinfo == UTC
        assert event.received_at == event.occurred_at
