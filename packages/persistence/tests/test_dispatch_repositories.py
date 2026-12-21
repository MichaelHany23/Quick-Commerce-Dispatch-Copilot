"""Repository tests for immutable plans, async jobs, riders, and KPI reads."""

from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, time, timedelta
from uuid import UUID, uuid4

import pytest
from dispatchiq_core.errors import (
    DomainValidationError,
    IdempotencyConflict,
    InvalidTransition,
    StaleVersion,
)
from dispatchiq_core.events import (
    AggregateType,
    EventEnvelope,
    EventType,
    OrderDeliveredPayload,
    PlanReplanRequestedPayload,
)
from dispatchiq_core.models import (
    ActorRef,
    ActorType,
    Assignment,
    AssignmentExplanation,
    DegradedReason,
    GeoPoint,
    ObjectiveBreakdown,
    OrderStatus,
    Plan,
    PlanStatus,
    RiderCapacity,
    RiderStatus,
    TriggerType,
    UnassignedOrderReason,
)
from dispatchiq_persistence.db import create_session_factory
from dispatchiq_persistence.models import (
    AssignmentRow,
    EventRow,
    JobRow,
    OrderRow,
    PlanRow,
    RiderRow,
    StoreRow,
)
from dispatchiq_persistence.repositories.events import SqlAlchemyEventRepository
from dispatchiq_persistence.repositories.jobs import SqlAlchemyJobRepository
from dispatchiq_persistence.repositories.kpis import SqlAlchemyKPIRepository
from dispatchiq_persistence.repositories.plans import SqlAlchemyPlanRepository
from dispatchiq_persistence.repositories.riders import SqlAlchemyRiderRepository
from geoalchemy2.elements import WKTElement
from sqlalchemy import delete, func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

BASE_TIME = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
STORE_LOCATION = GeoPoint(latitude=30.0444, longitude=31.2357)
RIDER_LOCATION = GeoPoint(latitude=30.0500, longitude=31.2400)
CUSTOMER_LOCATION = GeoPoint(latitude=30.0555, longitude=31.2455)


class MutableClock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def now_utc(self) -> datetime:
        return self.now


@pytest.fixture
def session_factory(database_engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(database_engine)


@pytest.fixture(autouse=True)
def _clean_jobs(database_engine: Engine) -> Iterator[None]:
    with Session(database_engine) as session, session.begin():
        session.execute(delete(JobRow))
    yield
    with Session(database_engine) as session, session.begin():
        session.execute(delete(JobRow))


def _insert_store(engine: Engine, store_id: UUID) -> None:
    with Session(engine) as session, session.begin():
        session.add(
            StoreRow(
                id=store_id,
                name="Dispatch repository test store",
                location=WKTElement(
                    f"POINT({STORE_LOCATION.longitude} {STORE_LOCATION.latitude})",
                    srid=4326,
                ),
                opens_at_local=time(8),
                closes_at_local=time(23),
                prep_time_s=300,
                timezone="Africa/Cairo",
            )
        )


def _insert_rider(
    engine: Engine,
    store_id: UUID,
    *,
    rider_id: UUID | None = None,
    status: RiderStatus = RiderStatus.AVAILABLE,
    location: GeoPoint = RIDER_LOCATION,
) -> UUID:
    resolved_id = rider_id or uuid4()
    with Session(engine) as session, session.begin():
        session.add(
            RiderRow(
                id=resolved_id,
                store_id=store_id,
                vehicle_type="scooter",
                max_orders=3,
                max_weight_g=10_000,
                shift_start=BASE_TIME - timedelta(hours=1),
                shift_end=BASE_TIME + timedelta(hours=6),
                status=status.value,
                current_location=WKTElement(
                    f"POINT({location.longitude} {location.latitude})",
                    srid=4326,
                ),
            )
        )
    return resolved_id


def _insert_order(
    engine: Engine,
    store_id: UUID,
    *,
    order_id: UUID | None = None,
    status: OrderStatus = OrderStatus.CREATED,
    created_at: datetime = BASE_TIME,
) -> UUID:
    resolved_id = order_id or uuid4()
    with Session(engine) as session, session.begin():
        session.add(
            OrderRow(
                id=resolved_id,
                store_id=store_id,
                customer_location=WKTElement(
                    f"POINT({CUSTOMER_LOCATION.longitude} {CUSTOMER_LOCATION.latitude})",
                    srid=4326,
                ),
                created_at=created_at,
                ready_at=created_at + timedelta(minutes=5),
                promised_by=created_at + timedelta(minutes=35),
                items=[
                    {
                        "sku": "SKU-1",
                        "name": "Synthetic item",
                        "quantity": 1,
                        "unit_weight_g": 1000,
                    }
                ],
                weight_g=1000,
                status=status.value,
                priority=1,
                updated_at=created_at,
            )
        )
    return resolved_id


def _plan(
    *,
    store_id: UUID,
    version: int,
    plan_id: UUID | None = None,
    status: PlanStatus = PlanStatus.SUCCEEDED,
    degraded_reason: DegradedReason | None = None,
    assignments: tuple[tuple[UUID, UUID], ...] = (),
    unassigned: tuple[UnassignedOrderReason, ...] = (),
    created_at: datetime = BASE_TIME,
) -> Plan:
    resolved_id = plan_id or uuid4()
    assignment_models = tuple(
        Assignment(
            plan_id=resolved_id,
            plan_version=version,
            order_id=order_id,
            rider_id=rider_id,
            sequence=index,
            planned_pickup_at=created_at,
            planned_delivery_at=created_at + timedelta(minutes=10),
            explanation=AssignmentExplanation(
                marginal_cost_s=120,
                next_best_rider_id=None,
                slack_s=300,
                binding_constraints=("promised_by",),
            ),
        )
        for index, (order_id, rider_id) in enumerate(assignments, start=1)
    )
    return Plan(
        id=resolved_id,
        store_id=store_id,
        version=version,
        created_at=created_at,
        trigger=TriggerType.MANUAL_REPLAN,
        status=status,
        solver_name="nearest_available_rider",
        solver_time_ms=42,
        objective=ObjectiveBreakdown(
            lateness_s=0,
            travel_time_s=120,
            unassigned_count=len(unassigned),
            workload_imbalance_s=0,
            total_cost=len(unassigned) * 100_000 + 120,
        ),
        degraded_reason=degraded_reason,
        input_event_watermark=7,
        assignments=assignment_models,
        unassigned_orders=unassigned,
    )


def _cleanup(engine: Engine, store_id: UUID) -> None:
    with Session(engine) as session, session.begin():
        plan_ids = list(
            session.execute(select(PlanRow.id).where(PlanRow.store_id == store_id)).scalars()
        )
        if plan_ids:
            session.execute(delete(AssignmentRow).where(AssignmentRow.plan_id.in_(plan_ids)))
        session.execute(delete(EventRow).where(EventRow.store_id == store_id))
        session.execute(delete(JobRow).where(JobRow.store_id == store_id))
        session.execute(delete(RiderRow).where(RiderRow.store_id == store_id))
        session.execute(delete(PlanRow).where(PlanRow.store_id == store_id))
        session.execute(delete(OrderRow).where(OrderRow.store_id == store_id))
        session.execute(delete(StoreRow).where(StoreRow.id == store_id))


def test_plan_publish_is_immutable_monotonic_and_round_trips(
    database_engine: Engine,
    session_factory: sessionmaker[Session],
) -> None:
    store_id = uuid4()
    _insert_store(database_engine, store_id)
    try:
        rider_id = _insert_rider(database_engine, store_id)
        order_id = _insert_order(database_engine, store_id)
        unassigned = UnassignedOrderReason(
            order_id=uuid4(),
            reason_code="no_available_rider",
            detail="Order was not assigned.",
        )
        v1 = _plan(
            store_id=store_id,
            version=1,
            assignments=((order_id, rider_id),),
            unassigned=(unassigned,),
        )
        with session_factory() as session, session.begin():
            repo = SqlAlchemyPlanRepository(session)
            published_v1 = repo.publish_next(v1, expected_version=0)
            assert published_v1.id == v1.id
            assert repo.get_current(store_id) == v1
            assert repo.get_by_version(store_id, 1) == v1

        v2 = _plan(
            store_id=store_id,
            version=2,
            status=PlanStatus.DEGRADED,
            degraded_reason=DegradedReason.HEURISTIC_FALLBACK,
            created_at=BASE_TIME + timedelta(minutes=1),
        )
        with session_factory() as session, session.begin():
            repo = SqlAlchemyPlanRepository(session)
            repo.publish_next(v2, expected_version=1)
            assert repo.get_current(store_id) == v2
            # Earlier published plan remains immutable and readable by version.
            assert repo.get_by_version(store_id, 1) == v1

        with session_factory() as session:
            current_rows = list(
                session.execute(
                    select(PlanRow).where(
                        PlanRow.store_id == store_id,
                        PlanRow.is_current.is_(True),
                    )
                ).scalars()
            )
            assert [row.version for row in current_rows] == [2]

        stale = _plan(store_id=store_id, version=1)
        with session_factory() as session, pytest.raises(StaleVersion) as exc_info:
            SqlAlchemyPlanRepository(session).publish_next(stale, expected_version=0)
        assert exc_info.value.code == "stale_plan_version"

        with session_factory() as session, pytest.raises(DomainValidationError):
            SqlAlchemyPlanRepository(session).publish_next(
                _plan(store_id=store_id, version=3),
                expected_version=1,
            )
    finally:
        _cleanup(database_engine, store_id)


def test_replan_enqueue_is_idempotent_and_conflicts_on_parameter_change(
    database_engine: Engine,
    session_factory: sessionmaker[Session],
) -> None:
    store_id = uuid4()
    _insert_store(database_engine, store_id)
    try:
        clock = MutableClock(BASE_TIME)
        key = f"job-key-{uuid4().hex}"
        with session_factory() as session, session.begin():
            repo = SqlAlchemyJobRepository(session, clock=clock)
            first, created = repo.enqueue_replan(
                store_id=store_id,
                trigger=TriggerType.MANUAL_REPLAN,
                idempotency_key=key,
                expected_plan_version=None,
            )
            assert created is True
            assert first.status == PlanStatus.QUEUED

            replay, replayed_created = repo.enqueue_replan(
                store_id=store_id,
                trigger=TriggerType.MANUAL_REPLAN,
                idempotency_key=key,
                expected_plan_version=None,
            )
            assert replayed_created is False
            assert replay.id == first.id
            assert repo.get(first.id) == first

        with pytest.raises(IdempotencyConflict), session_factory() as session, session.begin():
            SqlAlchemyJobRepository(session, clock=clock).enqueue_replan(
                store_id=store_id,
                trigger=TriggerType.MANUAL_REPLAN,
                idempotency_key=key,
                expected_plan_version=0,
            )

        event = EventEnvelope(
            event_id=uuid4(),
            schema_version=1,
            event_type=EventType.PLAN_REPLAN_REQUESTED,
            aggregate_type=AggregateType.PLAN,
            aggregate_id=first.id,
            aggregate_version=1,
            occurred_at=BASE_TIME,
            received_at=BASE_TIME,
            idempotency_key=f"event-key-{uuid4().hex}",
            actor=ActorRef(type=ActorType.USER, id="dispatcher-1"),
            payload=PlanReplanRequestedPayload(
                job_id=first.id,
                store_id=store_id,
                trigger=TriggerType.MANUAL_REPLAN,
                expected_plan_version=None,
            ).model_dump(mode="json"),
        )
        with session_factory() as session, session.begin():
            SqlAlchemyEventRepository(session).append(event)
        with session_factory() as session:
            assert (
                SqlAlchemyJobRepository(session).get_trigger(first.id) == TriggerType.MANUAL_REPLAN
            )
    finally:
        _cleanup(database_engine, store_id)


def test_worker_claim_lease_expiry_heartbeat_and_completion(
    database_engine: Engine,
    session_factory: sessionmaker[Session],
) -> None:
    store_id = uuid4()
    _insert_store(database_engine, store_id)
    try:
        clock = MutableClock(BASE_TIME)
        key = f"lease-key-{uuid4().hex}"
        with session_factory() as session, session.begin():
            job, _ = SqlAlchemyJobRepository(session, clock=clock).enqueue_replan(
                store_id=store_id,
                trigger=TriggerType.MANUAL_REPLAN,
                idempotency_key=key,
                expected_plan_version=0,
            )

        with session_factory() as session, session.begin():
            claim_a = SqlAlchemyJobRepository(session, clock=clock).claim_next(
                worker_id="worker-a",
                lease_seconds=10,
            )
        assert claim_a is not None
        assert claim_a.id == job.id
        assert claim_a.status == PlanStatus.RUNNING
        assert claim_a.attempts == 1

        with session_factory() as session:
            assert (
                SqlAlchemyJobRepository(session, clock=clock).claim_next(
                    worker_id="worker-b",
                    lease_seconds=10,
                )
                is None
            )

        # Heartbeat extends the lease; another worker still cannot claim.
        clock.now = BASE_TIME + timedelta(seconds=6)
        with session_factory() as session, session.begin():
            assert SqlAlchemyJobRepository(session, clock=clock).heartbeat(
                job_id=job.id,
                worker_id="worker-a",
                lease_seconds=10,
            )
        clock.now = BASE_TIME + timedelta(seconds=12)
        with session_factory() as session:
            assert (
                SqlAlchemyJobRepository(session, clock=clock).claim_next(
                    worker_id="worker-b",
                    lease_seconds=10,
                )
                is None
            )

        # Let the extended lease expire; a new worker reclaims the job.
        clock.now = BASE_TIME + timedelta(seconds=20)
        with session_factory() as session, session.begin():
            reclaimed = SqlAlchemyJobRepository(session, clock=clock).claim_next(
                worker_id="worker-b",
                lease_seconds=10,
            )
        assert reclaimed is not None
        assert reclaimed.id == job.id
        assert reclaimed.attempts == 2

        with pytest.raises(InvalidTransition), session_factory() as session, session.begin():
            SqlAlchemyJobRepository(session, clock=clock).complete(
                job_id=job.id,
                worker_id="worker-a",
                status=PlanStatus.SUCCEEDED,
                result_plan_id=uuid4(),
            )

        # An expired lease cannot be completed; reclaiming assigns a fresh owner.
        clock.now = BASE_TIME + timedelta(seconds=31)
        with pytest.raises(InvalidTransition), session_factory() as session, session.begin():
            SqlAlchemyJobRepository(session, clock=clock).complete(
                job_id=job.id,
                worker_id="worker-b",
                status=PlanStatus.FAILED,
                error_code="lease_expired",
            )

        with session_factory() as session, session.begin():
            final_claim = SqlAlchemyJobRepository(session, clock=clock).claim_next(
                worker_id="worker-c",
                lease_seconds=10,
            )
        assert final_claim is not None
        assert final_claim.attempts == 3

        with session_factory() as session, session.begin():
            completed = SqlAlchemyJobRepository(session, clock=clock).complete(
                job_id=job.id,
                worker_id="worker-c",
                status=PlanStatus.FAILED,
                error_code="plan_generation_failed",
                error_detail="Synthetic failure.",
            )
        assert completed.status == PlanStatus.FAILED
        assert completed.error_code == "plan_generation_failed"
        assert completed.attempts == 3
        with session_factory() as session:
            row = session.get(JobRow, job.id)
            assert row is not None
            assert row.lease_owner is None
            assert row.lease_expires_at is None
    finally:
        _cleanup(database_engine, store_id)


def test_concurrent_workers_do_not_double_claim_jobs(
    database_engine: Engine,
    session_factory: sessionmaker[Session],
) -> None:
    store_id = uuid4()
    _insert_store(database_engine, store_id)
    try:
        clock = MutableClock(BASE_TIME)
        with session_factory() as session, session.begin():
            repo = SqlAlchemyJobRepository(session, clock=clock)
            for index in range(4):
                repo.enqueue_replan(
                    store_id=store_id,
                    trigger=TriggerType.MANUAL_REPLAN,
                    idempotency_key=f"concurrent-{uuid4().hex}-{index}",
                    expected_plan_version=None,
                )

        def _claim(worker_index: int) -> UUID | None:
            with session_factory() as session, session.begin():
                claimed = SqlAlchemyJobRepository(session, clock=clock).claim_next(
                    worker_id=f"concurrent-worker-{worker_index}",
                    lease_seconds=30,
                )
                return claimed.id if claimed is not None else None

        with ThreadPoolExecutor(max_workers=4) as pool:
            claimed_ids = list(pool.map(_claim, range(4)))

        assert None not in claimed_ids
        assert len(set(claimed_ids)) == 4

        with session_factory() as session:
            running = session.scalar(
                select(func.count())
                .select_from(JobRow)
                .where(JobRow.store_id == store_id, JobRow.status == PlanStatus.RUNNING.value)
            )
            assert running == 4
    finally:
        _cleanup(database_engine, store_id)


def test_rider_and_kpi_reads(
    database_engine: Engine,
    session_factory: sessionmaker[Session],
) -> None:
    store_id = uuid4()
    _insert_store(database_engine, store_id)
    try:
        rider_id = _insert_rider(database_engine, store_id)
        delivered_order_id = _insert_order(database_engine, store_id)
        open_order_id = _insert_order(
            database_engine,
            store_id,
            created_at=BASE_TIME + timedelta(minutes=5),
        )
        with session_factory() as session:
            rider_repo = SqlAlchemyRiderRepository(session)
            assert rider_repo.get_store(store_id) is not None
            rider = rider_repo.get(rider_id)
            assert rider is not None
            assert rider.status == RiderStatus.AVAILABLE

        with session_factory() as session, session.begin():
            updated = SqlAlchemyRiderRepository(session).update_capacity(
                rider_id,
                RiderCapacity(max_orders=5, max_weight_g=12_000),
            )
            assert updated.capacity.max_orders == 5
        with session_factory() as session, session.begin():
            updated_status = SqlAlchemyRiderRepository(session).update_status(
                rider_id,
                RiderStatus.UNAVAILABLE,
            )
            assert updated_status.status == RiderStatus.UNAVAILABLE

        plan = _plan(
            store_id=store_id,
            version=1,
            assignments=((delivered_order_id, rider_id),),
        )
        with session_factory() as session, session.begin():
            SqlAlchemyPlanRepository(session).publish_next(plan, expected_version=0)
            # Mark the first order delivered and record its delivered event.
            order_row = session.get(OrderRow, delivered_order_id)
            assert order_row is not None
            order_row.status = OrderStatus.DELIVERED.value
            order_row.updated_at = BASE_TIME + timedelta(minutes=40)
            event = EventEnvelope(
                event_id=uuid4(),
                schema_version=1,
                event_type=EventType.ORDER_DELIVERED,
                aggregate_type=AggregateType.ORDER,
                aggregate_id=delivered_order_id,
                aggregate_version=1,
                occurred_at=BASE_TIME + timedelta(minutes=40),
                received_at=BASE_TIME + timedelta(minutes=40),
                idempotency_key=f"delivered-{uuid4().hex}",
                actor=ActorRef(type=ActorType.WORKER, id="worker-1"),
                payload=OrderDeliveredPayload(
                    order_id=delivered_order_id,
                    rider_id=rider_id,
                    plan_id=plan.id,
                    delivered_at=BASE_TIME + timedelta(minutes=40),
                ).model_dump(mode="json"),
            )
            SqlAlchemyEventRepository(session).append(event)

        with session_factory() as session:
            window = SqlAlchemyKPIRepository(session).load_window(
                from_utc=BASE_TIME,
                to_utc=BASE_TIME + timedelta(hours=1),
                store_id=store_id,
                plan_version=None,
            )
        assert {order.order_id for order in window.orders} == {
            delivered_order_id,
            open_order_id,
        }
        delivered = next(order for order in window.orders if order.order_id == delivered_order_id)
        assert delivered.status == OrderStatus.DELIVERED
        assert delivered.delivered_at == BASE_TIME + timedelta(minutes=40)
        assert window.current_plan_version == 1
        assert window.assigned_rider_count == 1
        assert window.total_rider_count == 1

        with session_factory() as session:
            filtered = SqlAlchemyKPIRepository(session).load_window(
                from_utc=BASE_TIME,
                to_utc=BASE_TIME + timedelta(hours=1),
                store_id=store_id,
                plan_version=1,
            )
        assert {order.order_id for order in filtered.orders} == {delivered_order_id}
    finally:
        _cleanup(database_engine, store_id)


def test_no_plan_returns_none_and_plan_version_validation(
    database_engine: Engine,
    session_factory: sessionmaker[Session],
) -> None:
    store_id = uuid4()
    _insert_store(database_engine, store_id)
    try:
        with session_factory() as session:
            repo = SqlAlchemyPlanRepository(session)
            assert repo.get_current(store_id) is None
            with pytest.raises(DomainValidationError):
                repo.get_by_version(store_id, 0)
    finally:
        _cleanup(database_engine, store_id)


__all__: list[str] = []
