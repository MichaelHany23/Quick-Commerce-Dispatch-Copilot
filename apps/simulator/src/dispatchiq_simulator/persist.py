"""Simulator data-quality validation gate and transactional persistence orchestration."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from typing import Any, Literal, Protocol, TypeGuard, runtime_checkable
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, UUID, uuid5
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dispatchiq_core.errors import DispatchIQError, DomainValidationError, OutOfBoundsLocation
from dispatchiq_core.events import (
    AggregateType,
    EventType,
    OrderCreatedPayload,
)
from dispatchiq_core.geo import (
    Bounds,
    validate_capacity,
    validate_coordinates,
    validate_point_in_bounds,
    validate_time_window,
)
from dispatchiq_core.models import (
    ActorRef,
    OrderStatus,
    RiderStatus,
    VehicleType,
)
from dispatchiq_core.time import parse_utc
from dispatchiq_persistence.db import create_database_engine, create_session_factory
from dispatchiq_persistence.simulation_runs import (
    AcceptedCounts,
    SimulationRunInput,
    SimulationRunPersistResult,
    SimulationRunRepository,
)
from pydantic import ValidationError

from dispatchiq_simulator.config import SimulatorConfig
from dispatchiq_simulator.generate import GeneratedScenario

_SHA256_HEX_RE = re.compile(r"[0-9a-f]{64}")
_ALLOWED_SCALES = frozenset({"small", "medium", "large"})


class SimulatorPersistenceConfigError(DispatchIQError):
    """Raised when persistence configuration such as DATABASE_URL is missing or invalid."""

    code = "simulator_persistence_config_error"


@runtime_checkable
class SimulationRunWriter(Protocol):
    """Narrow persistence boundary accepted by simulator validation/loading."""

    def persist_run(self, run: SimulationRunInput) -> SimulationRunPersistResult: ...


@dataclass(frozen=True)
class RejectedRecord:
    """Deterministic validation error describing one invalid record or invariant failure."""

    record_type: str
    record_id: str | None
    code: str
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "record_type": self.record_type,
            "record_id": self.record_id,
            "code": self.code,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class PersistScenarioResult:
    """Machine-readable result of validating and optionally persisting a simulation run."""

    run_id: UUID
    status: Literal["loaded", "already_loaded", "rejected"]
    accepted: AcceptedCounts
    rejected: tuple[RejectedRecord, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": str(self.run_id),
            "status": self.status,
            "accepted": {
                "stores": self.accepted.stores,
                "riders": self.accepted.riders,
                "orders": self.accepted.orders,
                "events": self.accepted.events,
            },
            "rejected": [record.to_dict() for record in self.rejected],
        }


def _is_non_bool_int(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_sha256_hex(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and bool(_SHA256_HEX_RE.fullmatch(value))


def _safe_id(value: object) -> str | None:
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, str) and value:
        return value
    return None


def _expected_run_id(
    config_hash: str,
    day: date,
    seed: int,
    scale: str,
    fixture_sha256: str | None,
) -> UUID:
    identity = f"{config_hash}:{fixture_sha256}:{day.isoformat()}:{seed}:{scale}"
    return uuid5(NAMESPACE_URL, f"dispatchiq-simulation:{identity}")


def _validate_point(
    point: object,
    bounds: Bounds,
    *,
    record_type: str,
    record_id: str | None,
    rejected: list[RejectedRecord],
) -> bool:
    latitude = getattr(point, "latitude", None)
    longitude = getattr(point, "longitude", None)
    if latitude is None or longitude is None:
        rejected.append(
            RejectedRecord(
                record_type=record_type,
                record_id=record_id,
                code="invalid_coordinates",
                reason="Location must define numeric latitude and longitude",
            )
        )
        return False
    try:
        validated = validate_coordinates(latitude=latitude, longitude=longitude)
    except DomainValidationError as exc:
        rejected.append(
            RejectedRecord(
                record_type=record_type,
                record_id=record_id,
                code="invalid_coordinates",
                reason=exc.message,
            )
        )
        return False
    try:
        validate_point_in_bounds(validated, bounds)
    except OutOfBoundsLocation as exc:
        rejected.append(
            RejectedRecord(
                record_type=record_type,
                record_id=record_id,
                code="out_of_bounds_location",
                reason=exc.message,
            )
        )
        return False
    return True


def _validate_utc_datetime(
    value: object,
    *,
    field_name: str,
    record_type: str,
    record_id: str | None,
    rejected: list[RejectedRecord],
) -> datetime | None:
    if not isinstance(value, datetime):
        rejected.append(
            RejectedRecord(
                record_type=record_type,
                record_id=record_id,
                code="invalid_timestamp",
                reason=f"{field_name} must be a timezone-aware datetime",
            )
        )
        return None
    try:
        return parse_utc(value)
    except DomainValidationError as exc:
        rejected.append(
            RejectedRecord(
                record_type=record_type,
                record_id=record_id,
                code="invalid_timestamp",
                reason=f"{field_name}: {exc.message}",
            )
        )
        return None


def _validate_run_metadata(
    scenario: GeneratedScenario,
    config: SimulatorConfig,
    rejected: list[RejectedRecord],
) -> None:
    run_record_id = _safe_id(getattr(scenario, "run_id", None))

    if not _is_non_bool_int(config.config_version) or config.config_version <= 0:
        rejected.append(
            RejectedRecord(
                record_type="run",
                record_id=run_record_id,
                code="invalid_config_version",
                reason="config_version must be a positive integer",
            )
        )
    if not _is_sha256_hex(config.config_hash):
        rejected.append(
            RejectedRecord(
                record_type="run",
                record_id=run_record_id,
                code="invalid_config_hash",
                reason="config.config_hash must be a 64-character lowercase SHA-256 hex digest",
            )
        )
    if not _is_sha256_hex(scenario.config_hash):
        rejected.append(
            RejectedRecord(
                record_type="run",
                record_id=run_record_id,
                code="invalid_config_hash",
                reason="scenario.config_hash must be a 64-character lowercase SHA-256 hex digest",
            )
        )
    elif scenario.config_hash != config.config_hash:
        rejected.append(
            RejectedRecord(
                record_type="run",
                record_id=run_record_id,
                code="config_hash_mismatch",
                reason="scenario.config_hash does not match loaded config.config_hash",
            )
        )

    run_id_valid = isinstance(scenario.run_id, UUID)
    if not run_id_valid:
        rejected.append(
            RejectedRecord(
                record_type="run",
                record_id=run_record_id,
                code="invalid_run_id",
                reason="run_id must be a valid UUID",
            )
        )

    day_valid = isinstance(scenario.day, date) and not isinstance(scenario.day, datetime)
    if not day_valid:
        rejected.append(
            RejectedRecord(
                record_type="run",
                record_id=run_record_id,
                code="invalid_simulation_day",
                reason="simulation day must be a calendar date, not a datetime",
            )
        )

    seed_valid = _is_non_bool_int(scenario.seed) and scenario.seed >= 0
    if not seed_valid:
        rejected.append(
            RejectedRecord(
                record_type="run",
                record_id=run_record_id,
                code="invalid_seed",
                reason="seed must be a non-negative integer",
            )
        )

    scale_valid = (
        isinstance(scenario.scale, str)
        and scenario.scale in _ALLOWED_SCALES
        and scenario.scale in config.scales
    )
    if not scale_valid:
        rejected.append(
            RejectedRecord(
                record_type="run",
                record_id=run_record_id,
                code="invalid_scale",
                reason=(
                    f"scale {scenario.scale!r} must be one of small/medium/large and configured"
                ),
            )
        )

    fixture_hash = scenario.geography_fixture_sha256
    fixture_valid = fixture_hash is None or _is_sha256_hex(fixture_hash)
    if not fixture_valid:
        rejected.append(
            RejectedRecord(
                record_type="run",
                record_id=run_record_id,
                code="invalid_fixture_hash",
                reason="geography_fixture_sha256 must be null or 64-character lowercase hex",
            )
        )

    if (
        run_id_valid
        and day_valid
        and seed_valid
        and scale_valid
        and fixture_valid
        and _is_sha256_hex(config.config_hash)
    ):
        expected_id = _expected_run_id(
            config.config_hash,
            scenario.day,
            scenario.seed,
            scenario.scale,
            fixture_hash,
        )
        if scenario.run_id != expected_id:
            rejected.append(
                RejectedRecord(
                    record_type="run",
                    record_id=run_record_id,
                    code="run_id_mismatch",
                    reason=(
                        f"run_id {scenario.run_id} does not match expected deterministic "
                        f"run_id {expected_id}"
                    ),
                )
            )


def _validate_stores(
    scenario: GeneratedScenario,
    bounds: Bounds,
    rejected: list[RejectedRecord],
) -> set[UUID]:
    store_ids: set[UUID] = set()
    for store in scenario.stores:
        record_id = _safe_id(getattr(store, "id", None))
        if not isinstance(store.id, UUID):
            rejected.append(
                RejectedRecord(
                    record_type="store",
                    record_id=record_id,
                    code="invalid_store_id",
                    reason="store.id must be a valid UUID",
                )
            )
        elif store.id in store_ids:
            rejected.append(
                RejectedRecord(
                    record_type="store",
                    record_id=record_id,
                    code="duplicate_store_id",
                    reason=f"Duplicate store ID {store.id}",
                )
            )
        else:
            store_ids.add(store.id)

        if not isinstance(store.name, str) or not (1 <= len(store.name) <= 160):
            rejected.append(
                RejectedRecord(
                    record_type="store",
                    record_id=record_id,
                    code="invalid_store_name",
                    reason="store.name must be 1-160 characters",
                )
            )

        _validate_point(
            store.location,
            bounds,
            record_type="store",
            record_id=record_id,
            rejected=rejected,
        )

        if (
            not isinstance(store.opens_at, time)
            or not isinstance(store.closes_at, time)
            or store.opens_at == store.closes_at
        ):
            rejected.append(
                RejectedRecord(
                    record_type="store",
                    record_id=record_id,
                    code="invalid_store_hours",
                    reason="store opens_at and closes_at must be distinct time values",
                )
            )

        if not _is_non_bool_int(store.prep_time_s) or store.prep_time_s < 0:
            rejected.append(
                RejectedRecord(
                    record_type="store",
                    record_id=record_id,
                    code="invalid_prep_time",
                    reason="store.prep_time_s must be a non-negative integer",
                )
            )

        if not isinstance(store.timezone, str):
            rejected.append(
                RejectedRecord(
                    record_type="store",
                    record_id=record_id,
                    code="invalid_timezone",
                    reason="store.timezone must be an IANA timezone string",
                )
            )
        else:
            try:
                ZoneInfo(store.timezone)
            except ZoneInfoNotFoundError:
                rejected.append(
                    RejectedRecord(
                        record_type="store",
                        record_id=record_id,
                        code="invalid_timezone",
                        reason=f"Unknown IANA timezone {store.timezone!r}",
                    )
                )

    return store_ids


def _validate_riders(
    scenario: GeneratedScenario,
    store_ids: set[UUID],
    bounds: Bounds,
    rejected: list[RejectedRecord],
) -> None:
    rider_ids: set[UUID] = set()
    for rider in scenario.riders:
        record_id = _safe_id(getattr(rider, "id", None))
        if not isinstance(rider.id, UUID):
            rejected.append(
                RejectedRecord(
                    record_type="rider",
                    record_id=record_id,
                    code="invalid_rider_id",
                    reason="rider.id must be a valid UUID",
                )
            )
        elif rider.id in rider_ids:
            rejected.append(
                RejectedRecord(
                    record_type="rider",
                    record_id=record_id,
                    code="duplicate_rider_id",
                    reason=f"Duplicate rider ID {rider.id}",
                )
            )
        else:
            rider_ids.add(rider.id)

        if not isinstance(rider.store_id, UUID) or rider.store_id not in store_ids:
            rejected.append(
                RejectedRecord(
                    record_type="rider",
                    record_id=record_id,
                    code="unknown_store",
                    reason=f"Rider references unknown store {rider.store_id}",
                )
            )

        if rider.vehicle_type not in set(VehicleType):
            rejected.append(
                RejectedRecord(
                    record_type="rider",
                    record_id=record_id,
                    code="invalid_vehicle_type",
                    reason=f"Unsupported rider vehicle_type {rider.vehicle_type!r}",
                )
            )

        if rider.status not in set(RiderStatus):
            rejected.append(
                RejectedRecord(
                    record_type="rider",
                    record_id=record_id,
                    code="invalid_rider_status",
                    reason=f"Unsupported rider status {rider.status!r}",
                )
            )

        max_orders = getattr(rider.capacity, "max_orders", None)
        max_weight_g = getattr(rider.capacity, "max_weight_g", None)
        if max_orders is None or max_weight_g is None:
            rejected.append(
                RejectedRecord(
                    record_type="rider",
                    record_id=record_id,
                    code="invalid_capacity",
                    reason="Rider capacity must include max_orders and max_weight_g",
                )
            )
        else:
            try:
                validate_capacity(max_orders, max_weight_g)
            except DomainValidationError as exc:
                rejected.append(
                    RejectedRecord(
                        record_type="rider",
                        record_id=record_id,
                        code="invalid_capacity",
                        reason=exc.message,
                    )
                )

        shift_start = _validate_utc_datetime(
            rider.shift_start,
            field_name="shift_start",
            record_type="rider",
            record_id=record_id,
            rejected=rejected,
        )
        shift_end = _validate_utc_datetime(
            rider.shift_end,
            field_name="shift_end",
            record_type="rider",
            record_id=record_id,
            rejected=rejected,
        )
        if shift_start is not None and shift_end is not None and shift_end <= shift_start:
            rejected.append(
                RejectedRecord(
                    record_type="rider",
                    record_id=record_id,
                    code="invalid_shift_window",
                    reason="rider shift_end must be strictly after shift_start",
                )
            )

        _validate_point(
            rider.current_location,
            bounds,
            record_type="rider",
            record_id=record_id,
            rejected=rejected,
        )


def _validate_orders(
    scenario: GeneratedScenario,
    config: SimulatorConfig,
    store_ids: set[UUID],
    bounds: Bounds,
    rejected: list[RejectedRecord],
) -> dict[UUID, Any]:
    orders_by_id: dict[UUID, Any] = {}
    for order in scenario.orders:
        record_id = _safe_id(getattr(order, "id", None))
        if not isinstance(order.id, UUID):
            rejected.append(
                RejectedRecord(
                    record_type="order",
                    record_id=record_id,
                    code="invalid_order_id",
                    reason="order.id must be a valid UUID",
                )
            )
        elif order.id in orders_by_id:
            rejected.append(
                RejectedRecord(
                    record_type="order",
                    record_id=record_id,
                    code="duplicate_order_id",
                    reason=f"Duplicate order ID {order.id}",
                )
            )
        else:
            orders_by_id[order.id] = order

        if not isinstance(order.store_id, UUID) or order.store_id not in store_ids:
            rejected.append(
                RejectedRecord(
                    record_type="order",
                    record_id=record_id,
                    code="unknown_store",
                    reason=f"Order references unknown store {order.store_id}",
                )
            )

        _validate_point(
            order.customer_location,
            bounds,
            record_type="order",
            record_id=record_id,
            rejected=rejected,
        )

        created_at = _validate_utc_datetime(
            order.created_at,
            field_name="created_at",
            record_type="order",
            record_id=record_id,
            rejected=rejected,
        )
        ready_at = _validate_utc_datetime(
            order.ready_at,
            field_name="ready_at",
            record_type="order",
            record_id=record_id,
            rejected=rejected,
        )
        promised_by = _validate_utc_datetime(
            order.promised_by,
            field_name="promised_by",
            record_type="order",
            record_id=record_id,
            rejected=rejected,
        )

        if created_at is not None and ready_at is not None and ready_at < created_at:
            rejected.append(
                RejectedRecord(
                    record_type="order",
                    record_id=record_id,
                    code="ready_before_created",
                    reason="order ready_at cannot precede created_at",
                )
            )
        if created_at is not None and promised_by is not None:
            if ready_at is not None and promised_by < ready_at:
                rejected.append(
                    RejectedRecord(
                        record_type="order",
                        record_id=record_id,
                        code="promise_before_ready",
                        reason="order promised_by cannot precede ready_at",
                    )
                )
            try:
                validate_time_window(created_at, promised_by)
            except DomainValidationError as exc:
                rejected.append(
                    RejectedRecord(
                        record_type="order",
                        record_id=record_id,
                        code="invalid_promise_window",
                        reason=exc.message,
                    )
                )
            else:
                promise_s = (promised_by - created_at).total_seconds()
                if (
                    promise_s < config.promise.window_min_s
                    or promise_s > config.promise.window_max_s
                ):
                    rejected.append(
                        RejectedRecord(
                            record_type="order",
                            record_id=record_id,
                            code="promise_outside_configured_bounds",
                            reason=(
                                f"Promise window {promise_s}s outside configured bounds "
                                f"{config.promise.window_min_s}-{config.promise.window_max_s}s"
                            ),
                        )
                    )

        items_valid = isinstance(order.items, Sequence) and len(order.items) > 0
        if not items_valid:
            rejected.append(
                RejectedRecord(
                    record_type="order",
                    record_id=record_id,
                    code="invalid_items",
                    reason="order.items must contain at least one item",
                )
            )
            items_weight_g = None
        else:
            items_weight_sum = 0
            all_items_numeric_valid = True
            for item_index, item in enumerate(order.items):
                sku = getattr(item, "sku", None)
                name = getattr(item, "name", None)
                quantity = getattr(item, "quantity", None)
                unit_weight_g = getattr(item, "unit_weight_g", None)
                if not isinstance(sku, str) or not (1 <= len(sku) <= 64):
                    rejected.append(
                        RejectedRecord(
                            record_type="order",
                            record_id=record_id,
                            code="invalid_item",
                            reason=f"items[{item_index}].sku must be 1-64 characters",
                        )
                    )
                if not isinstance(name, str) or not (1 <= len(name) <= 160):
                    rejected.append(
                        RejectedRecord(
                            record_type="order",
                            record_id=record_id,
                            code="invalid_item",
                            reason=f"items[{item_index}].name must be 1-160 characters",
                        )
                    )
                if not _is_non_bool_int(quantity) or quantity <= 0:
                    all_items_numeric_valid = False
                    rejected.append(
                        RejectedRecord(
                            record_type="order",
                            record_id=record_id,
                            code="invalid_item_quantity",
                            reason=f"items[{item_index}].quantity must be a positive integer",
                        )
                    )
                if not _is_non_bool_int(unit_weight_g) or unit_weight_g <= 0:
                    all_items_numeric_valid = False
                    rejected.append(
                        RejectedRecord(
                            record_type="order",
                            record_id=record_id,
                            code="invalid_item_weight",
                            reason=f"items[{item_index}].unit_weight_g must be a positive integer",
                        )
                    )
                if (
                    _is_non_bool_int(quantity)
                    and quantity > 0
                    and _is_non_bool_int(unit_weight_g)
                    and unit_weight_g > 0
                ):
                    items_weight_sum += quantity * unit_weight_g
            items_weight_g = items_weight_sum if all_items_numeric_valid else None

        if not _is_non_bool_int(order.weight_g) or order.weight_g <= 0:
            rejected.append(
                RejectedRecord(
                    record_type="order",
                    record_id=record_id,
                    code="invalid_weight",
                    reason="order.weight_g must be a positive integer",
                )
            )
        elif items_weight_g is not None and order.weight_g < items_weight_g:
            rejected.append(
                RejectedRecord(
                    record_type="order",
                    record_id=record_id,
                    code="weight_below_items_sum",
                    reason=(
                        f"order.weight_g ({order.weight_g}) is less than item total "
                        f"({items_weight_g})"
                    ),
                )
            )

        if order.status not in set(OrderStatus):
            rejected.append(
                RejectedRecord(
                    record_type="order",
                    record_id=record_id,
                    code="invalid_order_status",
                    reason=f"Unsupported order status {order.status!r}",
                )
            )

        if not _is_non_bool_int(order.priority) or order.priority <= 0:
            rejected.append(
                RejectedRecord(
                    record_type="order",
                    record_id=record_id,
                    code="invalid_priority",
                    reason="order.priority must be a positive integer",
                )
            )

    return orders_by_id


def _validate_events(
    scenario: GeneratedScenario,
    store_ids: set[UUID],
    orders_by_id: dict[UUID, Any],
    rejected: list[RejectedRecord],
) -> None:
    seen_event_ids: set[UUID] = set()
    seen_idempotency_keys: set[str] = set()
    events_per_order: dict[UUID, int] = {}

    for event in scenario.events:
        record_id = _safe_id(getattr(event, "event_id", None))
        if not isinstance(event.event_id, UUID):
            rejected.append(
                RejectedRecord(
                    record_type="event",
                    record_id=record_id,
                    code="invalid_event_id",
                    reason="event.event_id must be a valid UUID",
                )
            )
        elif event.event_id in seen_event_ids:
            rejected.append(
                RejectedRecord(
                    record_type="event",
                    record_id=record_id,
                    code="duplicate_event_id",
                    reason=f"Duplicate event ID {event.event_id}",
                )
            )
        else:
            seen_event_ids.add(event.event_id)

        if not isinstance(event.idempotency_key, str) or not (
            1 <= len(event.idempotency_key) <= 256
        ):
            rejected.append(
                RejectedRecord(
                    record_type="event",
                    record_id=record_id,
                    code="invalid_idempotency_key",
                    reason="event.idempotency_key must be 1-256 characters",
                )
            )
        elif event.idempotency_key in seen_idempotency_keys:
            rejected.append(
                RejectedRecord(
                    record_type="event",
                    record_id=record_id,
                    code="duplicate_idempotency_key",
                    reason=f"Duplicate event idempotency_key {event.idempotency_key!r}",
                )
            )
        else:
            seen_idempotency_keys.add(event.idempotency_key)

        if event.schema_version != 1:
            rejected.append(
                RejectedRecord(
                    record_type="event",
                    record_id=record_id,
                    code="invalid_schema_version",
                    reason=f"Unsupported event schema_version {event.schema_version!r}",
                )
            )

        if event.event_type != EventType.ORDER_CREATED:
            rejected.append(
                RejectedRecord(
                    record_type="event",
                    record_id=record_id,
                    code="unexpected_event_type",
                    reason=f"Simulator run expects order.created events, got {event.event_type!r}",
                )
            )

        if event.aggregate_type != AggregateType.ORDER:
            rejected.append(
                RejectedRecord(
                    record_type="event",
                    record_id=record_id,
                    code="invalid_aggregate_type",
                    reason=(
                        "order.created requires aggregate_type 'order', "
                        f"got {event.aggregate_type!r}"
                    ),
                )
            )

        if event.aggregate_version != 1:
            rejected.append(
                RejectedRecord(
                    record_type="event",
                    record_id=record_id,
                    code="invalid_aggregate_version",
                    reason=(
                        "order.created requires aggregate_version 1, "
                        f"got {event.aggregate_version!r}"
                    ),
                )
            )

        occurred_at = _validate_utc_datetime(
            event.occurred_at,
            field_name="occurred_at",
            record_type="event",
            record_id=record_id,
            rejected=rejected,
        )
        _validate_utc_datetime(
            event.received_at,
            field_name="received_at",
            record_type="event",
            record_id=record_id,
            rejected=rejected,
        )

        try:
            ActorRef.model_validate(event.actor)
        except ValidationError as exc:
            rejected.append(
                RejectedRecord(
                    record_type="event",
                    record_id=record_id,
                    code="invalid_actor",
                    reason=f"Invalid event actor: {exc.errors()[0]['msg']}",
                )
            )

        try:
            payload = OrderCreatedPayload.model_validate(event.payload)
        except ValidationError as exc:
            rejected.append(
                RejectedRecord(
                    record_type="event",
                    record_id=record_id,
                    code="invalid_event_payload",
                    reason=f"Invalid order.created payload: {exc.errors()[0]['msg']}",
                )
            )
            continue

        if not isinstance(event.aggregate_id, UUID) or payload.order_id != event.aggregate_id:
            rejected.append(
                RejectedRecord(
                    record_type="event",
                    record_id=record_id,
                    code="payload_order_mismatch",
                    reason=(
                        f"Payload order_id {payload.order_id} does not match aggregate_id "
                        f"{event.aggregate_id}"
                    ),
                )
            )

        if payload.store_id not in store_ids:
            rejected.append(
                RejectedRecord(
                    record_type="event",
                    record_id=record_id,
                    code="unknown_store",
                    reason=f"Event payload references unknown store {payload.store_id}",
                )
            )

        if not isinstance(event.aggregate_id, UUID) or event.aggregate_id not in orders_by_id:
            rejected.append(
                RejectedRecord(
                    record_type="event",
                    record_id=record_id,
                    code="unknown_order",
                    reason=f"Event references unknown order {event.aggregate_id}",
                )
            )
            continue

        order = orders_by_id[event.aggregate_id]
        events_per_order[order.id] = events_per_order.get(order.id, 0) + 1
        if events_per_order[order.id] > 1:
            rejected.append(
                RejectedRecord(
                    record_type="event",
                    record_id=record_id,
                    code="duplicate_order_event",
                    reason=f"Multiple order.created events target order {order.id}",
                )
            )

        if payload.store_id != order.store_id:
            rejected.append(
                RejectedRecord(
                    record_type="event",
                    record_id=record_id,
                    code="payload_store_mismatch",
                    reason=(
                        f"Event payload store_id {payload.store_id} does not match order "
                        f"store_id {order.store_id}"
                    ),
                )
            )

        if isinstance(scenario.run_id, UUID):
            expected_event_id = uuid5(scenario.run_id, f"event:order.created:{order.id}")
            if event.event_id != expected_event_id:
                rejected.append(
                    RejectedRecord(
                        record_type="event",
                        record_id=record_id,
                        code="unstable_event_id",
                        reason=(
                            f"Event ID {event.event_id} does not match deterministic ID "
                            f"{expected_event_id}"
                        ),
                    )
                )
            expected_key = f"sim:{scenario.run_id}:order.created:{order.id}"
            if event.idempotency_key != expected_key:
                rejected.append(
                    RejectedRecord(
                        record_type="event",
                        record_id=record_id,
                        code="invalid_idempotency_key",
                        reason=(
                            f"Idempotency key {event.idempotency_key!r} does not match "
                            f"expected {expected_key!r}"
                        ),
                    )
                )

        if not _payload_matches_order(payload, order, occurred_at):
            rejected.append(
                RejectedRecord(
                    record_type="event",
                    record_id=record_id,
                    code="event_order_mismatch",
                    reason=f"Event payload or occurred_at differs from order {order.id}",
                )
            )

    for order_id in orders_by_id:
        if order_id not in events_per_order:
            rejected.append(
                RejectedRecord(
                    record_type="order",
                    record_id=str(order_id),
                    code="missing_order_event",
                    reason=f"Order {order_id} has no matching order.created event",
                )
            )


def _payload_matches_order(
    payload: OrderCreatedPayload,
    order: Any,
    occurred_at: datetime | None,
) -> bool:
    order_created_at = (
        order.created_at.astimezone(UTC)
        if isinstance(order.created_at, datetime) and order.created_at.tzinfo is not None
        else None
    )
    order_ready_at = (
        order.ready_at.astimezone(UTC)
        if isinstance(order.ready_at, datetime) and order.ready_at.tzinfo is not None
        else None
    )
    order_promised_by = (
        order.promised_by.astimezone(UTC)
        if isinstance(order.promised_by, datetime) and order.promised_by.tzinfo is not None
        else None
    )
    return (
        payload.customer_location == order.customer_location
        and payload.created_at == order_created_at
        and payload.ready_at == order_ready_at
        and payload.promised_by == order_promised_by
        and payload.items == order.items
        and payload.weight_g == order.weight_g
        and payload.priority == order.priority
        and occurred_at == order_created_at
    )


def validate_scenario(
    scenario: GeneratedScenario,
    config: SimulatorConfig,
) -> tuple[RejectedRecord, ...]:
    """Validate an entire GeneratedScenario before invoking the persistence writer."""
    rejected: list[RejectedRecord] = []
    _validate_run_metadata(scenario, config, rejected)
    bounds = config.geography.bounds.to_core_bounds()
    store_ids = _validate_stores(scenario, bounds, rejected)
    _validate_riders(scenario, store_ids, bounds, rejected)
    orders_by_id = _validate_orders(scenario, config, store_ids, bounds, rejected)
    _validate_events(scenario, store_ids, orders_by_id, rejected)
    return tuple(rejected)


def persist_scenario(
    scenario: GeneratedScenario,
    config: SimulatorConfig,
    *,
    writer: SimulationRunWriter,
) -> PersistScenarioResult:
    """Validate a generated scenario atomically and persist it only if zero records fail."""
    rejected = validate_scenario(scenario, config)
    if rejected:
        return PersistScenarioResult(
            run_id=scenario.run_id,
            status="rejected",
            accepted=AcceptedCounts(stores=0, riders=0, orders=0, events=0),
            rejected=rejected,
        )

    run_input = SimulationRunInput(
        run_id=scenario.run_id,
        config_version=config.config_version,
        config_hash=scenario.config_hash,
        simulation_day=scenario.day,
        seed=scenario.seed,
        scale=scenario.scale,
        geography_fixture_sha256=scenario.geography_fixture_sha256,
        stores=scenario.stores,
        riders=scenario.riders,
        orders=scenario.orders,
        events=scenario.events,
    )
    persisted = writer.persist_run(run_input)
    return PersistScenarioResult(
        run_id=persisted.run_id,
        status=persisted.status,
        accepted=persisted.accepted,
        rejected=(),
    )


def database_url_from_env(environ: Mapping[str, str] | None = None) -> str:
    """Read and validate DATABASE_URL using the project convention (no default URL)."""
    values = os.environ if environ is None else environ
    raw_value = values.get("DATABASE_URL", "").strip()
    if not raw_value:
        raise SimulatorPersistenceConfigError(
            "DATABASE_URL must be set to a PostgreSQL connection URL for --mode load"
        )
    try:
        parsed = urlsplit(raw_value)
    except ValueError as exc:
        raise SimulatorPersistenceConfigError(
            "DATABASE_URL must be a valid PostgreSQL URL with a host and database name"
        ) from exc
    if (
        parsed.scheme not in {"postgresql", "postgresql+psycopg"}
        or not parsed.hostname
        or not parsed.path.strip("/")
    ):
        raise SimulatorPersistenceConfigError(
            "DATABASE_URL must be a PostgreSQL URL with a host and database name"
        )
    return raw_value


def persist_scenario_to_database(
    scenario: GeneratedScenario,
    config: SimulatorConfig,
    *,
    database_url: str,
) -> PersistScenarioResult:
    """Validate and persist a generated scenario to the configured PostgreSQL database."""
    engine = create_database_engine(database_url)
    try:
        repository = SimulationRunRepository(create_session_factory(engine))
        return persist_scenario(scenario, config, writer=repository)
    finally:
        engine.dispose()


__all__ = [
    "PersistScenarioResult",
    "RejectedRecord",
    "SimulationRunWriter",
    "SimulatorPersistenceConfigError",
    "database_url_from_env",
    "persist_scenario",
    "persist_scenario_to_database",
    "validate_scenario",
]
