"""Pure application port protocols for persistence, clock, routing, and worker execution."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from types import TracebackType
from typing import Any, Protocol, runtime_checkable
from uuid import UUID

from dispatchiq_core.events import EventEnvelope
from dispatchiq_core.models import (
    DomainModel,
    Forecast,
    GeoPoint,
    Order,
    OrderStatus,
    Plan,
    PlanStatus,
    Rider,
    RiderCapacity,
    RiderStatus,
    Store,
    StrictNonNegativeInt,
    StrictPositiveInt,
    TriggerType,
    UTCDatetime,
)


class TravelTimeMatrixResult(DomainModel):
    """Bounded integer-seconds travel-time matrix with provenance metadata."""

    matrix_s: tuple[tuple[StrictNonNegativeInt | None, ...], ...]
    source_name: str
    source_version: str


class JobRecord(DomainModel):
    """Typed asynchronous worker job view."""

    id: UUID
    job_type: str
    store_id: UUID
    status: PlanStatus
    idempotency_key: str
    expected_plan_version: StrictNonNegativeInt | None = None
    result_plan_id: UUID | None = None
    error_code: str | None = None
    error_detail: str | None = None
    attempts: StrictNonNegativeInt = 0
    created_at: UTCDatetime
    updated_at: UTCDatetime


@runtime_checkable
class Clock(Protocol):
    """Abstraction over wall-clock UTC time for deterministic testing and replay."""

    def now_utc(self) -> datetime: ...


@runtime_checkable
class TravelTimeProvider(Protocol):
    """Port for OSRM or precomputed H3/road travel-time matrix adapters."""

    def compute_matrix(
        self,
        locations: Sequence[GeoPoint],
    ) -> TravelTimeMatrixResult: ...


@runtime_checkable
class OrderRepository(Protocol):
    """Persistence port for order projections."""

    def get(self, order_id: UUID) -> Order | None: ...

    def list_orders(
        self,
        *,
        store_id: UUID | None = None,
        status: OrderStatus | None = None,
        limit: int = 50,
        cursor: str | None = None,
    ) -> tuple[list[Order], str | None]: ...

    def upsert(self, order: Order) -> None: ...


@runtime_checkable
class RiderRepository(Protocol):
    """Persistence port for rider projections and dark stores."""

    def get_store(self, store_id: UUID) -> Store | None: ...

    def get(self, rider_id: UUID) -> Rider | None: ...

    def list_riders(
        self,
        *,
        store_id: UUID | None = None,
        status: RiderStatus | None = None,
        limit: int = 50,
        cursor: str | None = None,
    ) -> tuple[list[Rider], str | None]: ...

    def update_status(self, rider_id: UUID, status: RiderStatus) -> Rider: ...

    def update_capacity(self, rider_id: UUID, capacity: RiderCapacity) -> Rider: ...


@runtime_checkable
class PlanRepository(Protocol):
    """Persistence port for immutable versioned dispatch plans."""

    def get_current(self, store_id: UUID | None = None) -> Plan | None: ...

    def get_by_version(self, store_id: UUID, version: StrictPositiveInt) -> Plan | None: ...

    def publish_next(self, plan: Plan, *, expected_version: StrictNonNegativeInt) -> Plan: ...


@runtime_checkable
class EventRepository(Protocol):
    """Append-only event log port."""

    def append(self, event: EventEnvelope) -> tuple[int, bool]:
        """Persist event idempotently; returns (stream_seq, inserted_new)."""
        ...

    def replay_since(
        self,
        *,
        after_seq: int,
        store_id: UUID | None = None,
        limit: int = 500,
    ) -> list[tuple[int, EventEnvelope]]: ...

    def latest_seq(self, *, store_id: UUID | None = None) -> int: ...


@runtime_checkable
class JobRepository(Protocol):
    """Postgres-backed asynchronous job queue port."""

    def enqueue_replan(
        self,
        *,
        store_id: UUID,
        trigger: TriggerType,
        idempotency_key: str,
        expected_plan_version: StrictNonNegativeInt | None,
    ) -> tuple[JobRecord, bool]: ...

    def get(self, job_id: UUID) -> JobRecord | None: ...

    def claim_next(self, *, worker_id: str, lease_seconds: int) -> JobRecord | None: ...

    def heartbeat(self, *, job_id: UUID, worker_id: str, lease_seconds: int) -> bool: ...

    def complete(
        self,
        *,
        job_id: UUID,
        worker_id: str,
        status: PlanStatus,
        result_plan_id: UUID | None = None,
        error_code: str | None = None,
        error_detail: str | None = None,
    ) -> JobRecord: ...


@runtime_checkable
class AuditRepository(Protocol):
    """Append-only audit trail port."""

    def record(
        self,
        *,
        actor_id: str,
        actor_role: str,
        store_id: UUID | None,
        action: str,
        resource_type: str,
        resource_id: str,
        before_ref: dict[str, Any] | None,
        after_ref: dict[str, Any] | None,
        correlation_id: str,
    ) -> UUID: ...


@runtime_checkable
class ForecastRepository(Protocol):
    """Forecast persistence port."""

    def upsert_batch(self, forecasts: Sequence[Forecast]) -> int: ...

    def query_window(
        self,
        *,
        zone_id: str | None,
        start_utc: datetime,
        end_utc: datetime,
    ) -> list[Forecast]: ...


@runtime_checkable
class ScenarioRepository(Protocol):
    """Isolated what-if scenario persistence port."""

    def save_result(
        self,
        *,
        scenario_id: UUID,
        store_id: UUID,
        base_plan_version: StrictPositiveInt,
        parameters: dict[str, Any],
        result: dict[str, Any],
    ) -> None: ...


@runtime_checkable
class UnitOfWork(Protocol):
    """Transactional unit of work boundary shared by application services."""

    orders: OrderRepository
    riders: RiderRepository
    plans: PlanRepository
    events: EventRepository
    jobs: JobRepository
    audit: AuditRepository
    forecasts: ForecastRepository
    scenarios: ScenarioRepository

    def __enter__(self) -> UnitOfWork: ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None: ...

    def commit(self) -> None: ...

    def rollback(self) -> None: ...
