from __future__ import annotations

import inspect
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from uuid import UUID, uuid4

import pytest
from dispatchiq_core.events import (
    AggregateType,
    EventEnvelope,
    EventType,
    OrderCreatedPayload,
)
from dispatchiq_core.models import (
    ActorRef,
    ActorType,
    GeoPoint,
    Order,
    OrderItem,
    Rider,
    RiderCapacity,
    RiderStatus,
    Store,
    VehicleType,
)
from dispatchiq_persistence import simulation_runs as simulation_runs_module
from dispatchiq_persistence.db import create_session_factory
from dispatchiq_persistence.models import (
    EventRow,
    OrderRow,
    RiderRow,
    SimulationRunRow,
    StoreRow,
)
from dispatchiq_persistence.simulation_runs import (
    AcceptedCounts,
    SimulationRunConflictError,
    SimulationRunInput,
    SimulationRunRepository,
    compute_simulation_run_content_hash,
)
from geoalchemy2.elements import WKTElement
from sqlalchemy import delete, func, select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session


def _sample_run(
    *,
    run_id: UUID | None = None,
    store_id: UUID | None = None,
    rider_id: UUID | None = None,
    order_id: UUID | None = None,
    event_id: UUID | None = None,
    seed: int = 42,
    weight_g: int = 800,
) -> SimulationRunInput:
    effective_run_id = run_id or uuid4()
    effective_store_id = store_id or uuid4()
    effective_rider_id = rider_id or uuid4()
    effective_order_id = order_id or uuid4()
    effective_event_id = event_id or uuid4()

    created_at = datetime(2026, 12, 13, 10, 0, tzinfo=UTC)
    ready_at = created_at + timedelta(minutes=5)
    promised_by = created_at + timedelta(minutes=30)
    location = GeoPoint(latitude=30.0444, longitude=31.2357)
    customer_location = GeoPoint(latitude=30.0555, longitude=31.2455)
    item = OrderItem(sku="SYN-0001", name="Synthetic item", quantity=1, unit_weight_g=weight_g)

    store = Store(
        id=effective_store_id,
        name="Persistence Test Store",
        location=location,
        opens_at=time(8, 0),
        closes_at=time(23, 0),
        prep_time_s=180,
        timezone="Africa/Cairo",
    )
    rider = Rider(
        id=effective_rider_id,
        store_id=effective_store_id,
        vehicle_type=VehicleType.SCOOTER,
        capacity=RiderCapacity(max_orders=3, max_weight_g=12_000),
        shift_start=datetime(2026, 12, 13, 8, 0, tzinfo=UTC),
        shift_end=datetime(2026, 12, 13, 18, 0, tzinfo=UTC),
        status=RiderStatus.AVAILABLE,
        current_location=location,
    )
    order = Order(
        id=effective_order_id,
        store_id=effective_store_id,
        customer_location=customer_location,
        created_at=created_at,
        ready_at=ready_at,
        promised_by=promised_by,
        items=(item,),
        weight_g=weight_g,
    )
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
    event = EventEnvelope(
        event_id=effective_event_id,
        schema_version=1,
        event_type=EventType.ORDER_CREATED,
        aggregate_type=AggregateType.ORDER,
        aggregate_id=order.id,
        aggregate_version=1,
        occurred_at=created_at,
        received_at=created_at,
        idempotency_key=f"sim:{effective_run_id}:order.created:{order.id}",
        actor=ActorRef(type=ActorType.SIMULATOR, id="dispatchiq-simulator"),
        payload=payload.model_dump(mode="json"),
    )
    return SimulationRunInput(
        run_id=effective_run_id,
        config_version=1,
        config_hash="a" * 64,
        simulation_day=date(2026, 12, 13),
        seed=seed,
        scale="small",
        geography_fixture_sha256="b" * 64,
        stores=(store,),
        riders=(rider,),
        orders=(order,),
        events=(event,),
    )


def _cleanup_run(engine: Engine, run_id: UUID) -> None:
    with Session(engine) as session, session.begin():
        session.execute(delete(EventRow).where(EventRow.simulation_run_id == run_id))
        session.execute(delete(OrderRow).where(OrderRow.simulation_run_id == run_id))
        session.execute(delete(RiderRow).where(RiderRow.simulation_run_id == run_id))
        session.execute(delete(StoreRow).where(StoreRow.simulation_run_id == run_id))
        session.execute(delete(SimulationRunRow).where(SimulationRunRow.run_id == run_id))


def test_persistence_module_does_not_import_simulator() -> None:
    source = inspect.getsource(simulation_runs_module)
    assert "dispatchiq_simulator" not in source


def test_content_hash_is_deterministic_and_sensitive_to_config_version_and_contents() -> None:
    base = _sample_run(run_id=UUID("11111111-1111-5111-8111-111111111111"))
    digest = compute_simulation_run_content_hash(base)

    assert len(digest) == 64
    assert digest == compute_simulation_run_content_hash(base)
    assert digest != compute_simulation_run_content_hash(replace(base, config_version=2))
    assert digest != compute_simulation_run_content_hash(replace(base, seed=base.seed + 1))


def test_persist_retry_conflict_and_replay_by_run_id(database_engine: Engine) -> None:
    run = _sample_run()
    repository = SimulationRunRepository(create_session_factory(database_engine))
    _cleanup_run(database_engine, run.run_id)
    try:
        first = repository.persist_run(run)
        assert first.status == "loaded"
        assert first.accepted == AcceptedCounts(stores=1, riders=1, orders=1, events=1)

        retry = repository.persist_run(run)
        assert retry.status == "already_loaded"
        assert retry.accepted == first.accepted
        assert retry.content_hash == first.content_hash

        with Session(database_engine) as session:
            assert (
                session.scalar(
                    select(func.count())
                    .select_from(OrderRow)
                    .where(OrderRow.simulation_run_id == run.run_id)
                )
                == 1
            )
            assert (
                session.scalar(
                    select(func.count())
                    .select_from(EventRow)
                    .where(EventRow.simulation_run_id == run.run_id)
                )
                == 1
            )

        changed = _sample_run(
            run_id=run.run_id,
            store_id=run.stores[0].id,
            rider_id=run.riders[0].id,
            order_id=run.orders[0].id,
            event_id=run.events[0].event_id,
            weight_g=1200,
        )
        with pytest.raises(SimulationRunConflictError):
            repository.persist_run(changed)

        replayed = repository.get_run(run.run_id)
        assert replayed is not None
        assert replayed.run_id == run.run_id
        assert replayed.config_version == run.config_version
        assert replayed.config_hash == run.config_hash
        assert replayed.content_hash == first.content_hash
        assert replayed.stores == run.stores
        assert replayed.riders == run.riders
        assert replayed.orders == run.orders
        assert replayed.events == run.events
    finally:
        _cleanup_run(database_engine, run.run_id)


def test_atomic_rollback_on_db_constraint_failure_and_restrict_delete(
    database_engine: Engine,
) -> None:
    non_sim_store_id = uuid4()
    colliding_run = _sample_run(store_id=non_sim_store_id)
    repository = SimulationRunRepository(create_session_factory(database_engine))
    _cleanup_run(database_engine, colliding_run.run_id)
    try:
        with Session(database_engine) as session, session.begin():
            session.add(
                StoreRow(
                    id=non_sim_store_id,
                    simulation_run_id=None,
                    name="Existing non-simulator store",
                    location=WKTElement("POINT(31.2357 30.0444)", srid=4326),
                    opens_at_local=time(8, 0),
                    closes_at_local=time(23, 0),
                    prep_time_s=300,
                )
            )

        # Store ID collides with existing non-simulator store -> entire transaction must roll back.
        with pytest.raises(IntegrityError):
            repository.persist_run(colliding_run)

        with Session(database_engine) as session:
            assert session.get(SimulationRunRow, colliding_run.run_id) is None
            assert (
                session.scalar(
                    select(func.count())
                    .select_from(OrderRow)
                    .where(OrderRow.simulation_run_id == colliding_run.run_id)
                )
                == 0
            )
            assert (
                session.scalar(
                    select(func.count())
                    .select_from(EventRow)
                    .where(EventRow.simulation_run_id == colliding_run.run_id)
                )
                == 0
            )
            non_sim = session.get(StoreRow, non_sim_store_id)
            assert non_sim is not None
            assert non_sim.simulation_run_id is None

        valid_run = _sample_run()
        repository.persist_run(valid_run)
        try:
            with (
                Session(database_engine) as session,
                pytest.raises(IntegrityError),
                session.begin(),
            ):
                session.execute(
                    delete(SimulationRunRow).where(SimulationRunRow.run_id == valid_run.run_id)
                )
        finally:
            _cleanup_run(database_engine, valid_run.run_id)
    finally:
        with Session(database_engine) as session, session.begin():
            session.execute(delete(StoreRow).where(StoreRow.id == non_sim_store_id))
