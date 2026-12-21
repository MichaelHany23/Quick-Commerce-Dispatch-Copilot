"""Read-only PostgreSQL queries backing dispatch KPI calculations."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from dispatchiq_core.errors import DomainValidationError
from dispatchiq_core.events import EventType
from dispatchiq_core.models import OrderStatus
from dispatchiq_core.time import parse_utc
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from dispatchiq_persistence.models import (
    AssignmentRow,
    EventRow,
    OrderRow,
    PlanRow,
    RiderRow,
)


@dataclass(frozen=True)
class KPIOrderRecord:
    """Projection of one persisted order needed for KPI derivation."""

    order_id: UUID
    store_id: UUID
    status: OrderStatus
    promised_by: datetime
    updated_at: datetime
    delivered_at: datetime | None


@dataclass(frozen=True)
class KPIWindowData:
    """Raw persisted inputs for one KPI time window."""

    orders: tuple[KPIOrderRecord, ...]
    assigned_rider_count: int
    total_rider_count: int
    current_plan_version: int | None


def _extract_unassigned_order_ids(raw: Any) -> set[UUID]:
    if not isinstance(raw, list):
        return set()
    result: set[UUID] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        value = item.get("order_id")
        if not isinstance(value, str):
            continue
        try:
            result.add(UUID(value))
        except ValueError:
            continue
    return result


def _delivered_at_from_event(event: EventRow) -> datetime:
    payload = event.payload
    raw = payload.get("delivered_at") if isinstance(payload, dict) else None
    if isinstance(raw, str):
        try:
            return parse_utc(raw)
        except DomainValidationError as exc:
            raise ValueError(
                f"Delivered event {event.event_id} contains an invalid delivered_at timestamp"
            ) from exc
    return event.occurred_at.astimezone(UTC)


def _plan_order_ids(
    session: Session,
    *,
    plan_version: int,
    store_id: UUID | None,
) -> set[UUID]:
    statement = select(PlanRow).where(PlanRow.version == plan_version)
    if store_id is not None:
        statement = statement.where(PlanRow.store_id == store_id)
    plans = list(session.execute(statement).scalars().all())
    if not plans:
        return set()
    plan_ids = [plan.id for plan in plans]
    order_ids = set(
        session.execute(select(AssignmentRow.order_id).where(AssignmentRow.plan_id.in_(plan_ids)))
        .scalars()
        .all()
    )
    for plan in plans:
        order_ids.update(_extract_unassigned_order_ids(plan.unassigned_json))
    return order_ids


class SqlAlchemyKPIRepository:
    """Read-only KPI queries over persisted orders, events, plans, and riders."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def load_window(
        self,
        *,
        from_utc: datetime,
        to_utc: datetime,
        store_id: UUID | None,
        plan_version: int | None,
    ) -> KPIWindowData:
        if from_utc.tzinfo is None or to_utc.tzinfo is None:
            raise DomainValidationError("KPI time range must be timezone-aware UTC")
        start = from_utc.astimezone(UTC)
        end = to_utc.astimezone(UTC)

        statement = select(
            OrderRow.id,
            OrderRow.store_id,
            OrderRow.status,
            OrderRow.promised_by,
            OrderRow.updated_at,
        ).where(
            OrderRow.created_at >= start,
            OrderRow.created_at < end,
        )
        if store_id is not None:
            statement = statement.where(OrderRow.store_id == store_id)

        if plan_version is not None:
            plan_order_ids = _plan_order_ids(
                self._session,
                plan_version=plan_version,
                store_id=store_id,
            )
            if not plan_order_ids:
                return KPIWindowData(
                    orders=(),
                    assigned_rider_count=0,
                    total_rider_count=0,
                    current_plan_version=self._current_plan_version(store_id),
                )
            statement = statement.where(OrderRow.id.in_(plan_order_ids))

        rows = self._session.execute(
            statement.order_by(OrderRow.created_at.asc(), OrderRow.id)
        ).all()
        if not rows:
            return KPIWindowData(
                orders=(),
                assigned_rider_count=0,
                total_rider_count=0,
                current_plan_version=self._current_plan_version(store_id),
            )

        order_ids = [row.id for row in rows]
        delivered_events = list(
            self._session.execute(
                select(EventRow)
                .where(
                    EventRow.event_type == EventType.ORDER_DELIVERED.value,
                    EventRow.aggregate_type == "order",
                    EventRow.aggregate_id.in_(order_ids),
                )
                .order_by(EventRow.occurred_at.asc(), EventRow.stream_seq.asc())
            )
            .scalars()
            .all()
        )
        delivered_by_order: dict[UUID, datetime] = {}
        for event in delivered_events:
            delivered_by_order[event.aggregate_id] = _delivered_at_from_event(event)

        orders = tuple(
            KPIOrderRecord(
                order_id=row.id,
                store_id=row.store_id,
                status=OrderStatus(row.status),
                promised_by=row.promised_by.astimezone(UTC),
                updated_at=row.updated_at.astimezone(UTC),
                delivered_at=(
                    delivered_by_order.get(row.id, row.updated_at.astimezone(UTC))
                    if OrderStatus(row.status) == OrderStatus.DELIVERED
                    else None
                ),
            )
            for row in rows
        )

        assigned_rider_ids = self._assigned_rider_ids(
            order_ids=order_ids,
            store_id=store_id,
            plan_version=plan_version,
        )
        rider_statement = select(func.count()).select_from(RiderRow)
        if store_id is not None:
            rider_statement = rider_statement.where(RiderRow.store_id == store_id)
        total_rider_count = int(self._session.scalar(rider_statement) or 0)

        return KPIWindowData(
            orders=orders,
            assigned_rider_count=len(assigned_rider_ids),
            total_rider_count=total_rider_count,
            current_plan_version=self._current_plan_version(store_id),
        )

    def _assigned_rider_ids(
        self,
        *,
        order_ids: list[UUID],
        store_id: UUID | None,
        plan_version: int | None,
    ) -> set[UUID]:
        statement = (
            select(AssignmentRow.rider_id)
            .join(PlanRow, AssignmentRow.plan_id == PlanRow.id)
            .where(AssignmentRow.order_id.in_(order_ids))
        )
        if plan_version is not None:
            statement = statement.where(PlanRow.version == plan_version)
        else:
            statement = statement.where(PlanRow.is_current.is_(True))
        if store_id is not None:
            statement = statement.where(PlanRow.store_id == store_id)
        return set(self._session.execute(statement.distinct()).scalars().all())

    def _current_plan_version(self, store_id: UUID | None) -> int | None:
        if store_id is None:
            return None
        return self._session.scalar(
            select(PlanRow.version).where(
                PlanRow.store_id == store_id,
                PlanRow.is_current.is_(True),
            )
        )


__all__ = ["KPIOrderRecord", "KPIWindowData", "SqlAlchemyKPIRepository"]
