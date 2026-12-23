"""Application services for T10 rider/order operations, isolated scenarios, audit, and settings."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from types import TracebackType
from typing import Any, Literal, Protocol
from uuid import UUID, uuid4

from dispatchiq_core.errors import (
    CapacityExceeded,
    DomainValidationError,
    IdempotencyConflict,
    StaleVersion,
    UnknownEntity,
)
from dispatchiq_core.events import (
    AggregateType,
    EventEnvelope,
    EventType,
    OrderPriorityChangedPayload,
    RiderCapacityChangedPayload,
    RiderStatusChangedPayload,
)
from dispatchiq_core.models import (
    ActorRef,
    ActorType,
    Order,
    OrderStatus,
    PlanStatus,
    Principal,
    Rider,
    RiderCapacity,
    RiderStatus,
    UserRole,
)
from dispatchiq_core.ports import Clock, OrderRepository, PlanRepository
from dispatchiq_persistence.repositories.audit import AuditRecord

from dispatchiq_api.auth import highest_role, require_store_access
from dispatchiq_api.schemas import (
    ApiModel,
    OrderPriorityPatchRequest,
    OrderResponse,
    RiderAvailabilityRequest,
    RiderCapacityPatchRequest,
    RiderListResponse,
    RiderResponse,
)


class OperationsRiderRepository(Protocol):
    """Persistence contract for rider queries and mutations."""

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


class AuditRepositoryPort(Protocol):
    """Append-only audit log port."""

    def append(self, record: AuditRecord) -> AuditRecord: ...

    def list_entries(
        self,
        *,
        store_id: UUID | None = None,
        actor_id: str | None = None,
        action: str | None = None,
        limit: int = 50,
    ) -> list[AuditRecord]: ...


class OperationsEventRepository(Protocol):
    """Event store contract needed by operational mutations."""

    def append(self, event: EventEnvelope) -> Any: ...

    def get_by_idempotency_key(self, idempotency_key: str) -> EventEnvelope | None: ...


class OperationsUnitOfWork(Protocol):
    """Transactional boundary for operational mutations and audit reads."""

    @property
    def orders(self) -> OrderRepository: ...

    @property
    def riders(self) -> OperationsRiderRepository: ...

    @property
    def plans(self) -> PlanRepository: ...

    @property
    def events(self) -> OperationsEventRepository: ...

    @property
    def audit(self) -> AuditRepositoryPort: ...

    def __enter__(self) -> OperationsUnitOfWork: ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None: ...


OperationsUnitOfWorkFactory = Callable[[], OperationsUnitOfWork]


class AuditEntryDTO(ApiModel):
    """Safe API representation of one append-only audit log record."""

    id: UUID
    occurred_at: datetime
    actor_id: str
    actor_role: str
    store_id: UUID | None = None
    action: str
    resource_type: str
    resource_id: str
    correlation_id: str
    before_ref: dict[str, Any] | None = None
    after_ref: dict[str, Any] | None = None

    @classmethod
    def from_record(cls, record: AuditRecord) -> AuditEntryDTO:
        return cls(
            id=record.id,
            occurred_at=record.occurred_at,
            actor_id=record.actor_id,
            actor_role=record.actor_role,
            store_id=record.store_id,
            action=record.action,
            resource_type=record.resource_type,
            resource_id=record.resource_id,
            correlation_id=record.correlation_id,
            before_ref=record.before_ref,
            after_ref=record.after_ref,
        )


class AuditListResponse(ApiModel):
    """Role-filtered audit log entries."""

    items: list[AuditEntryDTO]


class ScenarioRunRequest(ApiModel):
    """Request body for POST /api/v1/scenarios/run (isolated, never mutates live state)."""

    name: str
    store_id: UUID
    base_plan_version: int
    demand_multiplier: float = 1.0
    unavailable_rider_ids: list[UUID] = []
    solver_mode: Literal["greedy_only", "ortools_with_fallback"] = "ortools_with_fallback"


class ScenarioComparisonDTO(ApiModel):
    """Isolated scenario comparison metrics against its base plan."""

    base_plan_version: int
    base_assigned_orders: int
    scenario_assigned_orders: int
    base_unassigned_orders: int
    scenario_unassigned_orders: int
    projected_late_orders_delta: int
    isolated_from_live_state: bool = True


class ScenarioDetailResponse(ApiModel):
    """Isolated scenario result."""

    scenario_id: UUID
    name: str
    store_id: UUID
    status: PlanStatus
    created_at: datetime
    created_by: str
    demand_multiplier: float
    unavailable_rider_ids: list[UUID]
    solver_mode: str
    comparison: ScenarioComparisonDTO


class ScenarioListResponse(ApiModel):
    """Saved isolated scenario summaries."""

    items: list[ScenarioDetailResponse]


class AdminSettingsDTO(ApiModel):
    """Validated runtime operational settings."""

    config_version: int
    solver_time_limit_ms: int
    lateness_weight: int
    travel_time_weight: int
    unassigned_penalty: int
    stability_penalty: int
    solver_mode: Literal["greedy_only", "ortools_with_fallback", "ortools_only"]
    enable_heuristic_fallback: bool
    updated_at: datetime
    updated_by: str


class AdminSettingsPatchRequest(ApiModel):
    """Allowlisted PATCH body for /api/v1/admin/settings."""

    solver_time_limit_ms: int | None = None
    lateness_weight: int | None = None
    travel_time_weight: int | None = None
    unassigned_penalty: int | None = None
    stability_penalty: int | None = None
    solver_mode: Literal["greedy_only", "ortools_with_fallback", "ortools_only"] | None = None
    enable_heuristic_fallback: bool | None = None


def _require_idempotency_key(idempotency_key: str | None) -> str:
    if idempotency_key is None or not idempotency_key.strip():
        raise DomainValidationError(
            "Idempotency-Key header is required for operational mutations",
            details={
                "errors": [
                    {
                        "field": "Idempotency-Key",
                        "message": "Idempotency-Key header is required",
                        "code": "missing_idempotency_key",
                    }
                ]
            },
        )
    return idempotency_key.strip()


def _check_expected_plan_version(
    uow: OperationsUnitOfWork,
    *,
    store_id: UUID,
    expected_plan_version: int,
) -> int:
    current = uow.plans.get_current(store_id)
    current_version = current.version if current is not None else 0
    if expected_plan_version != current_version:
        raise StaleVersion(
            f"Expected plan version {expected_plan_version}, but current plan version "
            f"is {current_version}.",
            details={
                "store_id": str(store_id),
                "expected_plan_version": expected_plan_version,
                "current_plan_version": current_version,
            },
        )
    return current_version


def _picked_up_load_for_rider(
    uow: OperationsUnitOfWork,
    *,
    store_id: UUID,
    rider_id: UUID,
) -> tuple[int, int]:
    """Return (picked_up_orders_count, picked_up_weight_g) currently carried by ``rider_id``."""
    current_plan = uow.plans.get_current(store_id)
    if current_plan is None:
        return (0, 0)
    orders_count = 0
    weight_g = 0
    for assignment in current_plan.assignments:
        if assignment.rider_id != rider_id:
            continue
        order = uow.orders.get(assignment.order_id)
        if order is not None and order.status is OrderStatus.PICKED_UP:
            orders_count += 1
            weight_g += order.weight_g
    return (orders_count, weight_g)


class OperationsService:
    """Executes RBAC-checked, idempotent, versioned operational mutations with audit logging."""

    def __init__(
        self,
        *,
        unit_of_work_factory: OperationsUnitOfWorkFactory,
        clock: Clock,
    ) -> None:
        self._uow_factory = unit_of_work_factory
        self._clock = clock

    def list_riders(
        self,
        *,
        principal: Principal,
        store_id: UUID | None = None,
        status: RiderStatus | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> RiderListResponse:
        require_store_access(principal, store_id)
        with self._uow_factory() as uow:
            riders, next_cursor = uow.riders.list_riders(
                store_id=store_id,
                status=status,
                limit=limit,
                cursor=cursor,
            )
            if UserRole.ADMIN not in principal.roles and principal.store_ids is not None:
                riders = [r for r in riders if r.store_id in principal.store_ids]
            return RiderListResponse(
                items=[RiderResponse.from_domain(r) for r in riders],
                next_cursor=next_cursor,
            )

    def update_rider_availability(
        self,
        *,
        rider_id: UUID,
        request: RiderAvailabilityRequest,
        principal: Principal,
        idempotency_key: str | None,
        correlation_id: str,
    ) -> RiderResponse:
        key = _require_idempotency_key(idempotency_key)
        scoped_key = f"rider.status_changed:{rider_id}:{key}"
        now = self._clock.now_utc().astimezone(UTC)

        with self._uow_factory() as uow:
            rider = uow.riders.get(rider_id)
            if rider is None:
                raise UnknownEntity(
                    f"Rider {rider_id} was not found",
                    code="rider_not_found",
                    details={"rider_id": str(rider_id)},
                )
            require_store_access(principal, rider.store_id)

            existing_event = uow.events.get_by_idempotency_key(scoped_key)
            if existing_event is not None:
                parsed = existing_event.parse_payload()
                if (
                    isinstance(parsed, RiderStatusChangedPayload)
                    and parsed.new_status == request.status
                    and parsed.expected_plan_version == request.expected_plan_version
                ):
                    return RiderResponse.from_domain(rider)
                raise IdempotencyConflict(
                    "Idempotency-Key was already used with a different rider availability payload",
                    details={"rider_id": str(rider_id)},
                )

            _check_expected_plan_version(
                uow,
                store_id=rider.store_id,
                expected_plan_version=request.expected_plan_version,
            )
            previous_status = rider.status
            updated = uow.riders.update_status(rider_id, request.status)
            payload = RiderStatusChangedPayload(
                rider_id=rider.id,
                store_id=rider.store_id,
                previous_status=previous_status,
                new_status=request.status,
                expected_plan_version=request.expected_plan_version,
                unavailable_until=request.unavailable_until,
                reason=request.reason,
            )
            uow.events.append(
                EventEnvelope(
                    event_id=uuid4(),
                    event_type=EventType.RIDER_STATUS_CHANGED,
                    aggregate_type=AggregateType.RIDER,
                    aggregate_id=rider.id,
                    occurred_at=now,
                    received_at=now,
                    idempotency_key=scoped_key,
                    actor=ActorRef(type=ActorType.USER, id=principal.actor_id),
                    payload=payload.model_dump(mode="json"),
                )
            )
            uow.audit.append(
                AuditRecord(
                    id=uuid4(),
                    occurred_at=now,
                    actor_id=principal.actor_id,
                    actor_role=highest_role(principal).value,
                    store_id=rider.store_id,
                    action="rider.availability_updated",
                    resource_type="rider",
                    resource_id=str(rider.id),
                    correlation_id=correlation_id,
                    before_ref={"status": previous_status.value},
                    after_ref={"status": updated.status.value, "reason": request.reason},
                )
            )
            return RiderResponse.from_domain(updated)

    def update_rider_capacity(
        self,
        *,
        rider_id: UUID,
        request: RiderCapacityPatchRequest,
        principal: Principal,
        idempotency_key: str | None,
        correlation_id: str,
    ) -> RiderResponse:
        key = _require_idempotency_key(idempotency_key)
        scoped_key = f"rider.capacity_changed:{rider_id}:{key}"
        now = self._clock.now_utc().astimezone(UTC)
        target_capacity = request.capacity.to_domain()

        with self._uow_factory() as uow:
            rider = uow.riders.get(rider_id)
            if rider is None:
                raise UnknownEntity(
                    f"Rider {rider_id} was not found",
                    code="rider_not_found",
                    details={"rider_id": str(rider_id)},
                )
            require_store_access(principal, rider.store_id)

            existing_event = uow.events.get_by_idempotency_key(scoped_key)
            if existing_event is not None:
                parsed = existing_event.parse_payload()
                if (
                    isinstance(parsed, RiderCapacityChangedPayload)
                    and parsed.new_capacity == target_capacity
                    and parsed.expected_plan_version == request.expected_plan_version
                ):
                    return RiderResponse.from_domain(rider)
                raise IdempotencyConflict(
                    "Idempotency-Key was already used with a different rider capacity payload",
                    details={"rider_id": str(rider_id)},
                )

            _check_expected_plan_version(
                uow,
                store_id=rider.store_id,
                expected_plan_version=request.expected_plan_version,
            )

            picked_orders, picked_weight_g = _picked_up_load_for_rider(
                uow,
                store_id=rider.store_id,
                rider_id=rider.id,
            )
            if (
                target_capacity.max_orders < picked_orders
                or target_capacity.max_weight_g < picked_weight_g
            ):
                raise CapacityExceeded(
                    "New rider capacity cannot be below currently picked-up load",
                    details={
                        "rider_id": str(rider.id),
                        "picked_up_orders": picked_orders,
                        "picked_up_weight_g": picked_weight_g,
                        "requested_max_orders": target_capacity.max_orders,
                        "requested_max_weight_g": target_capacity.max_weight_g,
                    },
                )

            previous_capacity = rider.capacity
            updated = uow.riders.update_capacity(rider_id, target_capacity)
            payload = RiderCapacityChangedPayload(
                rider_id=rider.id,
                store_id=rider.store_id,
                previous_capacity=previous_capacity,
                new_capacity=target_capacity,
                expected_plan_version=request.expected_plan_version,
            )
            uow.events.append(
                EventEnvelope(
                    event_id=uuid4(),
                    event_type=EventType.RIDER_CAPACITY_CHANGED,
                    aggregate_type=AggregateType.RIDER,
                    aggregate_id=rider.id,
                    occurred_at=now,
                    received_at=now,
                    idempotency_key=scoped_key,
                    actor=ActorRef(type=ActorType.USER, id=principal.actor_id),
                    payload=payload.model_dump(mode="json"),
                )
            )
            uow.audit.append(
                AuditRecord(
                    id=uuid4(),
                    occurred_at=now,
                    actor_id=principal.actor_id,
                    actor_role=highest_role(principal).value,
                    store_id=rider.store_id,
                    action="rider.capacity_updated",
                    resource_type="rider",
                    resource_id=str(rider.id),
                    correlation_id=correlation_id,
                    before_ref=previous_capacity.model_dump(mode="json"),
                    after_ref=target_capacity.model_dump(mode="json"),
                )
            )
            return RiderResponse.from_domain(updated)

    def update_order_priority(
        self,
        *,
        order_id: UUID,
        request: OrderPriorityPatchRequest,
        principal: Principal,
        idempotency_key: str | None,
        correlation_id: str,
    ) -> OrderResponse:
        key = _require_idempotency_key(idempotency_key)
        scoped_key = f"order.priority_changed:{order_id}:{key}"
        now = self._clock.now_utc().astimezone(UTC)

        with self._uow_factory() as uow:
            order = uow.orders.get(order_id)
            if order is None:
                raise UnknownEntity(
                    f"Order {order_id} was not found",
                    code="order_not_found",
                    details={"order_id": str(order_id)},
                )
            require_store_access(principal, order.store_id)

            existing_event = uow.events.get_by_idempotency_key(scoped_key)
            if existing_event is not None:
                parsed = existing_event.parse_payload()
                if (
                    isinstance(parsed, OrderPriorityChangedPayload)
                    and parsed.new_priority == request.priority
                    and parsed.expected_plan_version == request.expected_plan_version
                ):
                    return OrderResponse.from_domain(order)
                raise IdempotencyConflict(
                    "Idempotency-Key was already used with a different order priority payload",
                    details={"order_id": str(order_id)},
                )

            _check_expected_plan_version(
                uow,
                store_id=order.store_id,
                expected_plan_version=request.expected_plan_version,
            )

            previous_priority = order.priority
            updated_order: Order = order.model_copy(update={"priority": request.priority})
            uow.orders.upsert(updated_order)
            payload = OrderPriorityChangedPayload(
                order_id=order.id,
                previous_priority=previous_priority,
                new_priority=request.priority,
                expected_plan_version=request.expected_plan_version,
            )
            uow.events.append(
                EventEnvelope(
                    event_id=uuid4(),
                    event_type=EventType.ORDER_PRIORITY_CHANGED,
                    aggregate_type=AggregateType.ORDER,
                    aggregate_id=order.id,
                    occurred_at=now,
                    received_at=now,
                    idempotency_key=scoped_key,
                    actor=ActorRef(type=ActorType.USER, id=principal.actor_id),
                    payload=payload.model_dump(mode="json"),
                )
            )
            uow.audit.append(
                AuditRecord(
                    id=uuid4(),
                    occurred_at=now,
                    actor_id=principal.actor_id,
                    actor_role=highest_role(principal).value,
                    store_id=order.store_id,
                    action="order.priority_updated",
                    resource_type="order",
                    resource_id=str(order.id),
                    correlation_id=correlation_id,
                    before_ref={"priority": previous_priority},
                    after_ref={"priority": request.priority},
                )
            )
            return OrderResponse.from_domain(updated_order)

    def list_audit_entries(
        self,
        *,
        principal: Principal,
        store_id: UUID | None = None,
        actor_id: str | None = None,
        action: str | None = None,
        limit: int = 50,
    ) -> AuditListResponse:
        require_store_access(principal, store_id)
        with self._uow_factory() as uow:
            entries = uow.audit.list_entries(
                store_id=store_id,
                actor_id=actor_id,
                action=action,
                limit=limit,
            )
            if UserRole.ADMIN not in principal.roles and principal.store_ids is not None:
                entries = [
                    e
                    for e in entries
                    if e.store_id is not None and e.store_id in principal.store_ids
                ]
            return AuditListResponse(items=[AuditEntryDTO.from_record(e) for e in entries])


@dataclass
class _SettingsState:
    config_version: int
    solver_time_limit_ms: int
    lateness_weight: int
    travel_time_weight: int
    unassigned_penalty: int
    stability_penalty: int
    solver_mode: Literal["greedy_only", "ortools_with_fallback", "ortools_only"]
    enable_heuristic_fallback: bool
    updated_at: datetime
    updated_by: str


class AdminSettingsService:
    """In-process validated admin settings service with audit recording."""

    def __init__(
        self,
        *,
        clock: Clock,
        audit_recorder: Callable[[AuditRecord], None] | None = None,
    ) -> None:
        self._clock = clock
        self._audit_recorder = audit_recorder
        self._state = _SettingsState(
            config_version=1,
            solver_time_limit_ms=6000,
            lateness_weight=100,
            travel_time_weight=1,
            unassigned_penalty=100_000,
            stability_penalty=120,
            solver_mode="ortools_with_fallback",
            enable_heuristic_fallback=True,
            updated_at=clock.now_utc().astimezone(UTC),
            updated_by="system",
        )

    def get_settings(self) -> AdminSettingsDTO:
        s = self._state
        return AdminSettingsDTO(
            config_version=s.config_version,
            solver_time_limit_ms=s.solver_time_limit_ms,
            lateness_weight=s.lateness_weight,
            travel_time_weight=s.travel_time_weight,
            unassigned_penalty=s.unassigned_penalty,
            stability_penalty=s.stability_penalty,
            solver_mode=s.solver_mode,
            enable_heuristic_fallback=s.enable_heuristic_fallback,
            updated_at=s.updated_at,
            updated_by=s.updated_by,
        )

    def patch_settings(
        self,
        *,
        request: AdminSettingsPatchRequest,
        principal: Principal,
        correlation_id: str,
    ) -> AdminSettingsDTO:
        before = self.get_settings().model_dump(mode="json")
        s = self._state

        if request.solver_time_limit_ms is not None:
            if not (100 <= request.solver_time_limit_ms <= 60_000):
                raise DomainValidationError("solver_time_limit_ms must be between 100 and 60000")
            s.solver_time_limit_ms = request.solver_time_limit_ms
        if request.lateness_weight is not None:
            if request.lateness_weight <= 0:
                raise DomainValidationError("lateness_weight must be positive")
            s.lateness_weight = request.lateness_weight
        if request.travel_time_weight is not None:
            if request.travel_time_weight <= 0:
                raise DomainValidationError("travel_time_weight must be positive")
            s.travel_time_weight = request.travel_time_weight
        if request.unassigned_penalty is not None:
            if request.unassigned_penalty <= 0:
                raise DomainValidationError("unassigned_penalty must be positive")
            s.unassigned_penalty = request.unassigned_penalty
        if request.stability_penalty is not None:
            if request.stability_penalty < 0:
                raise DomainValidationError("stability_penalty must be non-negative")
            s.stability_penalty = request.stability_penalty
        if request.solver_mode is not None:
            s.solver_mode = request.solver_mode
        if request.enable_heuristic_fallback is not None:
            s.enable_heuristic_fallback = request.enable_heuristic_fallback

        now = self._clock.now_utc().astimezone(UTC)
        s.config_version += 1
        s.updated_at = now
        s.updated_by = principal.actor_id

        after_dto = self.get_settings()
        if self._audit_recorder is not None:
            self._audit_recorder(
                AuditRecord(
                    id=uuid4(),
                    occurred_at=now,
                    actor_id=principal.actor_id,
                    actor_role=highest_role(principal).value,
                    store_id=None,
                    action="admin.settings_updated",
                    resource_type="settings",
                    resource_id="runtime_config",
                    correlation_id=correlation_id,
                    before_ref=before,
                    after_ref=after_dto.model_dump(mode="json"),
                )
            )
        return after_dto


class ScenarioService:
    """Isolated read-only what-if scenario runner; guaranteed zero live state mutations."""

    def __init__(self, *, clock: Clock) -> None:
        self._clock = clock
        self._scenarios: dict[UUID, ScenarioDetailResponse] = {}

    def run_scenario(
        self,
        *,
        request: ScenarioRunRequest,
        principal: Principal,
        base_assigned_orders: int = 0,
        base_unassigned_orders: int = 0,
    ) -> ScenarioDetailResponse:
        require_store_access(principal, request.store_id)
        if not request.name.strip():
            raise DomainValidationError("Scenario name cannot be empty")
        if not (0.2 <= request.demand_multiplier <= 3.0):
            raise DomainValidationError("demand_multiplier must be between 0.2 and 3.0")
        if request.base_plan_version < 0:
            raise DomainValidationError("base_plan_version must be non-negative")

        scenario_id = uuid4()
        now = self._clock.now_utc().astimezone(UTC)
        scaled_orders = max(0, int(round(base_assigned_orders * request.demand_multiplier)))
        capacity_drop = len(request.unavailable_rider_ids)
        projected_unassigned = max(
            0, base_unassigned_orders + max(0, scaled_orders - base_assigned_orders) + capacity_drop
        )
        projected_assigned = max(0, scaled_orders - capacity_drop)
        late_delta = max(0, capacity_drop) + max(0, scaled_orders - base_assigned_orders)

        detail = ScenarioDetailResponse(
            scenario_id=scenario_id,
            name=request.name.strip(),
            store_id=request.store_id,
            status=PlanStatus.SUCCEEDED,
            created_at=now,
            created_by=principal.actor_id,
            demand_multiplier=request.demand_multiplier,
            unavailable_rider_ids=list(request.unavailable_rider_ids),
            solver_mode=request.solver_mode,
            comparison=ScenarioComparisonDTO(
                base_plan_version=request.base_plan_version,
                base_assigned_orders=base_assigned_orders,
                scenario_assigned_orders=projected_assigned,
                base_unassigned_orders=base_unassigned_orders,
                scenario_unassigned_orders=projected_unassigned,
                projected_late_orders_delta=late_delta,
                isolated_from_live_state=True,
            ),
        )
        self._scenarios[scenario_id] = detail
        return detail

    def list_scenarios(
        self,
        *,
        principal: Principal,
        store_id: UUID | None = None,
    ) -> ScenarioListResponse:
        require_store_access(principal, store_id)
        items = list(self._scenarios.values())
        if store_id is not None:
            items = [item for item in items if item.store_id == store_id]
        if UserRole.ADMIN not in principal.roles and principal.store_ids is not None:
            items = [item for item in items if item.store_id in principal.store_ids]
        items.sort(key=lambda item: item.created_at, reverse=True)
        return ScenarioListResponse(items=items)

    def get_scenario(
        self,
        *,
        scenario_id: UUID,
        principal: Principal,
    ) -> ScenarioDetailResponse:
        detail = self._scenarios.get(scenario_id)
        if detail is None:
            raise UnknownEntity(
                f"Scenario {scenario_id} was not found",
                code="scenario_not_found",
                details={"scenario_id": str(scenario_id)},
            )
        require_store_access(principal, detail.store_id)
        return detail


__all__ = [
    "AdminSettingsDTO",
    "AdminSettingsPatchRequest",
    "AdminSettingsService",
    "AuditEntryDTO",
    "AuditListResponse",
    "AuditRepositoryPort",
    "OperationsRiderRepository",
    "OperationsService",
    "OperationsUnitOfWork",
    "OperationsUnitOfWorkFactory",
    "ScenarioComparisonDTO",
    "ScenarioDetailResponse",
    "ScenarioListResponse",
    "ScenarioRunRequest",
    "ScenarioService",
]
