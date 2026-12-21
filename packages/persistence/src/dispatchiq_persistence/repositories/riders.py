"""SQLAlchemy rider and store repository adapter."""

from __future__ import annotations

import base64
import binascii
import json
from datetime import UTC
from uuid import UUID

from dispatchiq_core.errors import DomainValidationError, UnknownEntity
from dispatchiq_core.models import (
    GeoPoint,
    Rider,
    RiderCapacity,
    RiderStatus,
    Store,
    VehicleType,
)
from geoalchemy2.elements import WKTElement
from sqlalchemy import Float, func, select, type_coerce
from sqlalchemy.orm import Session

from dispatchiq_persistence.models import RiderRow, StoreRow

_MAX_PAGE_LIMIT = 200
_MAX_CURSOR_LENGTH = 1024


def _point_wkt(point: GeoPoint) -> WKTElement:
    return WKTElement(f"POINT({point.longitude} {point.latitude})", srid=4326)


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


def _encode_cursor(rider_id: UUID) -> str:
    payload = json.dumps({"id": str(rider_id)}, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def _decode_cursor(cursor: str) -> UUID:
    if not cursor or len(cursor) > _MAX_CURSOR_LENGTH:
        raise _invalid_cursor()
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeError, binascii.Error) as exc:
        raise _invalid_cursor() from exc
    if not isinstance(data, dict) or set(data) != {"id"}:
        raise _invalid_cursor()
    raw_id = data.get("id")
    if not isinstance(raw_id, str):
        raise _invalid_cursor()
    try:
        return UUID(raw_id)
    except ValueError as exc:
        raise _invalid_cursor() from exc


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


def _rider_from_row(row: RiderRow, longitude: float, latitude: float) -> Rider:
    return Rider(
        id=row.id,
        store_id=row.store_id,
        vehicle_type=VehicleType(row.vehicle_type),
        capacity=RiderCapacity(max_orders=row.max_orders, max_weight_g=row.max_weight_g),
        shift_start=row.shift_start.astimezone(UTC),
        shift_end=row.shift_end.astimezone(UTC),
        status=RiderStatus(row.status),
        current_location=GeoPoint(latitude=float(latitude), longitude=float(longitude)),
        active_plan_id=row.active_plan_id,
    )


class SqlAlchemyRiderRepository:
    """Persistence adapter for rider projections and dark store reads."""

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

    def get(self, rider_id: UUID) -> Rider | None:
        result = self._session.execute(
            select(
                RiderRow,
                type_coerce(func.ST_X(RiderRow.current_location), Float),
                type_coerce(func.ST_Y(RiderRow.current_location), Float),
            ).where(RiderRow.id == rider_id)
        ).first()
        if result is None:
            return None
        row, longitude, latitude = result
        return _rider_from_row(row, longitude, latitude)

    def list_riders(
        self,
        *,
        store_id: UUID | None = None,
        status: RiderStatus | None = None,
        limit: int = 50,
        cursor: str | None = None,
    ) -> tuple[list[Rider], str | None]:
        _validate_limit(limit)
        statement = select(
            RiderRow,
            type_coerce(func.ST_X(RiderRow.current_location), Float),
            type_coerce(func.ST_Y(RiderRow.current_location), Float),
        )
        if store_id is not None:
            statement = statement.where(RiderRow.store_id == store_id)
        if status is not None:
            statement = statement.where(RiderRow.status == status.value)
        if cursor is not None:
            statement = statement.where(RiderRow.id > _decode_cursor(cursor))
        results = self._session.execute(
            statement.order_by(RiderRow.id.asc()).limit(limit + 1)
        ).all()
        has_more = len(results) > limit
        riders = [
            _rider_from_row(row, longitude, latitude)
            for row, longitude, latitude in results[:limit]
        ]
        next_cursor = _encode_cursor(riders[-1].id) if has_more and riders else None
        return riders, next_cursor

    def update_status(self, rider_id: UUID, status: RiderStatus) -> Rider:
        if not isinstance(status, RiderStatus):
            raise DomainValidationError("status must be a RiderStatus value")
        row = self._session.get(RiderRow, rider_id)
        if row is None:
            raise UnknownEntity(
                f"Rider {rider_id} was not found",
                code="rider_not_found",
                details={"rider_id": str(rider_id)},
            )
        row.status = status.value
        self._session.flush()
        rider = self.get(rider_id)
        if rider is None:
            raise RuntimeError("Updated rider row disappeared")
        return rider

    def update_capacity(self, rider_id: UUID, capacity: RiderCapacity) -> Rider:
        if not isinstance(capacity, RiderCapacity):
            raise DomainValidationError("capacity must be a RiderCapacity value")
        row = self._session.get(RiderRow, rider_id)
        if row is None:
            raise UnknownEntity(
                f"Rider {rider_id} was not found",
                code="rider_not_found",
                details={"rider_id": str(rider_id)},
            )
        row.max_orders = capacity.max_orders
        row.max_weight_g = capacity.max_weight_g
        self._session.flush()
        rider = self.get(rider_id)
        if rider is None:
            raise RuntimeError("Updated rider row disappeared")
        return rider


__all__ = ["SqlAlchemyRiderRepository"]
