"""Integration tests for worker job execution, plan publishing, and stale retention."""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from dispatchiq_core.events import (
    AggregateType,
    EventEnvelope,
    EventType,
    PlanReplanRequestedPayload,
)
from dispatchiq_core.geo import Bounds
from dispatchiq_core.models import (
    ActorRef,
    ActorType,
    GeoPoint,
    ObjectiveBreakdown,
    OrderStatus,
    Plan,
    PlanStatus,
    TriggerType,
)
from dispatchiq_persistence.db import create_database_engine, create_session_factory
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
from dispatchiq_persistence.repositories.plans import (
    SqlAlchemyDispatchUnitOfWork,
    SqlAlchemyPlanRepository,
)
from dispatchiq_worker.handlers import RoutingJobHandler
from dispatchiq_worker.main import REPLAN_JOB_TYPE
from dispatchiq_worker.plan_handler import PlanHandler
from dispatchiq_worker.runner import WorkerRunner
from dispatchiq_worker.travel_time import InMemoryTravelTimeProvider
from geoalchemy2.elements import WKTElement
from sqlalchemy import delete, func, select
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
ALEMBIC_CONFIG = REPOSITORY_ROOT / "infra" / "db" / "alembic.ini"
DEFAULT_TEST_DATABASE_URL = "postgresql+psycopg://dispatchiq@127.0.0.1:55432/dispatchiq_test"
BASE_TIME = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
STORE_LOCATION = GeoPoint(latitude=30.0444, longitude=31.2357)
RIDER_LOCATION = GeoPoint(latitude=30.05, longitude=31.24)
CUSTOMER_LOCATION = GeoPoint(latitude=30.055, longitude=31.245)
BOUNDS = Bounds(
    min_latitude=29.9,
    min_longitude=31.1,
    max_latitude=30.2,
    max_longitude=31.4,
)


class FixedClock:
    def __init__(self, now: datetime = BASE_TIME) -> None:
        self.now = now

    def now_utc(self) -> datetime:
        return self.now


@pytest.fixture(scope="module")
def test_database_url() -> str:
    database_url = os.environ.get("TEST_DATABASE_URL", DEFAULT_TEST_DATABASE_URL)
    parsed = make_url(database_url)
    if (
        parsed.drivername not in {"postgresql", "postgresql+psycopg"}
        or parsed.host not in {"localhost", "127.0.0.1", "::1"}
        or parsed.database != "dispatchiq_test"
    ):
        pytest.fail(
            "Worker integration tests require a local PostgreSQL database named "
            "'dispatchiq_test'; refusing to run against any other target."
        )
    return database_url


@pytest.fixture(scope="module")
def migrated_database_url(test_database_url: str) -> Iterator[str]:
    config = Config(str(ALEMBIC_CONFIG))
    config.attributes["database_url"] = test_database_url
    command.upgrade(config, "head")
    yield test_database_url


@pytest.fixture
def database_engine(migrated_database_url: str) -> Iterator[Engine]:
    engine = create_database_engine(migrated_database_url)
    yield engine
    engine.dispose()


def _insert_store(engine: Engine, store_id: UUID) -> None:
    with Session(engine) as session, session.begin():
        session.add(
            StoreRow(
                id=store_id,
                name="Synthetic worker store",
                location=WKTElement(
                    f"POINT({STORE_LOCATION.longitude} {STORE_LOCATION.latitude})",
                    srid=4326,
                ),
                opens_at_local=datetime.strptime("08:00", "%H:%M").time(),
                closes_at_local=datetime.strptime("23:00", "%H:%M").time(),
                prep_time_s=300,
                timezone="Africa/Cairo",
            )
        )


def _insert_rider(engine: Engine, store_id: UUID) -> UUID:
    rider_id = uuid4()
    with Session(engine) as session, session.begin():
        session.add(
            RiderRow(
                id=rider_id,
                store_id=store_id,
                vehicle_type="scooter",
                max_orders=4,
                max_weight_g=10_000,
                shift_start=BASE_TIME - timedelta(hours=1),
                shift_end=BASE_TIME + timedelta(hours=6),
                status="available",
                current_location=WKTElement(
                    f"POINT({RIDER_LOCATION.longitude} {RIDER_LOCATION.latitude})",
                    srid=4326,
                ),
            )
        )
    return rider_id


def _insert_order(engine: Engine, store_id: UUID) -> UUID:
    order_id = uuid4()
    with Session(engine) as session, session.begin():
        session.add(
            OrderRow(
                id=order_id,
                store_id=store_id,
                customer_location=WKTElement(
                    f"POINT({CUSTOMER_LOCATION.longitude} {CUSTOMER_LOCATION.latitude})",
                    srid=4326,
                ),
                created_at=BASE_TIME - timedelta(minutes=2),
                ready_at=BASE_TIME + timedelta(minutes=3),
                promised_by=BASE_TIME + timedelta(minutes=33),
                items=[
                    {
                        "sku": "SKU-1",
                        "name": "Synthetic item",
                        "quantity": 1,
                        "unit_weight_g": 1000,
                    }
                ],
                weight_g=1000,
                status=OrderStatus.CREATED.value,
                priority=1,
                updated_at=BASE_TIME - timedelta(minutes=2),
            )
        )
    return order_id


def _create_job(
    engine: Engine,
    *,
    store_id: UUID,
    expected_plan_version: int | None,
    key: str,
    clock: FixedClock,
) -> UUID:
    with Session(engine) as session, session.begin():
        job, created = SqlAlchemyJobRepository(session, clock=clock).enqueue_replan(
            store_id=store_id,
            trigger=TriggerType.MANUAL_REPLAN,
            idempotency_key=key,
            expected_plan_version=expected_plan_version,
        )
        assert created is True
        SqlAlchemyEventRepository(session).append(
            EventEnvelope(
                event_id=uuid4(),
                schema_version=1,
                event_type=EventType.PLAN_REPLAN_REQUESTED,
                aggregate_type=AggregateType.PLAN,
                aggregate_id=job.id,
                aggregate_version=1,
                occurred_at=job.created_at,
                received_at=job.created_at,
                idempotency_key=f"replan-request-{job.id}",
                actor=ActorRef(type=ActorType.USER, id="dispatcher-1"),
                payload=PlanReplanRequestedPayload(
                    job_id=job.id,
                    store_id=store_id,
                    trigger=TriggerType.MANUAL_REPLAN,
                    expected_plan_version=expected_plan_version,
                ).model_dump(mode="json"),
            )
        )
    return job.id


def _publish_empty_plan(
    engine: Engine,
    *,
    store_id: UUID,
    version: int,
    expected_version: int,
    clock: FixedClock,
) -> UUID:
    plan = Plan(
        id=uuid4(),
        store_id=store_id,
        version=version,
        created_at=clock.now,
        trigger=TriggerType.SCHEDULED,
        status=PlanStatus.SUCCEEDED,
        solver_name="nearest_available_rider",
        solver_time_ms=1,
        objective=ObjectiveBreakdown(
            lateness_s=0,
            travel_time_s=0,
            unassigned_count=0,
            workload_imbalance_s=0,
            total_cost=0,
        ),
        input_event_watermark=0,
    )
    with Session(engine) as session, session.begin():
        SqlAlchemyPlanRepository(session).publish_next(
            plan,
            expected_version=expected_version,
        )
    return plan.id


def _build_worker(
    engine: Engine,
    *,
    clock: FixedClock,
) -> WorkerRunner:
    session_factory = create_session_factory(engine)

    def uow_factory() -> SqlAlchemyDispatchUnitOfWork:
        return SqlAlchemyDispatchUnitOfWork(session_factory, clock=clock)

    handler = PlanHandler(
        unit_of_work_factory=uow_factory,
        clock=clock,
        travel_time_provider=InMemoryTravelTimeProvider(bounds=BOUNDS),
        solver_timeout_ms=6000,
    )
    return WorkerRunner(
        unit_of_work_factory=uow_factory,
        handler=RoutingJobHandler({REPLAN_JOB_TYPE: handler}),
        worker_id="integration-worker",
        lease_seconds=30,
        poll_interval_s=1,
    )


def _cleanup(engine: Engine, store_id: UUID) -> None:
    with Session(engine) as session, session.begin():
        plan_ids = list(
            session.execute(select(PlanRow.id).where(PlanRow.store_id == store_id)).scalars()
        )
        if plan_ids:
            session.execute(delete(AssignmentRow).where(AssignmentRow.plan_id.in_(plan_ids)))
        session.execute(delete(JobRow).where(JobRow.store_id == store_id))
        session.execute(delete(EventRow).where(EventRow.store_id == store_id))
        session.execute(delete(RiderRow).where(RiderRow.store_id == store_id))
        session.execute(delete(PlanRow).where(PlanRow.store_id == store_id))
        session.execute(delete(OrderRow).where(OrderRow.store_id == store_id))
        session.execute(delete(StoreRow).where(StoreRow.id == store_id))


def test_worker_publishes_immutable_plan_and_completes_job(
    database_engine: Engine,
) -> None:
    store_id = uuid4()
    _insert_store(database_engine, store_id)
    try:
        rider_id = _insert_rider(database_engine, store_id)
        order_id = _insert_order(database_engine, store_id)
        clock = FixedClock(BASE_TIME)
        job_id = _create_job(
            database_engine,
            store_id=store_id,
            expected_plan_version=None,
            key=f"worker-plan-{uuid4().hex}",
            clock=clock,
        )
        runner = _build_worker(database_engine, clock=clock)
        assert runner.run_once() is True
        assert runner.run_once() is False

        with Session(database_engine) as session:
            job_row = session.get(JobRow, job_id)
            assert job_row is not None
            assert job_row.status == PlanStatus.SUCCEEDED.value
            assert job_row.attempts == 1
            assert job_row.result_plan_id is not None
            assert job_row.error_code is None
            assert job_row.lease_owner is None

            plan_row = session.get(PlanRow, job_row.result_plan_id)
            assert plan_row is not None
            assert plan_row.store_id == store_id
            assert plan_row.version == 1
            assert plan_row.is_current is True
            assert plan_row.status == PlanStatus.SUCCEEDED.value
            assert plan_row.trigger == TriggerType.MANUAL_REPLAN.value
            assert plan_row.solver_name == "nearest_available_rider"
            assert plan_row.solver_time_ms >= 0

            current_rows = list(
                session.execute(
                    select(PlanRow).where(
                        PlanRow.store_id == store_id,
                        PlanRow.is_current.is_(True),
                    )
                ).scalars()
            )
            assert [row.id for row in current_rows] == [plan_row.id]

            assignments = list(
                session.execute(
                    select(AssignmentRow).where(AssignmentRow.plan_id == plan_row.id)
                ).scalars()
            )
            assert len(assignments) == 1
            assert assignments[0].order_id == order_id
            assert assignments[0].rider_id == rider_id

            published_events = list(
                session.execute(
                    select(EventRow)
                    .where(
                        EventRow.event_type == EventType.PLAN_PUBLISHED.value,
                        EventRow.aggregate_id == plan_row.id,
                    )
                    .order_by(EventRow.stream_seq)
                ).scalars()
            )
            assert len(published_events) == 1
            event = published_events[0]
            assert event.aggregate_type == AggregateType.PLAN.value
            assert event.aggregate_version == 1
            assert event.store_id == store_id
            assert event.actor_json == {"type": "worker", "id": "integration-worker"}
            assert event.payload["plan_id"] == str(plan_row.id)
            assert event.payload["version"] == 1
            assert event.payload["status"] == PlanStatus.SUCCEEDED.value

            replan_events = list(
                session.execute(
                    select(EventRow).where(
                        EventRow.event_type == EventType.PLAN_REPLAN_REQUESTED.value,
                        EventRow.aggregate_id == job_id,
                    )
                ).scalars()
            )
            assert len(replan_events) == 1
            assert plan_row.input_event_watermark >= replan_events[0].stream_seq

            plan_count = session.scalar(
                select(func.count()).select_from(PlanRow).where(PlanRow.store_id == store_id)
            )
            assert plan_count == 1
    finally:
        _cleanup(database_engine, store_id)


def test_stale_jobs_fail_explicitly_and_retain_current_plan(
    database_engine: Engine,
) -> None:
    store_id = uuid4()
    _insert_store(database_engine, store_id)
    try:
        _insert_rider(database_engine, store_id)
        _insert_order(database_engine, store_id)
        clock = FixedClock(BASE_TIME)
        runner = _build_worker(database_engine, clock=clock)

        # Case 1: job queued when no plan existed (null expected version); a plan
        # is published before the worker executes it.
        job_with_null_expected = _create_job(
            database_engine,
            store_id=store_id,
            expected_plan_version=None,
            key=f"stale-null-{uuid4().hex}",
            clock=clock,
        )
        version_one_id = _publish_empty_plan(
            database_engine,
            store_id=store_id,
            version=1,
            expected_version=0,
            clock=clock,
        )

        # Case 2: job queued against version 1; version 2 is published first.
        job_with_stale_version = _create_job(
            database_engine,
            store_id=store_id,
            expected_plan_version=1,
            key=f"stale-version-{uuid4().hex}",
            clock=clock,
        )
        version_two_id = _publish_empty_plan(
            database_engine,
            store_id=store_id,
            version=2,
            expected_version=1,
            clock=clock,
        )

        assert runner.run_once() is True
        assert runner.run_once() is True
        assert runner.run_once() is False

        with Session(database_engine) as session:
            for job_id in (job_with_null_expected, job_with_stale_version):
                job_row = session.get(JobRow, job_id)
                assert job_row is not None
                assert job_row.status == PlanStatus.FAILED.value
                assert job_row.error_code == "stale_plan_version"
                assert job_row.error_detail is not None
                assert job_row.result_plan_id is None
                assert job_row.attempts == 1

            current_rows = list(
                session.execute(
                    select(PlanRow).where(
                        PlanRow.store_id == store_id,
                        PlanRow.is_current.is_(True),
                    )
                ).scalars()
            )
            assert [row.id for row in current_rows] == [version_two_id]

            prior_plan = session.get(PlanRow, version_one_id)
            assert prior_plan is not None
            assert prior_plan.version == 1
            assert prior_plan.is_current is False

            plan_count = session.scalar(
                select(func.count()).select_from(PlanRow).where(PlanRow.store_id == store_id)
            )
            assert plan_count == 2

            published_count = session.scalar(
                select(func.count())
                .select_from(EventRow)
                .where(
                    EventRow.store_id == store_id,
                    EventRow.event_type == EventType.PLAN_PUBLISHED.value,
                )
            )
            assert published_count == 0
    finally:
        _cleanup(database_engine, store_id)
