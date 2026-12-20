"""Application service for idempotent order ingestion and order reads."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from types import TracebackType
from typing import Any, Protocol
from uuid import UUID, uuid4

from dispatchiq_core.errors import (
    AuthorizationError,
    DomainValidationError,
    IdempotencyConflict,
    UnknownEntity,
)
from dispatchiq_core.events import (
    AggregateType,
    EventEnvelope,
    EventType,
    OrderCreatedPayload,
)
from dispatchiq_core.models import (
    ActorRef,
    ActorType,
    Order,
    OrderStatus,
    Principal,
    Store,
    UserRole,
)
from dispatchiq_core.ports import Clock, EventRepository, OrderRepository
from pydantic import ValidationError

from dispatchiq_api.schemas import (
    OrderCreateRequest,
    OrderDetailResponse,
    OrderListResponse,
    OrderResponse,
)

ORDERS_CREATE_ENDPOINT = "POST /api/v1/orders"
DEFAULT_LIST_LIMIT = 50
MAX_LIST_LIMIT = 200
MAX_IDEMPOTENCY_KEY_LENGTH = 256
MAX_EVENT_IDEMPOTENCY_KEY_LENGTH = 256
_INGEST_ROLES = frozenset({UserRole.DISPATCHER, UserRole.ADMIN})


class UnknownStore(UnknownEntity):
    """Raised when an order references a store that does not exist."""

    code = "unknown_store"


class OrderAlreadyExists(IdempotencyConflict):
    """Raised when a new request supplies an existing client order_id."""

    code = "order_already_exists"


class IdempotencyRecordView(Protocol):
    """Read-only view of a stored idempotency outcome."""

    @property
    def request_hash(self) -> str: ...

    @property
    def status_code(self) -> int: ...

    @property
    def response_json(self) -> dict[str, Any]: ...


class IdempotencyRepository(Protocol):
    """Persistence operations needed for order request deduplication."""

    def get(
        self,
        *,
        principal_id: str,
        endpoint: str,
        idempotency_key: str,
    ) -> IdempotencyRecordView | None: ...

    def add(
        self,
        *,
        principal_id: str,
        endpoint: str,
        idempotency_key: str,
        request_hash: str,
        status_code: int,
        response_json: dict[str, Any],
        created_at: datetime,
    ) -> None: ...


class StoreLookup(Protocol):
    """Read-only store existence check used before persisting orders."""

    def get_store(self, store_id: UUID) -> Store | None: ...


class OrderUnitOfWork(Protocol):
    """Transactional boundary required by the order service."""

    @property
    def orders(self) -> OrderRepository: ...

    @property
    def events(self) -> EventRepository: ...

    @property
    def idempotency(self) -> IdempotencyRepository: ...

    @property
    def stores(self) -> StoreLookup: ...

    def __enter__(self) -> OrderUnitOfWork: ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None: ...

    def commit(self) -> None: ...

    def rollback(self) -> None: ...


OrderUnitOfWorkFactory = Callable[[], OrderUnitOfWork]


class SystemClock:
    """UTC wall clock used when no deterministic test clock is supplied."""

    def now_utc(self) -> datetime:
        return datetime.now(UTC)


@dataclass(frozen=True)
class OrderIngestResult:
    """Outcome of an order ingestion or idempotent replay."""

    status_code: int
    order: OrderResponse
    replayed: bool


def _require_ingest_role(principal: Principal) -> None:
    if not principal.roles.intersection(_INGEST_ROLES):
        raise AuthorizationError("Dispatcher or admin role is required to ingest orders")


def _require_idempotency_key(value: str | None) -> str:
    if value is None:
        raise DomainValidationError(
            "Idempotency-Key header is required",
            details={
                "errors": [
                    {
                        "field": "Idempotency-Key",
                        "message": "Header is required",
                        "code": "missing",
                    }
                ]
            },
        )
    if not isinstance(value, str) or not (1 <= len(value) <= MAX_IDEMPOTENCY_KEY_LENGTH):
        raise DomainValidationError(
            f"Idempotency-Key must contain 1 to {MAX_IDEMPOTENCY_KEY_LENGTH} characters",
            details={
                "errors": [
                    {
                        "field": "Idempotency-Key",
                        "message": (f"Must contain 1 to {MAX_IDEMPOTENCY_KEY_LENGTH} characters"),
                        "code": "invalid_length",
                    }
                ]
            },
        )
    return value


def _canonical_request_hash(request: OrderCreateRequest) -> str:
    canonical = json.dumps(
        request.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _validation_error_from_pydantic(
    exc: ValidationError,
    *,
    context: str,
) -> DomainValidationError:
    issues: list[dict[str, str]] = []
    for error in exc.errors(include_url=False):
        location = error.get("loc", ())
        field = ".".join(str(part) for part in location) if location else "order"
        issues.append(
            {
                "field": field,
                "message": str(error.get("msg", "Invalid value")),
                "code": str(error.get("type", "value_error")),
            }
        )
    return DomainValidationError(context, details={"errors": issues})


def _event_idempotency_key(principal_id: str, idempotency_key: str) -> str:
    scoped = f"api:orders.create:{principal_id}:{idempotency_key}:order.created"
    if len(scoped) <= MAX_EVENT_IDEMPOTENCY_KEY_LENGTH:
        return scoped
    digest = hashlib.sha256(scoped.encode("utf-8")).hexdigest()
    return f"api:orders.create:{digest}:order.created"


def _build_order_created_event(
    *,
    order: Order,
    principal: Principal,
    idempotency_key: str,
    received_at: datetime,
) -> EventEnvelope:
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
    ).model_dump(mode="json")
    return EventEnvelope(
        event_id=uuid4(),
        schema_version=1,
        event_type=EventType.ORDER_CREATED,
        aggregate_type=AggregateType.ORDER,
        aggregate_id=order.id,
        aggregate_version=1,
        occurred_at=order.created_at,
        received_at=received_at,
        idempotency_key=_event_idempotency_key(principal.actor_id, idempotency_key),
        actor=ActorRef(type=ActorType.USER, id=principal.actor_id),
        payload=payload,
    )


class OrderService:
    """Coordinates order validation, idempotency, persistence, and read queries."""

    def __init__(
        self,
        *,
        unit_of_work_factory: OrderUnitOfWorkFactory,
        clock: Clock,
    ) -> None:
        self._unit_of_work_factory = unit_of_work_factory
        self._clock = clock

    def ingest_order(
        self,
        *,
        request: OrderCreateRequest,
        principal: Principal,
        idempotency_key: str | None,
    ) -> OrderIngestResult:
        """Validate and atomically persist a new order, event, and idempotency record."""
        _require_ingest_role(principal)
        key = _require_idempotency_key(idempotency_key)
        request_hash = _canonical_request_hash(request)
        try:
            order = request.to_domain(assigned_id=uuid4())
        except ValidationError as exc:
            raise _validation_error_from_pydantic(
                exc,
                context="Order failed domain validation",
            ) from exc
        now = self._clock.now_utc()
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("Clock must return a timezone-aware datetime")
        received_at = now.astimezone(UTC)

        with self._unit_of_work_factory() as uow:
            existing_record = uow.idempotency.get(
                principal_id=principal.actor_id,
                endpoint=ORDERS_CREATE_ENDPOINT,
                idempotency_key=key,
            )
            if existing_record is not None:
                if existing_record.request_hash != request_hash:
                    raise IdempotencyConflict(
                        "Idempotency-Key was already used with a different request body",
                        details={
                            "endpoint": ORDERS_CREATE_ENDPOINT,
                            "idempotency_key": key,
                        },
                    )
                try:
                    stored_response = OrderResponse.model_validate(existing_record.response_json)
                except ValidationError as exc:
                    raise RuntimeError("Persisted idempotency response is invalid") from exc
                return OrderIngestResult(
                    status_code=existing_record.status_code,
                    order=stored_response,
                    replayed=True,
                )

            if uow.stores.get_store(order.store_id) is None:
                raise UnknownStore(
                    f"Store {order.store_id} does not exist",
                    details={"store_id": str(order.store_id)},
                )
            if uow.orders.get(order.id) is not None:
                raise OrderAlreadyExists(
                    f"Order {order.id} already exists",
                    details={"order_id": str(order.id)},
                )

            response = OrderResponse.from_domain(order)
            event = _build_order_created_event(
                order=order,
                principal=principal,
                idempotency_key=key,
                received_at=received_at,
            )
            uow.orders.upsert(order)
            uow.events.append(event)
            uow.idempotency.add(
                principal_id=principal.actor_id,
                endpoint=ORDERS_CREATE_ENDPOINT,
                idempotency_key=key,
                request_hash=request_hash,
                status_code=201,
                response_json=response.model_dump(mode="json"),
                created_at=received_at,
            )
            return OrderIngestResult(status_code=201, order=response, replayed=False)

    def list_orders(
        self,
        *,
        store_id: UUID | None = None,
        status: OrderStatus | None = None,
        cursor: str | None = None,
        limit: int = DEFAULT_LIST_LIMIT,
    ) -> OrderListResponse:
        """Return a cursor-paginated order projection list."""
        if isinstance(limit, bool) or not (1 <= limit <= MAX_LIST_LIMIT):
            raise DomainValidationError(
                f"limit must be between 1 and {MAX_LIST_LIMIT}",
                details={
                    "errors": [
                        {
                            "field": "limit",
                            "message": f"limit must be between 1 and {MAX_LIST_LIMIT}",
                            "code": "out_of_range",
                        }
                    ]
                },
            )
        with self._unit_of_work_factory() as uow:
            orders, next_cursor = uow.orders.list_orders(
                store_id=store_id,
                status=status,
                limit=limit,
                cursor=cursor,
            )
        return OrderListResponse(
            items=[OrderResponse.from_domain(order) for order in orders],
            next_cursor=next_cursor,
        )

    def get_order(self, order_id: UUID) -> OrderDetailResponse:
        """Return one order projection with explicit null assignment/risk placeholders."""
        with self._unit_of_work_factory() as uow:
            order = uow.orders.get(order_id)
        if order is None:
            raise UnknownEntity(
                f"Order {order_id} was not found",
                code="order_not_found",
                details={"order_id": str(order_id)},
            )
        return OrderDetailResponse(
            order=OrderResponse.from_domain(order),
            assignment=None,
            late_risk_score=None,
        )


__all__ = [
    "DEFAULT_LIST_LIMIT",
    "MAX_LIST_LIMIT",
    "ORDERS_CREATE_ENDPOINT",
    "IdempotencyRecordView",
    "IdempotencyRepository",
    "OrderAlreadyExists",
    "OrderIngestResult",
    "OrderService",
    "OrderUnitOfWork",
    "OrderUnitOfWorkFactory",
    "StoreLookup",
    "SystemClock",
    "UnknownStore",
]
