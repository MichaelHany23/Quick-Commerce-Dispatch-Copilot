"""Transactional persistence and replay repository for simulator runs."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Literal
from uuid import UUID

from dispatchiq_core.errors import IdempotencyConflict
from dispatchiq_core.events import AggregateType, EventEnvelope, EventType
from dispatchiq_core.models import (
    ActorRef,
    GeoPoint,
    Order,
    OrderItem,
    OrderStatus,
    Rider,
    RiderCapacity,
    RiderStatus,
    Store,
    VehicleType,
)
from geoalchemy2.elements import WKTElement
from sqlalchemy import Float, func, select, type_coerce
from sqlalchemy.orm import Session, sessionmaker

from dispatchiq_persistence.models import (
    EventRow,
    OrderRow,
    RiderRow,
    SimulationRunRow,
    StoreRow,
)
from dispatchiq_persistence.unit_of_work import SqlAlchemyUnitOfWork


class SimulationRunConflictError(IdempotencyConflict):
    """Raised when an existing simulation run ID is reused with different metadata/content."""

    code = "simulation_run_conflict"


@dataclass(frozen=True)
class AcceptedCounts:
    """Entity and event counts persisted for a simulation run."""

    stores: int
    riders: int
    orders: int
    events: int


@dataclass(frozen=True)
class SimulationRunInput:
    """Typed persistence payload for one validated simulation run."""

    run_id: UUID
    config_version: int
    config_hash: str
    simulation_day: date
    seed: int
    scale: str
    geography_fixture_sha256: str | None
    stores: tuple[Store, ...]
    riders: tuple[Rider, ...]
    orders: tuple[Order, ...]
    events: tuple[EventEnvelope, ...]


@dataclass(frozen=True)
class SimulationRunPersistResult:
    """Outcome returned after persisting or retrying a simulation run."""

    run_id: UUID
    status: Literal["loaded", "already_loaded"]
    content_hash: str
    accepted: AcceptedCounts


@dataclass(frozen=True)
class ReplayedSimulationRun:
    """Reconstructed simulation run metadata, projections, and events loaded by run ID."""

    run_id: UUID
    config_version: int
    config_hash: str
    content_hash: str
    simulation_day: date
    seed: int
    scale: str
    geography_fixture_sha256: str | None
    store_count: int
    rider_count: int
    order_count: int
    event_count: int
    created_at: datetime
    stores: tuple[Store, ...]
    riders: tuple[Rider, ...]
    orders: tuple[Order, ...]
    events: tuple[EventEnvelope, ...]


def compute_simulation_run_content_hash(run: SimulationRunInput) -> str:
    """Compute a deterministic lowercase SHA-256 hex digest of run contents and config_version."""
    canonical_payload = {
        "run_id": str(run.run_id),
        "config_version": run.config_version,
        "config_hash": run.config_hash,
        "simulation_day": run.simulation_day.isoformat(),
        "seed": run.seed,
        "scale": run.scale,
        "geography_fixture_sha256": run.geography_fixture_sha256,
        "stores": [store.model_dump(mode="json") for store in run.stores],
        "riders": [rider.model_dump(mode="json") for rider in run.riders],
        "orders": [order.model_dump(mode="json") for order in run.orders],
        "events": [event.model_dump(mode="json") for event in run.events],
    }
    encoded = json.dumps(
        canonical_payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _point_wkt(point: GeoPoint) -> WKTElement:
    return WKTElement(f"POINT({point.longitude} {point.latitude})", srid=4326)


def _derive_event_store_id(event: EventEnvelope, orders_by_id: dict[UUID, Order]) -> UUID:
    parsed_payload = event.parse_payload()
    store_id = getattr(parsed_payload, "store_id", None)
    if isinstance(store_id, UUID):
        return store_id
    order_id = getattr(parsed_payload, "order_id", None)
    if isinstance(order_id, UUID) and order_id in orders_by_id:
        return orders_by_id[order_id].store_id
    raise ValueError(
        f"Cannot derive store_id from payload of event {event.event_id} ({event.event_type.value})"
    )


def _mismatched_run_fields(
    existing: SimulationRunRow,
    run: SimulationRunInput,
    content_hash: str,
) -> list[str]:
    mismatched: list[str] = []
    comparisons = (
        ("config_version", existing.config_version, run.config_version),
        ("config_hash", existing.config_hash, run.config_hash),
        ("content_hash", existing.content_hash, content_hash),
        ("simulation_day", existing.simulation_day, run.simulation_day),
        ("seed", existing.seed, run.seed),
        ("scale", existing.scale, run.scale),
        (
            "geography_fixture_sha256",
            existing.geography_fixture_sha256,
            run.geography_fixture_sha256,
        ),
        ("store_count", existing.store_count, len(run.stores)),
        ("rider_count", existing.rider_count, len(run.riders)),
        ("order_count", existing.order_count, len(run.orders)),
        ("event_count", existing.event_count, len(run.events)),
    )
    for field_name, existing_value, incoming_value in comparisons:
        if existing_value != incoming_value:
            mismatched.append(field_name)
    return mismatched


class SimulationRunRepository:
    """Transactional Postgres/PostGIS writer and replay reader for simulation runs."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def persist_run(self, run: SimulationRunInput) -> SimulationRunPersistResult:
        """Persist a simulation run atomically or return already_loaded on an exact retry."""
        content_hash = compute_simulation_run_content_hash(run)
        with SqlAlchemyUnitOfWork(self._session_factory) as uow:
            existing = uow.session.get(SimulationRunRow, run.run_id)
            if existing is not None:
                mismatched = _mismatched_run_fields(existing, run, content_hash)
                if mismatched:
                    raise SimulationRunConflictError(
                        f"Simulation run {run.run_id} already exists with different "
                        f"{', '.join(mismatched)}",
                        details={"run_id": str(run.run_id), "mismatched_fields": mismatched},
                    )
                return SimulationRunPersistResult(
                    run_id=run.run_id,
                    status="already_loaded",
                    content_hash=existing.content_hash,
                    accepted=AcceptedCounts(
                        stores=existing.store_count,
                        riders=existing.rider_count,
                        orders=existing.order_count,
                        events=existing.event_count,
                    ),
                )

            uow.session.add(
                SimulationRunRow(
                    run_id=run.run_id,
                    config_version=run.config_version,
                    config_hash=run.config_hash,
                    content_hash=content_hash,
                    simulation_day=run.simulation_day,
                    seed=run.seed,
                    scale=run.scale,
                    geography_fixture_sha256=run.geography_fixture_sha256,
                    store_count=len(run.stores),
                    rider_count=len(run.riders),
                    order_count=len(run.orders),
                    event_count=len(run.events),
                )
            )
            uow.session.flush()

            if run.stores:
                uow.session.add_all(
                    [
                        StoreRow(
                            id=store.id,
                            simulation_run_id=run.run_id,
                            name=store.name,
                            location=_point_wkt(store.location),
                            opens_at_local=store.opens_at,
                            closes_at_local=store.closes_at,
                            prep_time_s=store.prep_time_s,
                            timezone=store.timezone,
                        )
                        for store in run.stores
                    ]
                )
                uow.session.flush()

            if run.riders:
                uow.session.add_all(
                    [
                        RiderRow(
                            id=rider.id,
                            simulation_run_id=run.run_id,
                            store_id=rider.store_id,
                            vehicle_type=rider.vehicle_type.value,
                            max_orders=rider.capacity.max_orders,
                            max_weight_g=rider.capacity.max_weight_g,
                            shift_start=rider.shift_start.astimezone(UTC),
                            shift_end=rider.shift_end.astimezone(UTC),
                            status=rider.status.value,
                            current_location=_point_wkt(rider.current_location),
                            active_plan_id=rider.active_plan_id,
                        )
                        for rider in run.riders
                    ]
                )
                uow.session.flush()

            if run.orders:
                uow.session.add_all(
                    [
                        OrderRow(
                            id=order.id,
                            simulation_run_id=run.run_id,
                            store_id=order.store_id,
                            customer_location=_point_wkt(order.customer_location),
                            created_at=order.created_at.astimezone(UTC),
                            ready_at=order.ready_at.astimezone(UTC),
                            promised_by=order.promised_by.astimezone(UTC),
                            items=[item.model_dump(mode="json") for item in order.items],
                            weight_g=order.weight_g,
                            status=order.status.value,
                            priority=order.priority,
                        )
                        for order in run.orders
                    ]
                )
                uow.session.flush()

            if run.events:
                orders_by_id = {order.id: order for order in run.orders}
                uow.session.add_all(
                    [
                        EventRow(
                            event_id=event.event_id,
                            simulation_run_id=run.run_id,
                            schema_version=event.schema_version,
                            event_type=event.event_type.value,
                            aggregate_type=event.aggregate_type.value,
                            aggregate_id=event.aggregate_id,
                            aggregate_version=event.aggregate_version,
                            store_id=_derive_event_store_id(event, orders_by_id),
                            occurred_at=event.occurred_at.astimezone(UTC),
                            received_at=event.received_at.astimezone(UTC),
                            idempotency_key=event.idempotency_key,
                            actor_json=event.actor.model_dump(mode="json"),
                            payload=dict(event.payload),
                        )
                        for event in run.events
                    ]
                )
                uow.session.flush()

        return SimulationRunPersistResult(
            run_id=run.run_id,
            status="loaded",
            content_hash=content_hash,
            accepted=AcceptedCounts(
                stores=len(run.stores),
                riders=len(run.riders),
                orders=len(run.orders),
                events=len(run.events),
            ),
        )

    def get_run(self, run_id: UUID) -> ReplayedSimulationRun | None:
        """Load one persisted simulation run and all tagged entities/events by run_id."""
        with self._session_factory() as session:
            run_row = session.get(SimulationRunRow, run_id)
            if run_row is None:
                return None

            store_results = session.execute(
                select(
                    StoreRow,
                    type_coerce(func.ST_X(StoreRow.location), Float),
                    type_coerce(func.ST_Y(StoreRow.location), Float),
                )
                .where(StoreRow.simulation_run_id == run_id)
                .order_by(StoreRow.id)
            ).all()
            stores = tuple(
                Store(
                    id=row.id,
                    name=row.name,
                    location=GeoPoint(latitude=latitude, longitude=longitude),
                    opens_at=row.opens_at_local,
                    closes_at=row.closes_at_local,
                    prep_time_s=row.prep_time_s,
                    timezone=row.timezone,
                )
                for row, longitude, latitude in store_results
            )

            rider_results = session.execute(
                select(
                    RiderRow,
                    type_coerce(func.ST_X(RiderRow.current_location), Float),
                    type_coerce(func.ST_Y(RiderRow.current_location), Float),
                )
                .where(RiderRow.simulation_run_id == run_id)
                .order_by(RiderRow.id)
            ).all()
            riders = tuple(
                Rider(
                    id=row.id,
                    store_id=row.store_id,
                    vehicle_type=VehicleType(row.vehicle_type),
                    capacity=RiderCapacity(
                        max_orders=row.max_orders,
                        max_weight_g=row.max_weight_g,
                    ),
                    shift_start=row.shift_start.astimezone(UTC),
                    shift_end=row.shift_end.astimezone(UTC),
                    status=RiderStatus(row.status),
                    current_location=GeoPoint(latitude=latitude, longitude=longitude),
                    active_plan_id=row.active_plan_id,
                )
                for row, longitude, latitude in rider_results
            )

            order_results = session.execute(
                select(
                    OrderRow,
                    type_coerce(func.ST_X(OrderRow.customer_location), Float),
                    type_coerce(func.ST_Y(OrderRow.customer_location), Float),
                )
                .where(OrderRow.simulation_run_id == run_id)
                .order_by(OrderRow.created_at, OrderRow.id)
            ).all()
            orders = tuple(
                Order(
                    id=row.id,
                    store_id=row.store_id,
                    customer_location=GeoPoint(latitude=latitude, longitude=longitude),
                    created_at=row.created_at.astimezone(UTC),
                    ready_at=row.ready_at.astimezone(UTC),
                    promised_by=row.promised_by.astimezone(UTC),
                    items=tuple(OrderItem.model_validate(item) for item in row.items),
                    weight_g=row.weight_g,
                    status=OrderStatus(row.status),
                    priority=row.priority,
                )
                for row, longitude, latitude in order_results
            )

            event_rows = (
                session.execute(
                    select(EventRow)
                    .where(EventRow.simulation_run_id == run_id)
                    .order_by(EventRow.stream_seq)
                )
                .scalars()
                .all()
            )
            events: list[EventEnvelope] = []
            for event_row in event_rows:
                if event_row.schema_version != 1:
                    raise ValueError(
                        f"Unsupported persisted event schema_version {event_row.schema_version} "
                        f"for event {event_row.event_id}"
                    )
                events.append(
                    EventEnvelope(
                        event_id=event_row.event_id,
                        schema_version=1,
                        event_type=EventType(event_row.event_type),
                        aggregate_type=AggregateType(event_row.aggregate_type),
                        aggregate_id=event_row.aggregate_id,
                        aggregate_version=event_row.aggregate_version,
                        occurred_at=event_row.occurred_at.astimezone(UTC),
                        received_at=event_row.received_at.astimezone(UTC),
                        idempotency_key=event_row.idempotency_key,
                        actor=ActorRef.model_validate(event_row.actor_json),
                        payload=dict(event_row.payload),
                    )
                )

            return ReplayedSimulationRun(
                run_id=run_row.run_id,
                config_version=run_row.config_version,
                config_hash=run_row.config_hash,
                content_hash=run_row.content_hash,
                simulation_day=run_row.simulation_day,
                seed=run_row.seed,
                scale=run_row.scale,
                geography_fixture_sha256=run_row.geography_fixture_sha256,
                store_count=run_row.store_count,
                rider_count=run_row.rider_count,
                order_count=run_row.order_count,
                event_count=run_row.event_count,
                created_at=run_row.created_at.astimezone(UTC),
                stores=stores,
                riders=riders,
                orders=orders,
                events=tuple(events),
            )


__all__ = [
    "AcceptedCounts",
    "ReplayedSimulationRun",
    "SimulationRunConflictError",
    "SimulationRunInput",
    "SimulationRunPersistResult",
    "SimulationRunRepository",
    "compute_simulation_run_content_hash",
]
