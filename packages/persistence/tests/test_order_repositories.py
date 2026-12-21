"""Focused repository tests for order, event, and idempotency persistence."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from uuid import UUID, uuid4

import pytest
from dispatchiq_core.errors import DomainValidationError, IdempotencyConflict
from dispatchiq_core.events import (
    AggregateType,
    EventEnvelope,
    EventType,
    OrderCreatedPayload,
    OrderPriorityChangedPayload,
)
from dispatchiq_core.models import (
    ActorRef,
    ActorType,
    GeoPoint,
    Order,
    OrderItem,
    OrderStatus,
)
from dispatchiq_persistence.db import create_session_factory
from dispatchiq_persistence.models import EventRow, IdempotencyRecordRow, OrderRow, StoreRow
from dispatchiq_persistence.repositories.events import SqlAlchemyEventRepository
from dispatchiq_persistence.repositories.orders import (
    SqlAlchemyIdempotencyRepository,
    SqlAlchemyOrderRepository,
    SqlAlchemyOrderUnitOfWork,
    SqlAlchemyStoreLookup,
)
from geoalchemy2.elements import WKTElement
from sqlalchemy import func, select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

LOCATION = GeoPoint(latitude=30.0444, longitude=31.2357)
CUSTOMER_LOCATION = GeoPoint(latitude=30.0555, longitude=31.2455)
BASE_TIME = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)


@pytest.fixture
def session_factory(database_engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(database_engine)


def _insert_store(engine: Engine, store_id: UUID) -> None:
    with create_session_factory(engine)() as session:
        session.add(
            StoreRow(
                id=store_id,
                name="Repository test store",
                location=WKTElement(
                    f"POINT({LOCATION.longitude} {LOCATION.latitude})",
                    srid=4326,
                ),
                opens_at_local=time(8),
                closes_at_local=time(23),
                prep_time_s=300,
                timezone="Africa/Cairo",
            )
        )
        session.commit()


def _order(
    *,
    store_id: UUID,
    order_id: UUID | None = None,
    created_at: datetime = BASE_TIME,
    status: OrderStatus = OrderStatus.CREATED,
    priority: int = 1,
) -> Order:
    return Order(
        id=order_id or uuid4(),
        store_id=store_id,
        customer_location=CUSTOMER_LOCATION,
        created_at=created_at,
        ready_at=created_at + timedelta(minutes=5),
        promised_by=created_at + timedelta(minutes=35),
        items=(OrderItem(sku="SKU-1", name="Synthetic item", quantity=2, unit_weight_g=1500),),
        weight_g=3000,
        status=status,
        priority=priority,
    )


def _created_event(order: Order, *, event_id: UUID | None = None) -> EventEnvelope:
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
        event_id=event_id or uuid4(),
        schema_version=1,
        event_type=EventType.ORDER_CREATED,
        aggregate_type=AggregateType.ORDER,
        aggregate_id=order.id,
        aggregate_version=1,
        occurred_at=order.created_at,
        received_at=BASE_TIME + timedelta(seconds=1),
        idempotency_key=f"repository-test-created-key:{order.id}",
        actor=ActorRef(type=ActorType.USER, id="dispatcher-1"),
        payload=payload,
    )


def _priority_event(order: Order, *, event_id: UUID | None = None) -> EventEnvelope:
    payload = OrderPriorityChangedPayload(
        order_id=order.id,
        previous_priority=order.priority,
        new_priority=order.priority + 1,
        expected_plan_version=0,
    ).model_dump(mode="json")
    return EventEnvelope(
        event_id=event_id or uuid4(),
        schema_version=1,
        event_type=EventType.ORDER_PRIORITY_CHANGED,
        aggregate_type=AggregateType.ORDER,
        aggregate_id=order.id,
        aggregate_version=2,
        occurred_at=order.created_at + timedelta(minutes=1),
        received_at=BASE_TIME + timedelta(minutes=1, seconds=1),
        idempotency_key=f"repository-test-priority-key:{order.id}",
        actor=ActorRef(type=ActorType.SYSTEM, id="dispatcher-system"),
        payload=payload,
    )


def _count_orders(engine: Engine, order_id: UUID) -> int:
    with create_session_factory(engine)() as session:
        value = session.scalar(
            select(func.count()).select_from(OrderRow).where(OrderRow.id == order_id)
        )
        return int(value or 0)


def test_order_repository_round_trip_filters_and_cursor_pagination(
    database_engine: Engine,
    session_factory: sessionmaker[Session],
) -> None:
    store_id = uuid4()
    _insert_store(database_engine, store_id)
    first = _order(store_id=store_id, created_at=BASE_TIME)
    second = _order(store_id=store_id, created_at=BASE_TIME + timedelta(minutes=1))
    third = _order(store_id=store_id, created_at=BASE_TIME + timedelta(minutes=2))

    with session_factory() as session:
        repository = SqlAlchemyOrderRepository(session)
        repository.upsert(first)
        repository.upsert(third)
        repository.upsert(second)
        session.commit()

    with session_factory() as session:
        repository = SqlAlchemyOrderRepository(session)
        fetched = repository.get(second.id)
        assert fetched is not None
        assert fetched.id == second.id
        assert fetched.store_id == store_id
        assert fetched.customer_location.latitude == pytest.approx(CUSTOMER_LOCATION.latitude)
        assert fetched.customer_location.longitude == pytest.approx(CUSTOMER_LOCATION.longitude)
        assert fetched.created_at == second.created_at
        assert fetched.ready_at == second.ready_at
        assert fetched.promised_by == second.promised_by
        assert fetched.items == second.items
        assert fetched.weight_g == second.weight_g
        assert fetched.status == OrderStatus.CREATED
        assert repository.get(uuid4()) is None

        page_one, next_cursor = repository.list_orders(store_id=store_id, limit=2)
        assert [order.id for order in page_one] == [third.id, second.id]
        assert next_cursor is not None

        page_two, final_cursor = repository.list_orders(
            store_id=store_id,
            limit=2,
            cursor=next_cursor,
        )
        assert [order.id for order in page_two] == [first.id]
        assert final_cursor is None

        all_orders, no_cursor = repository.list_orders(store_id=store_id, limit=10)
        assert [order.id for order in all_orders] == [third.id, second.id, first.id]
        assert no_cursor is None

        with pytest.raises(DomainValidationError) as cursor_error:
            repository.list_orders(store_id=store_id, cursor="not-a-valid-cursor")
        assert cursor_error.value.code == "validation_error"

        with pytest.raises(DomainValidationError):
            repository.list_orders(store_id=store_id, limit=0)
        with pytest.raises(DomainValidationError):
            repository.list_orders(store_id=store_id, limit=201)

    accepted_second = second.model_copy(update={"status": OrderStatus.ACCEPTED})
    with session_factory() as session:
        repository = SqlAlchemyOrderRepository(session)
        repository.upsert(accepted_second)
        session.commit()

    with session_factory() as session:
        repository = SqlAlchemyOrderRepository(session)
        accepted, _ = repository.list_orders(
            store_id=store_id,
            status=OrderStatus.ACCEPTED,
        )
        assert [order.id for order in accepted] == [second.id]
        assert accepted[0].status == OrderStatus.ACCEPTED
        cancelled, _ = repository.list_orders(
            store_id=store_id,
            status=OrderStatus.CANCELLED,
        )
        assert cancelled == []
        other_store_orders, _ = repository.list_orders(store_id=uuid4())
        assert other_store_orders == []


def test_store_lookup_returns_validated_store_and_missing_none(
    database_engine: Engine,
    session_factory: sessionmaker[Session],
) -> None:
    store_id = uuid4()
    _insert_store(database_engine, store_id)

    with session_factory() as session:
        lookup = SqlAlchemyStoreLookup(session)
        store = lookup.get_store(store_id)
        assert store is not None
        assert store.id == store_id
        assert store.location.latitude == pytest.approx(LOCATION.latitude)
        assert store.location.longitude == pytest.approx(LOCATION.longitude)
        assert store.opens_at == time(8)
        assert store.closes_at == time(23)
        assert store.prep_time_s == 300
        assert store.timezone == "Africa/Cairo"
        assert lookup.get_store(uuid4()) is None


def test_event_repository_append_is_idempotent_and_replay_is_ordered(
    database_engine: Engine,
    session_factory: sessionmaker[Session],
) -> None:
    store_id = uuid4()
    _insert_store(database_engine, store_id)
    order = _order(store_id=store_id)
    with session_factory() as session:
        SqlAlchemyOrderRepository(session).upsert(order)
        session.commit()

    created = _created_event(order)
    priority_changed = _priority_event(order)

    with session_factory() as session:
        repository = SqlAlchemyEventRepository(session)
        first_seq, first_inserted = repository.append(created)
        session.commit()
    assert first_seq > 0
    assert first_inserted is True

    with session_factory() as session:
        repository = SqlAlchemyEventRepository(session)
        replay_seq, replay_inserted = repository.append(created)
        assert replay_seq == first_seq
        assert replay_inserted is False

        with pytest.raises(IdempotencyConflict) as content_error:
            repository.append(
                _created_event(order, event_id=uuid4()).model_copy(
                    update={"idempotency_key": created.idempotency_key}
                )
            )
        assert content_error.value.code == "idempotency_conflict"

        with pytest.raises(IdempotencyConflict) as version_error:
            repository.append(
                created.model_copy(
                    update={
                        "event_id": uuid4(),
                        "idempotency_key": "different-key-same-version",
                    }
                )
            )
        assert version_error.value.code == "event_version_conflict"

        second_seq, second_inserted = repository.append(priority_changed)
        session.commit()
    assert second_seq > first_seq
    assert second_inserted is True

    with session_factory() as session:
        repository = SqlAlchemyEventRepository(session)
        replay = repository.replay_since(after_seq=0, store_id=store_id)
        assert [seq for seq, _ in replay] == [first_seq, second_seq]
        assert replay[0][1].event_id == created.event_id
        assert replay[0][1].event_type == EventType.ORDER_CREATED
        assert replay[0][1].actor == created.actor
        assert replay[1][1].event_id == priority_changed.event_id
        assert replay[1][1].event_type == EventType.ORDER_PRIORITY_CHANGED

        resumed = repository.replay_since(after_seq=first_seq, store_id=store_id)
        assert [seq for seq, _ in resumed] == [second_seq]
        assert repository.latest_seq(store_id=store_id) == second_seq
        assert repository.latest_seq(store_id=uuid4()) == 0
        with pytest.raises(DomainValidationError):
            repository.replay_since(after_seq=0, limit=0)


def test_idempotency_unit_of_work_commits_and_rolls_back_atomically(
    database_engine: Engine,
    session_factory: sessionmaker[Session],
) -> None:
    store_id = uuid4()
    _insert_store(database_engine, store_id)
    rolled_back_order = _order(store_id=store_id)
    rolled_back_event = _created_event(rolled_back_order)
    rollback_key = f"rollback-key-{uuid4().hex}"
    commit_key = f"commit-key-{uuid4().hex}"

    with (
        pytest.raises(RuntimeError, match="force rollback"),
        SqlAlchemyOrderUnitOfWork(session_factory) as uow,
    ):
        uow.orders.upsert(rolled_back_order)
        uow.events.append(rolled_back_event)
        uow.idempotency.add(
            principal_id="dispatcher-rollback",
            endpoint="POST /api/v1/orders",
            idempotency_key=rollback_key,
            request_hash="a" * 64,
            status_code=201,
            response_json={"id": str(rolled_back_order.id)},
            created_at=BASE_TIME,
        )
        raise RuntimeError("force rollback")

    with session_factory() as session:
        assert _count_orders(database_engine, rolled_back_order.id) == 0
        assert session.get(EventRow, rolled_back_event.event_id) is None
        assert (
            session.scalar(
                select(func.count())
                .select_from(IdempotencyRecordRow)
                .where(IdempotencyRecordRow.idempotency_key == rollback_key)
            )
            == 0
        )

    committed_order = _order(store_id=store_id, created_at=BASE_TIME + timedelta(minutes=5))
    committed_event = _created_event(committed_order)
    with SqlAlchemyOrderUnitOfWork(session_factory) as uow:
        uow.orders.upsert(committed_order)
        uow.events.append(committed_event)
        uow.idempotency.add(
            principal_id="dispatcher-commit",
            endpoint="POST /api/v1/orders",
            idempotency_key=commit_key,
            request_hash="b" * 64,
            status_code=201,
            response_json={"id": str(committed_order.id)},
            created_at=BASE_TIME,
        )
        record = uow.idempotency.get(
            principal_id="dispatcher-commit",
            endpoint="POST /api/v1/orders",
            idempotency_key=commit_key,
        )
        assert record is not None
        assert record.status_code == 201
        assert record.response_json == {"id": str(committed_order.id)}

    with session_factory() as session:
        assert _count_orders(database_engine, committed_order.id) == 1
        stored = SqlAlchemyIdempotencyRepository(session).get(
            principal_id="dispatcher-commit",
            endpoint="POST /api/v1/orders",
            idempotency_key=commit_key,
        )
        assert stored is not None
        assert stored.request_hash == "b" * 64
        assert stored.created_at == BASE_TIME

        with (
            pytest.raises(IntegrityError),
            SqlAlchemyOrderUnitOfWork(session_factory) as duplicate_uow,
        ):
            duplicate_uow.idempotency.add(
                principal_id="dispatcher-commit",
                endpoint="POST /api/v1/orders",
                idempotency_key=commit_key,
                request_hash="b" * 64,
                status_code=201,
                response_json={"id": str(committed_order.id)},
                created_at=BASE_TIME,
            )

    inactive = SqlAlchemyOrderUnitOfWork(session_factory)
    with pytest.raises(RuntimeError, match="not active"):
        _ = inactive.orders


__all__ = []
