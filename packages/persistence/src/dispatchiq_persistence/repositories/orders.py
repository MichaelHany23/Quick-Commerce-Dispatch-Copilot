"""SQLAlchemy repositories and unit of work for idempotent order ingestion."""

from __future__ import annotations

import base64
import binascii
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from types import TracebackType
from typing import Any, Self
from uuid import UUID, uuid4

from dispatchiq_core.errors import DomainValidationError
from dispatchiq_core.models import GeoPoint, Order, OrderItem, OrderStatus, Store
from geoalchemy2.elements import WKTElement
from sqlalchemy import Float, and_, func, or_, select, type_coerce
from sqlalchemy.orm import Session, sessionmaker

from dispatchiq_persistence.models import (
    IdempotencyRecordRow,
    OrderRow,
    StoreRow,
)
from dispatchiq_persistence.repositories.events import SqlAlchemyEventRepository
from dispatchiq_persistence.unit_of_work import SqlAlchemyUnitOfWork

_MAX_PAGE_LIMIT = 200
_MAX_CURSOR_LENGTH = 1024


def _invalid_cursor() -> DomainValidationError:
    return DomainValidationError(
        "Invalid pagination cursor",
        details={
            "errors": [
                {
                    "field": "cursor",
                    "message": "Invalid pagination cursor",
                    "code": "invalid_cursor",
                }
            ]
        },
    )


def _encode_cursor(created_at: datetime, order_id: UUID) -> str:
    payload = json.dumps(
        {
            "created_at": created_at.astimezone(UTC).isoformat().replace("+00:00", "Z"),
            "id": str(order_id),
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def _decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    if not cursor or len(cursor) > _MAX_CURSOR_LENGTH:
        raise _invalid_cursor()
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeError, binascii.Error) as exc:
        raise _invalid_cursor() from exc
    if not isinstance(data, dict) or set(data) != {"created_at", "id"}:
        raise _invalid_cursor()
    created_raw = data.get("created_at")
    id_raw = data.get("id")
    if not isinstance(created_raw, str) or not isinstance(id_raw, str):
        raise _invalid_cursor()
    try:
        created_at = datetime.fromisoformat(created_raw.replace("Z", "+00:00"))
        if created_at.tzinfo is None:
            raise ValueError("cursor timestamp must be timezone-aware")
        order_id = UUID(id_raw)
    except ValueError as exc:
        raise _invalid_cursor() from exc
    return created_at.astimezone(UTC), order_id


def _validate_limit(limit: int) -> None:
    if isinstance(limit, bool) or not (1 <= limit <= _MAX_PAGE_LIMIT):
        raise DomainValidationError(
            f"limit must be between 1 and {_MAX_PAGE_LIMIT}",
            details={
                "errors": [
                    {
                        "field": "limit",
                        "message": f"limit must be between 1 and {_MAX_PAGE_LIMIT}",
                        "code": "out_of_range",
                    }
                ]
            },
        )


def _point_wkt(point: GeoPoint) -> WKTElement:
    return WKTElement(f"POINT({point.longitude} {point.latitude})", srid=4326)


def _order_from_row(row: OrderRow, longitude: float, latitude: float) -> Order:
    return Order(
        id=row.id,
        store_id=row.store_id,
        customer_location=GeoPoint(latitude=float(latitude), longitude=float(longitude)),
        created_at=row.created_at.astimezone(UTC),
        ready_at=row.ready_at.astimezone(UTC),
        promised_by=row.promised_by.astimezone(UTC),
        items=tuple(OrderItem.model_validate(item) for item in row.items),
        weight_g=row.weight_g,
        status=OrderStatus(row.status),
        priority=row.priority,
    )


@dataclass(frozen=True)
class StoredIdempotencyRecord:
    """Persisted request deduplication outcome."""

    id: UUID
    principal_id: str
    endpoint: str
    idempotency_key: str
    request_hash: str
    status_code: int
    response_json: dict[str, Any]
    created_at: datetime


class SqlAlchemyOrderRepository:
    """Order projection adapter with deterministic cursor pagination."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get(self, order_id: UUID) -> Order | None:
        result = self._session.execute(
            select(
                OrderRow,
                type_coerce(func.ST_X(OrderRow.customer_location), Float),
                type_coerce(func.ST_Y(OrderRow.customer_location), Float),
            ).where(OrderRow.id == order_id)
        ).first()
        if result is None:
            return None
        row, longitude, latitude = result
        return _order_from_row(row, longitude, latitude)

    def list_orders(
        self,
        *,
        store_id: UUID | None = None,
        status: OrderStatus | None = None,
        limit: int = 50,
        cursor: str | None = None,
    ) -> tuple[list[Order], str | None]:
        _validate_limit(limit)
        statement = select(
            OrderRow,
            type_coerce(func.ST_X(OrderRow.customer_location), Float),
            type_coerce(func.ST_Y(OrderRow.customer_location), Float),
        )
        if store_id is not None:
            statement = statement.where(OrderRow.store_id == store_id)
        if status is not None:
            statement = statement.where(OrderRow.status == status.value)
        if cursor is not None:
            cursor_created_at, cursor_id = _decode_cursor(cursor)
            statement = statement.where(
                or_(
                    OrderRow.created_at < cursor_created_at,
                    and_(
                        OrderRow.created_at == cursor_created_at,
                        OrderRow.id < cursor_id,
                    ),
                )
            )
        results = self._session.execute(
            statement.order_by(OrderRow.created_at.desc(), OrderRow.id.desc()).limit(limit + 1)
        ).all()
        has_more = len(results) > limit
        orders = [
            _order_from_row(row, longitude, latitude)
            for row, longitude, latitude in results[:limit]
        ]
        next_cursor = (
            _encode_cursor(orders[-1].created_at, orders[-1].id) if has_more and orders else None
        )
        return orders, next_cursor

    def upsert(self, order: Order) -> None:
        location = _point_wkt(order.customer_location)
        items = [item.model_dump(mode="json") for item in order.items]
        existing = self._session.get(OrderRow, order.id)
        if existing is None:
            self._session.add(
                OrderRow(
                    id=order.id,
                    store_id=order.store_id,
                    customer_location=location,
                    created_at=order.created_at.astimezone(UTC),
                    ready_at=order.ready_at.astimezone(UTC),
                    promised_by=order.promised_by.astimezone(UTC),
                    items=items,
                    weight_g=order.weight_g,
                    status=order.status.value,
                    priority=order.priority,
                )
            )
        else:
            existing.store_id = order.store_id
            existing.customer_location = location
            existing.created_at = order.created_at.astimezone(UTC)
            existing.ready_at = order.ready_at.astimezone(UTC)
            existing.promised_by = order.promised_by.astimezone(UTC)
            existing.items = items
            existing.weight_g = order.weight_g
            existing.status = order.status.value
            existing.priority = order.priority
        self._session.flush()


class SqlAlchemyStoreLookup:
    """Read-only store lookup used to validate order references."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get_store(self, store_id: UUID) -> Store | None:
        result = self._session.execute(
            select(
                StoreRow,
                type_coerce(func.ST_X(StoreRow.location), Float),
                type_coerce(func.ST_Y(StoreRow.location), Float),
            ).where(StoreRow.id == store_id)
        ).first()
        if result is None:
            return None
        row, longitude, latitude = result
        return Store(
            id=row.id,
            name=row.name,
            location=GeoPoint(latitude=float(latitude), longitude=float(longitude)),
            opens_at=row.opens_at_local,
            closes_at=row.closes_at_local,
            prep_time_s=row.prep_time_s,
            timezone=row.timezone,
        )


class SqlAlchemyIdempotencyRepository:
    """Persistence adapter for idempotency_records rows."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get(
        self,
        *,
        principal_id: str,
        endpoint: str,
        idempotency_key: str,
    ) -> StoredIdempotencyRecord | None:
        row = self._session.execute(
            select(IdempotencyRecordRow).where(
                IdempotencyRecordRow.principal_id == principal_id,
                IdempotencyRecordRow.endpoint == endpoint,
                IdempotencyRecordRow.idempotency_key == idempotency_key,
            )
        ).scalar_one_or_none()
        if row is None:
            return None
        return StoredIdempotencyRecord(
            id=row.id,
            principal_id=row.principal_id,
            endpoint=row.endpoint,
            idempotency_key=row.idempotency_key,
            request_hash=row.request_hash,
            status_code=row.status_code,
            response_json=dict(row.response_json),
            created_at=row.created_at.astimezone(UTC),
        )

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
    ) -> None:
        self._session.add(
            IdempotencyRecordRow(
                id=uuid4(),
                principal_id=principal_id,
                endpoint=endpoint,
                idempotency_key=idempotency_key,
                request_hash=request_hash,
                status_code=status_code,
                response_json=dict(response_json),
                created_at=created_at.astimezone(UTC),
            )
        )
        self._session.flush()


class SqlAlchemyOrderUnitOfWork:
    """Transaction boundary exposing order, event, idempotency, and store adapters."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._uow = SqlAlchemyUnitOfWork(session_factory)

    @property
    def orders(self) -> SqlAlchemyOrderRepository:
        return SqlAlchemyOrderRepository(self._uow.session)

    @property
    def events(self) -> SqlAlchemyEventRepository:
        return SqlAlchemyEventRepository(self._uow.session)

    @property
    def idempotency(self) -> SqlAlchemyIdempotencyRepository:
        return SqlAlchemyIdempotencyRepository(self._uow.session)

    @property
    def stores(self) -> SqlAlchemyStoreLookup:
        return SqlAlchemyStoreLookup(self._uow.session)

    def __enter__(self) -> Self:
        self._uow.__enter__()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._uow.__exit__(exc_type, exc_value, traceback)

    def commit(self) -> None:
        self._uow.commit()

    def rollback(self) -> None:
        self._uow.rollback()


__all__ = [
    "SqlAlchemyIdempotencyRepository",
    "SqlAlchemyOrderRepository",
    "SqlAlchemyOrderUnitOfWork",
    "SqlAlchemyStoreLookup",
    "StoredIdempotencyRecord",
]
