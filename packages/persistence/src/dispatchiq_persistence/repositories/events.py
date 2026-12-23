"""SQLAlchemy repositories for append-only events and replay."""

from __future__ import annotations

from datetime import UTC
from uuid import UUID

from dispatchiq_core.errors import DomainValidationError, IdempotencyConflict
from dispatchiq_core.events import AggregateType, EventEnvelope, EventType
from dispatchiq_core.models import ActorRef
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from dispatchiq_persistence.models import EventRow, OrderRow, PlanRow, RiderRow


def _optional_uuid(value: object) -> UUID | None:
    if isinstance(value, UUID):
        return value
    if isinstance(value, str):
        try:
            return UUID(value)
        except ValueError:
            return None
    return None


def _envelope_from_row(row: EventRow) -> EventEnvelope:
    if row.schema_version != 1:
        raise ValueError(
            f"Unsupported persisted event schema_version {row.schema_version} "
            f"for event {row.event_id}"
        )
    return EventEnvelope(
        event_id=row.event_id,
        schema_version=1,
        event_type=EventType(row.event_type),
        aggregate_type=AggregateType(row.aggregate_type),
        aggregate_id=row.aggregate_id,
        aggregate_version=row.aggregate_version,
        occurred_at=row.occurred_at.astimezone(UTC),
        received_at=row.received_at.astimezone(UTC),
        idempotency_key=row.idempotency_key,
        actor=ActorRef.model_validate(row.actor_json),
        payload=dict(row.payload),
    )


class SqlAlchemyEventRepository:
    """Append-only event log adapter with idempotent writes and ordered replay."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def append(self, event: EventEnvelope) -> tuple[int, bool]:
        """Persist an event idempotently; return (stream_seq, inserted_new)."""
        existing = self._session.execute(
            select(EventRow).where(
                EventRow.idempotency_key == event.idempotency_key,
                EventRow.event_type == event.event_type.value,
            )
        ).scalar_one_or_none()
        if existing is not None:
            if not self._matches(existing, event):
                raise IdempotencyConflict(
                    "An event with this idempotency key and type already exists with "
                    "different content",
                    details={
                        "event_id": str(event.event_id),
                        "event_type": event.event_type.value,
                    },
                )
            return int(existing.stream_seq), False

        existing_version = self._session.execute(
            select(EventRow).where(
                EventRow.aggregate_type == event.aggregate_type.value,
                EventRow.aggregate_id == event.aggregate_id,
                EventRow.aggregate_version == event.aggregate_version,
            )
        ).scalar_one_or_none()
        if existing_version is not None:
            raise IdempotencyConflict(
                "An event with this aggregate type, ID, and version already exists",
                code="event_version_conflict",
                details={
                    "aggregate_type": event.aggregate_type.value,
                    "aggregate_id": str(event.aggregate_id),
                    "aggregate_version": event.aggregate_version,
                },
            )

        row = EventRow(
            event_id=event.event_id,
            schema_version=event.schema_version,
            event_type=event.event_type.value,
            aggregate_type=event.aggregate_type.value,
            aggregate_id=event.aggregate_id,
            aggregate_version=event.aggregate_version,
            store_id=self._derive_store_id(event),
            occurred_at=event.occurred_at.astimezone(UTC),
            received_at=event.received_at.astimezone(UTC),
            idempotency_key=event.idempotency_key,
            actor_json=event.actor.model_dump(mode="json"),
            payload=dict(event.payload),
        )
        self._session.add(row)
        self._session.flush()
        return int(row.stream_seq), True

    def replay_since(
        self,
        *,
        after_seq: int,
        store_id: UUID | None = None,
        limit: int = 500,
    ) -> list[tuple[int, EventEnvelope]]:
        """Return events with stream_seq strictly after after_seq in sequence order."""
        if isinstance(limit, bool) or limit < 1:
            raise DomainValidationError(
                "limit must be positive",
                details={
                    "errors": [
                        {
                            "field": "limit",
                            "message": "limit must be positive",
                            "code": "out_of_range",
                        }
                    ]
                },
            )
        statement = select(EventRow).where(EventRow.stream_seq > after_seq)
        if store_id is not None:
            statement = statement.where(EventRow.store_id == store_id)
        rows = (
            self._session.execute(statement.order_by(EventRow.stream_seq.asc()).limit(limit))
            .scalars()
            .all()
        )
        return [(int(row.stream_seq), _envelope_from_row(row)) for row in rows]

    def latest_seq(self, *, store_id: UUID | None = None) -> int:
        """Return the highest stream sequence, or 0 when no events exist."""
        statement = select(func.coalesce(func.max(EventRow.stream_seq), 0))
        if store_id is not None:
            statement = statement.where(EventRow.store_id == store_id)
        value = self._session.execute(statement).scalar_one()
        return int(value)

    def get_by_idempotency_key(self, idempotency_key: str) -> EventEnvelope | None:
        """Fetch an appended event by its unique idempotency key, if present."""
        row = self._session.scalar(
            select(EventRow).where(EventRow.idempotency_key == idempotency_key)
        )
        return _envelope_from_row(row) if row is not None else None

    def _matches(self, row: EventRow, event: EventEnvelope) -> bool:
        return (
            row.event_id == event.event_id
            and row.schema_version == event.schema_version
            and row.event_type == event.event_type.value
            and row.aggregate_type == event.aggregate_type.value
            and row.aggregate_id == event.aggregate_id
            and row.aggregate_version == event.aggregate_version
            and row.occurred_at.astimezone(UTC) == event.occurred_at.astimezone(UTC)
            and row.received_at.astimezone(UTC) == event.received_at.astimezone(UTC)
            and row.actor_json == event.actor.model_dump(mode="json")
            and row.payload == event.payload
        )

    def _derive_store_id(self, event: EventEnvelope) -> UUID:
        payload = event.payload
        store_id = _optional_uuid(payload.get("store_id"))
        if store_id is not None:
            return store_id

        order_id = _optional_uuid(payload.get("order_id"))
        if order_id is not None:
            order_store_id = self._session.scalar(
                select(OrderRow.store_id).where(OrderRow.id == order_id)
            )
            if order_store_id is not None:
                return order_store_id

        rider_id = _optional_uuid(payload.get("rider_id"))
        if rider_id is not None:
            rider_store_id = self._session.scalar(
                select(RiderRow.store_id).where(RiderRow.id == rider_id)
            )
            if rider_store_id is not None:
                return rider_store_id

        plan_id = _optional_uuid(payload.get("plan_id"))
        if plan_id is not None:
            plan_store_id = self._session.scalar(
                select(PlanRow.store_id).where(PlanRow.id == plan_id)
            )
            if plan_store_id is not None:
                return plan_store_id

        raise DomainValidationError(
            f"Cannot determine store_id for event {event.event_id} ({event.event_type.value})",
            details={
                "errors": [
                    {
                        "field": "payload.store_id",
                        "message": "Event payload or a referenced aggregate must identify a store",
                        "code": "missing_store",
                    }
                ]
            },
        )


__all__ = ["SqlAlchemyEventRepository"]
