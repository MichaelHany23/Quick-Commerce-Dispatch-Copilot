from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta
from uuid import uuid4

import pytest
from dispatchiq_core.events import AggregateType, EventEnvelope, EventType
from dispatchiq_core.models import (
    GeoPoint,
    Order,
    OrderItem,
    Rider,
    RiderCapacity,
    Store,
)
from dispatchiq_persistence.simulation_runs import (
    AcceptedCounts,
    SimulationRunInput,
    SimulationRunPersistResult,
)
from dispatchiq_simulator.config import load_config
from dispatchiq_simulator.generate import generate_scenario
from dispatchiq_simulator.persist import (
    SimulatorPersistenceConfigError,
    database_url_from_env,
    persist_scenario,
    validate_scenario,
)

SIMULATION_DAY = date(2026, 12, 13)


class SpyWriter:
    """In-memory spy verifying persist_run calls and arguments."""

    def __init__(self, status: str = "loaded") -> None:
        self.calls: list[SimulationRunInput] = []
        self._status = status

    def persist_run(self, run: SimulationRunInput) -> SimulationRunPersistResult:
        self.calls.append(run)
        status: str = self._status
        assert status in ("loaded", "already_loaded")
        return SimulationRunPersistResult(
            run_id=run.run_id,
            status="loaded" if status == "loaded" else "already_loaded",
            content_hash="0" * 64,
            accepted=AcceptedCounts(
                stores=len(run.stores),
                riders=len(run.riders),
                orders=len(run.orders),
                events=len(run.events),
            ),
        )


class FailingWriter:
    """Writer stub that fails if invoked or raises an unexpected DB error."""

    def __init__(self, exc: Exception) -> None:
        self.called = False
        self._exc = exc

    def persist_run(self, run: SimulationRunInput) -> SimulationRunPersistResult:
        self.called = True
        raise self._exc


def test_valid_scenario_passes_gate_and_invokes_writer_once() -> None:
    config = load_config()
    scenario = generate_scenario(config, SIMULATION_DAY, seed=101, scale="small")
    writer = SpyWriter(status="loaded")

    result = persist_scenario(scenario, config, writer=writer)

    assert result.status == "loaded"
    assert result.run_id == scenario.run_id
    assert result.rejected == ()
    assert result.accepted == AcceptedCounts(
        stores=len(scenario.stores),
        riders=len(scenario.riders),
        orders=len(scenario.orders),
        events=len(scenario.events),
    )
    assert len(writer.calls) == 1
    assert writer.calls[0].config_version == config.config_version
    assert writer.calls[0].config_hash == config.config_hash


def test_exact_retry_propagates_already_loaded_status() -> None:
    config = load_config()
    scenario = generate_scenario(config, SIMULATION_DAY, seed=102, scale="small")
    writer = SpyWriter(status="already_loaded")

    result = persist_scenario(scenario, config, writer=writer)

    assert result.status == "already_loaded"
    assert result.accepted.orders == len(scenario.orders)
    assert result.rejected == ()


def test_invalid_promise_time_rejects_atomically_without_calling_writer() -> None:
    config = load_config()
    scenario = generate_scenario(config, SIMULATION_DAY, seed=103, scale="small")
    target = scenario.orders[0]
    too_short_order = Order.model_construct(
        id=target.id,
        store_id=target.store_id,
        customer_location=target.customer_location,
        created_at=target.created_at,
        ready_at=target.ready_at,
        promised_by=target.created_at + timedelta(minutes=5),
        items=target.items,
        weight_g=target.weight_g,
        status=target.status,
        priority=target.priority,
    )
    bad_scenario = replace(scenario, orders=(too_short_order, *scenario.orders[1:]))
    writer = SpyWriter()

    result = persist_scenario(bad_scenario, config, writer=writer)

    assert result.status == "rejected"
    assert result.accepted == AcceptedCounts(stores=0, riders=0, orders=0, events=0)
    assert writer.calls == []
    assert any(
        item.record_type == "order"
        and item.record_id == str(target.id)
        and item.code == "invalid_promise_window"
        for item in result.rejected
    )


def test_promise_outside_configured_bounds_is_rejected() -> None:
    config = load_config()
    scenario = generate_scenario(config, SIMULATION_DAY, seed=104, scale="small")
    target = scenario.orders[0]
    # 60 minutes satisfies core 15-90m, but exceeds sim_config.yaml window_max_s (2700s = 45m).
    over_config_order = Order.model_construct(
        id=target.id,
        store_id=target.store_id,
        customer_location=target.customer_location,
        created_at=target.created_at,
        ready_at=target.ready_at,
        promised_by=target.created_at + timedelta(minutes=60),
        items=target.items,
        weight_g=target.weight_g,
        status=target.status,
        priority=target.priority,
    )
    bad_scenario = replace(scenario, orders=(over_config_order, *scenario.orders[1:]))
    writer = SpyWriter()

    result = persist_scenario(bad_scenario, config, writer=writer)

    assert result.status == "rejected"
    assert writer.calls == []
    assert any(
        item.record_type == "order"
        and item.record_id == str(target.id)
        and item.code == "promise_outside_configured_bounds"
        for item in result.rejected
    )


def test_invalid_ready_time_and_naive_timestamp_are_rejected() -> None:
    config = load_config()
    scenario = generate_scenario(config, SIMULATION_DAY, seed=105, scale="small")
    first = scenario.orders[0]
    second = scenario.orders[1]
    ready_before_created = Order.model_construct(
        id=first.id,
        store_id=first.store_id,
        customer_location=first.customer_location,
        created_at=first.created_at,
        ready_at=first.created_at - timedelta(seconds=30),
        promised_by=first.promised_by,
        items=first.items,
        weight_g=first.weight_g,
        status=first.status,
        priority=first.priority,
    )
    naive_created = Order.model_construct(
        id=second.id,
        store_id=second.store_id,
        customer_location=second.customer_location,
        created_at=datetime(2026, 12, 13, 12, 0),
        ready_at=second.ready_at,
        promised_by=second.promised_by,
        items=second.items,
        weight_g=second.weight_g,
        status=second.status,
        priority=second.priority,
    )
    bad_scenario = replace(
        scenario,
        orders=(ready_before_created, naive_created, *scenario.orders[2:]),
    )
    writer = SpyWriter()

    result = persist_scenario(bad_scenario, config, writer=writer)

    assert result.status == "rejected"
    assert writer.calls == []
    codes = {(item.record_id, item.code) for item in result.rejected}
    assert (str(first.id), "ready_before_created") in codes
    assert (str(second.id), "invalid_timestamp") in codes


def test_invalid_quantities_weights_and_rider_capacity_are_rejected() -> None:
    config = load_config()
    scenario = generate_scenario(config, SIMULATION_DAY, seed=106, scale="small")
    order = scenario.orders[0]
    bad_item = OrderItem.model_construct(
        sku="SYN-0001",
        name="Bad item",
        quantity=0,
        unit_weight_g=-10,
    )
    bad_order = Order.model_construct(
        id=order.id,
        store_id=order.store_id,
        customer_location=order.customer_location,
        created_at=order.created_at,
        ready_at=order.ready_at,
        promised_by=order.promised_by,
        items=(bad_item,),
        weight_g=0,
        status=order.status,
        priority=order.priority,
    )
    rider = scenario.riders[0]
    bad_rider = Rider.model_construct(
        id=rider.id,
        store_id=rider.store_id,
        vehicle_type=rider.vehicle_type,
        capacity=RiderCapacity.model_construct(max_orders=0, max_weight_g=5000),
        shift_start=rider.shift_start,
        shift_end=rider.shift_end,
        status=rider.status,
        current_location=rider.current_location,
        active_plan_id=rider.active_plan_id,
    )
    bad_scenario = replace(
        scenario,
        orders=(bad_order, *scenario.orders[1:]),
        riders=(bad_rider, *scenario.riders[1:]),
    )
    writer = SpyWriter()

    result = persist_scenario(bad_scenario, config, writer=writer)

    assert result.status == "rejected"
    assert writer.calls == []
    codes = {(item.record_type, item.code) for item in result.rejected}
    assert ("order", "invalid_item_quantity") in codes
    assert ("order", "invalid_item_weight") in codes
    assert ("order", "invalid_weight") in codes
    assert ("rider", "invalid_capacity") in codes


def test_out_of_bounds_and_invalid_coordinates_are_rejected() -> None:
    config = load_config()
    scenario = generate_scenario(config, SIMULATION_DAY, seed=107, scale="small")
    store = scenario.stores[0]
    out_of_bounds_store = Store.model_construct(
        id=store.id,
        name=store.name,
        location=GeoPoint.model_construct(latitude=30.5, longitude=31.25),
        opens_at=store.opens_at,
        closes_at=store.closes_at,
        prep_time_s=store.prep_time_s,
        timezone=store.timezone,
    )
    order = scenario.orders[0]
    nan_order = Order.model_construct(
        id=order.id,
        store_id=order.store_id,
        customer_location=GeoPoint.model_construct(latitude=float("nan"), longitude=31.25),
        created_at=order.created_at,
        ready_at=order.ready_at,
        promised_by=order.promised_by,
        items=order.items,
        weight_g=order.weight_g,
        status=order.status,
        priority=order.priority,
    )
    bad_scenario = replace(
        scenario,
        stores=(out_of_bounds_store, *scenario.stores[1:]),
        orders=(nan_order, *scenario.orders[1:]),
    )
    writer = SpyWriter()

    result = persist_scenario(bad_scenario, config, writer=writer)

    assert result.status == "rejected"
    assert writer.calls == []
    codes = {(item.record_type, item.code) for item in result.rejected}
    assert ("store", "out_of_bounds_location") in codes
    assert ("order", "invalid_coordinates") in codes


def test_inconsistent_event_order_and_run_metadata_are_rejected() -> None:
    config = load_config()
    scenario = generate_scenario(config, SIMULATION_DAY, seed=108, scale="small")

    # Drop one event and tamper with another event's ID and payload store_id.
    dropped_order_id = scenario.events[0].aggregate_id
    target_event = scenario.events[1]
    tampered_payload = dict(target_event.payload)
    tampered_payload["store_id"] = str(uuid4())
    tampered_event = EventEnvelope.model_construct(
        event_id=uuid4(),
        schema_version=1,
        event_type=EventType.ORDER_CREATED,
        aggregate_type=AggregateType.ORDER,
        aggregate_id=target_event.aggregate_id,
        aggregate_version=1,
        occurred_at=target_event.occurred_at,
        received_at=target_event.received_at,
        idempotency_key="wrong-key",
        actor=target_event.actor,
        payload=tampered_payload,
    )
    bad_scenario = replace(
        scenario,
        run_id=uuid4(),
        events=(tampered_event, *scenario.events[2:]),
    )
    writer = SpyWriter()

    result = persist_scenario(bad_scenario, config, writer=writer)

    assert result.status == "rejected"
    assert result.accepted == AcceptedCounts(stores=0, riders=0, orders=0, events=0)
    assert writer.calls == []
    codes = {(item.record_type, item.record_id, item.code) for item in result.rejected}
    assert ("run", str(bad_scenario.run_id), "run_id_mismatch") in codes
    assert ("order", str(dropped_order_id), "missing_order_event") in codes
    assert ("event", str(tampered_event.event_id), "unstable_event_id") in codes
    assert ("event", str(tampered_event.event_id), "invalid_idempotency_key") in codes
    assert ("event", str(tampered_event.event_id), "payload_store_mismatch") in codes


def test_unexpected_writer_exception_propagates() -> None:
    config = load_config()
    scenario = generate_scenario(config, SIMULATION_DAY, seed=109, scale="small")
    writer = FailingWriter(RuntimeError("database unreachable"))

    with pytest.raises(RuntimeError, match="database unreachable"):
        persist_scenario(scenario, config, writer=writer)

    assert writer.called is True


def test_validation_is_deterministic_across_repeated_calls() -> None:
    config = load_config()
    scenario = generate_scenario(config, SIMULATION_DAY, seed=110, scale="small")
    bad_scenario = replace(scenario, events=scenario.events[1:])

    first = validate_scenario(bad_scenario, config)
    second = validate_scenario(bad_scenario, config)

    assert first == second
    assert len(first) == 1
    assert first[0].code == "missing_order_event"


def test_database_url_from_env_requires_explicit_postgres_url() -> None:
    with pytest.raises(SimulatorPersistenceConfigError, match="DATABASE_URL"):
        database_url_from_env({})
    with pytest.raises(SimulatorPersistenceConfigError, match="PostgreSQL"):
        database_url_from_env({"DATABASE_URL": "sqlite:///local.db"})
    with pytest.raises(SimulatorPersistenceConfigError, match="PostgreSQL"):
        database_url_from_env({"DATABASE_URL": "postgresql://localhost/"})

    valid = "postgresql://dispatchiq@127.0.0.1:55432/dispatchiq_test"
    assert database_url_from_env({"DATABASE_URL": valid}) == valid
    assert (
        database_url_from_env({"DATABASE_URL": "postgresql+psycopg://127.0.0.1/dispatchiq_test"})
        == "postgresql+psycopg://127.0.0.1/dispatchiq_test"
    )
