"""Integration tests for API re-plan enqueue, worker execution, and result reads."""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from dispatchiq_api.dependencies import get_current_principal
from dispatchiq_api.main import create_app
from dispatchiq_api.services.orders import ORDERS_CREATE_ENDPOINT
from dispatchiq_api.services.plans import REPLAN_ENDPOINT
from dispatchiq_api.settings import APISettings
from dispatchiq_core.geo import Bounds
from dispatchiq_core.models import Principal, UserRole
from dispatchiq_persistence.db import create_database_engine, create_session_factory
from dispatchiq_persistence.models import (
    AssignmentRow,
    EventRow,
    IdempotencyRecordRow,
    JobRow,
    OrderRow,
    PlanRow,
    RiderRow,
    StoreRow,
)
from dispatchiq_persistence.repositories.plans import (
    SqlAlchemyDispatchUnitOfWork,
    SqlAlchemyPlanRepository,
)
from dispatchiq_worker.handlers import RoutingJobHandler
from dispatchiq_worker.main import REPLAN_JOB_TYPE
from dispatchiq_worker.plan_handler import PlanHandler
from dispatchiq_worker.runner import WorkerRunner
from dispatchiq_worker.travel_time import InMemoryTravelTimeProvider
from fastapi import FastAPI
from fastapi.testclient import TestClient
from geoalchemy2.elements import WKTElement
from sqlalchemy import delete, select
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
ALEMBIC_CONFIG = REPOSITORY_ROOT / "infra" / "db" / "alembic.ini"
DEFAULT_TEST_DATABASE_URL = "postgresql+psycopg://dispatchiq@127.0.0.1:55432/dispatchiq_test"
UTC_NOW = datetime(2026, 12, 8, 12, 0, 1, tzinfo=UTC)
BASE_TIME = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
PRINCIPAL_ACTOR = "integration-dispatch-dispatcher"
BOUNDS = Bounds(
    min_latitude=29.9,
    min_longitude=31.1,
    max_latitude=30.2,
    max_longitude=31.4,
)


class FixedClock:
    def __init__(self, now: datetime = UTC_NOW) -> None:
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
            "API worker handoff integration tests require a local PostgreSQL database "
            "named 'dispatchiq_test'; refusing to run against any other target."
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


def _wire_time(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _principal() -> Principal:
    return Principal(
        actor_id=PRINCIPAL_ACTOR,
        roles=frozenset({UserRole.DISPATCHER}),
        expires_at=datetime(2026, 12, 9, 12, 0, tzinfo=UTC),
    )


def _bind_principal(app: FastAPI, principal: Principal) -> None:
    def _override_principal() -> Principal:
        return principal

    app.dependency_overrides[get_current_principal] = _override_principal


def _insert_store(engine: Engine, store_id: UUID) -> None:
    with Session(engine) as session, session.begin():
        session.add(
            StoreRow(
                id=store_id,
                name="Synthetic handoff store",
                location=WKTElement("POINT(31.2357 30.0444)", srid=4326),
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
                current_location=WKTElement("POINT(31.238 30.047)", srid=4326),
            )
        )
    return rider_id


def _order_payload(store_id: UUID) -> dict[str, object]:
    return {
        "store_id": str(store_id),
        "customer_location": {"type": "Point", "coordinates": [31.24, 30.05]},
        "created_at": _wire_time(BASE_TIME),
        "ready_at": _wire_time(BASE_TIME + timedelta(minutes=5)),
        "promised_by": _wire_time(BASE_TIME + timedelta(minutes=35)),
        "items": [
            {
                "sku": "SKU-1",
                "name": "Synthetic water",
                "quantity": 2,
                "unit_weight_g": 1500,
            }
        ],
        "weight_g": 3000,
        "priority": 1,
    }


def _build_worker(engine: Engine, clock: FixedClock) -> WorkerRunner:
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
        worker_id="api-handoff-worker",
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
        session.execute(
            delete(IdempotencyRecordRow).where(
                IdempotencyRecordRow.principal_id == PRINCIPAL_ACTOR,
                IdempotencyRecordRow.endpoint.in_([ORDERS_CREATE_ENDPOINT, REPLAN_ENDPOINT]),
            )
        )
        session.execute(delete(RiderRow).where(RiderRow.store_id == store_id))
        session.execute(delete(PlanRow).where(PlanRow.store_id == store_id))
        session.execute(delete(OrderRow).where(OrderRow.store_id == store_id))
        session.execute(delete(StoreRow).where(StoreRow.id == store_id))


def test_api_replan_hands_off_to_worker_and_exposes_plan_and_kpis(
    database_engine: Engine,
    migrated_database_url: str,
) -> None:
    store_id = uuid4()
    _insert_store(database_engine, store_id)
    try:
        rider_id = _insert_rider(database_engine, store_id)
        clock = FixedClock(UTC_NOW)
        app = create_app(
            settings=APISettings(app_env="test", database_url=migrated_database_url),
            clock=clock,
        )
        _bind_principal(app, _principal())
        run_token = uuid4().hex
        order_key = f"handoff-order-{run_token}"
        replan_key = f"handoff-replan-{run_token}"
        stale_key = f"handoff-stale-{run_token}"
        second_replan_key = f"handoff-replan-2-{run_token}"

        with TestClient(app) as client:
            created_order = client.post(
                "/api/v1/orders",
                json=_order_payload(store_id),
                headers={"Idempotency-Key": order_key},
            )
            assert created_order.status_code == 201
            order_id = UUID(created_order.json()["id"])

            empty_plan = client.get(
                "/api/v1/plan/current",
                params={"store_id": str(store_id)},
            )
            assert empty_plan.status_code == 200
            assert empty_plan.json()["status"] == "no_plan"
            assert empty_plan.json()["plan"] is None

            missing_key = client.post(
                "/api/v1/plan/replan",
                json={"store_id": str(store_id), "trigger": "manual_replan"},
            )
            assert missing_key.status_code == 422
            assert missing_key.headers["content-type"].startswith("application/problem+json")
            assert missing_key.json()["code"] == "validation_error"
            assert missing_key.json()["errors"][0]["field"] == "Idempotency-Key"

            accepted = client.post(
                "/api/v1/plan/replan",
                json={"store_id": str(store_id), "trigger": "manual_replan"},
                headers={"Idempotency-Key": replan_key},
            )
            assert accepted.status_code == 202
            accepted_body = accepted.json()
            assert accepted_body["status"] == "queued"
            assert accepted_body["store_id"] == str(store_id)
            assert accepted_body["expected_plan_version"] is None
            job_id = UUID(accepted_body["job_id"])

            replay = client.post(
                "/api/v1/plan/replan",
                json={"store_id": str(store_id), "trigger": "manual_replan"},
                headers={"Idempotency-Key": replan_key},
            )
            assert replay.status_code == 202
            assert replay.json() == accepted_body

            idempotency_conflict = client.post(
                "/api/v1/plan/replan",
                json={
                    "store_id": str(store_id),
                    "trigger": "manual_replan",
                    "expected_plan_version": 0,
                },
                headers={"Idempotency-Key": replan_key},
            )
            assert idempotency_conflict.status_code == 409
            assert idempotency_conflict.json()["code"] == "idempotency_conflict"

            stale_empty = client.post(
                "/api/v1/plan/replan",
                json={
                    "store_id": str(store_id),
                    "trigger": "manual_replan",
                    "expected_plan_version": 1,
                },
                headers={"Idempotency-Key": stale_key},
            )
            assert stale_empty.status_code == 409
            assert stale_empty.json()["code"] == "stale_plan_version"

            unknown_store = client.post(
                "/api/v1/plan/replan",
                json={"store_id": str(uuid4()), "trigger": "manual_replan"},
                headers={"Idempotency-Key": f"handoff-unknown-{run_token}"},
            )
            assert unknown_store.status_code == 422
            assert unknown_store.json()["code"] == "unknown_store"

            queued_job = client.get(f"/api/v1/jobs/{job_id}")
            assert queued_job.status_code == 200
            assert queued_job.json()["status"] == "queued"
            assert queued_job.json()["attempts"] == 0

            missing_job = client.get(f"/api/v1/jobs/{uuid4()}")
            assert missing_job.status_code == 404
            assert missing_job.json()["code"] == "job_not_found"

            worker = _build_worker(database_engine, clock)
            assert worker.run_once() is True
            assert worker.run_once() is False

            finished_job = client.get(f"/api/v1/jobs/{job_id}")
            assert finished_job.status_code == 200
            finished_body = finished_job.json()
            assert finished_body["status"] == "succeeded"
            assert finished_body["attempts"] == 1
            assert finished_body["error_code"] is None
            assert finished_body["result_plan_id"] is not None
            plan_one_id = UUID(finished_body["result_plan_id"])

            current = client.get(
                "/api/v1/plan/current",
                params={"store_id": str(store_id)},
            )
            assert current.status_code == 200
            current_body = current.json()
            assert current_body["status"] == "succeeded"
            assert current_body["server_time"] == "2026-12-08T12:00:01Z"
            plan_body = current_body["plan"]
            assert plan_body["id"] == str(plan_one_id)
            assert plan_body["store_id"] == str(store_id)
            assert plan_body["version"] == 1
            assert plan_body["trigger"] == "manual_replan"
            assert plan_body["status"] == "succeeded"
            assert plan_body["degraded"] is False
            assert plan_body["degraded_reason"] is None
            assert plan_body["solver_name"] == "nearest_available_rider"
            assert plan_body["solver_time_ms"] >= 0
            assert plan_body["objective"] is not None
            assert plan_body["unassigned_orders"] == []
            assert len(plan_body["assignments"]) == 1
            assignment = plan_body["assignments"][0]
            assert assignment["order_id"] == str(order_id)
            assert assignment["rider_id"] == str(rider_id)
            assert assignment["plan_id"] == str(plan_one_id)
            assert assignment["plan_version"] == 1

            kpi_params = {
                "from_utc": "2026-12-08T12:00:00Z",
                "to_utc": "2026-12-08T13:00:00Z",
                "store_id": str(store_id),
            }
            kpis = client.get("/api/v1/kpis", params=kpi_params)
            assert kpis.status_code == 200
            kpi_body = kpis.json()
            assert kpi_body["status"] == "ok"
            assert kpi_body["plan_version"] == 1
            assert kpi_body["total_orders"] == 1
            assert kpi_body["delivered_orders"] == 0
            assert kpi_body["late_orders"] == 0
            assert kpi_body["on_time_rate"] is None
            assert kpi_body["avg_lateness_s"] is None
            assert kpi_body["rider_utilization"] == pytest.approx(1.0)
            assert kpi_body["freshness_status"] == "fresh"
            assert kpi_body["generated_at"] == "2026-12-08T12:00:01Z"

            no_data = client.get(
                "/api/v1/kpis",
                params={**kpi_params, "plan_version": "2"},
            )
            assert no_data.status_code == 200
            no_data_body = no_data.json()
            assert no_data_body["status"] == "no_data"
            assert no_data_body["plan_version"] == 2
            assert no_data_body["total_orders"] == 0
            assert no_data_body["on_time_rate"] is None
            assert no_data_body["avg_lateness_s"] is None
            assert no_data_body["freshness_status"] == "missing"

            second_accepted = client.post(
                "/api/v1/plan/replan",
                json={
                    "store_id": str(store_id),
                    "trigger": "manual_replan",
                    "expected_plan_version": 1,
                },
                headers={"Idempotency-Key": second_replan_key},
            )
            assert second_accepted.status_code == 202
            second_body = second_accepted.json()
            assert second_body["status"] == "queued"
            assert second_body["expected_plan_version"] == 1
            second_job_id = UUID(second_body["job_id"])

            assert worker.run_once() is True
            assert worker.run_once() is False

            second_job = client.get(f"/api/v1/jobs/{second_job_id}")
            assert second_job.status_code == 200
            assert second_job.json()["status"] == "succeeded"
            plan_two_id = UUID(second_job.json()["result_plan_id"])
            assert plan_two_id != plan_one_id

            latest = client.get(
                "/api/v1/plan/current",
                params={"store_id": str(store_id)},
            )
            assert latest.status_code == 200
            latest_body = latest.json()
            assert latest_body["status"] == "succeeded"
            assert latest_body["plan"]["id"] == str(plan_two_id)
            assert latest_body["plan"]["version"] == 2

            any_store = client.get("/api/v1/plan/current")
            assert any_store.status_code == 200
            assert any_store.json()["plan"]["id"] == str(plan_two_id)

        with create_session_factory(database_engine)() as session:
            prior = SqlAlchemyPlanRepository(session).get_by_version(store_id, 1)
            assert prior is not None
            assert prior.id == plan_one_id
            assert prior.version == 1
            assert prior.created_at == UTC_NOW

            events = list(
                session.execute(
                    select(EventRow)
                    .where(EventRow.store_id == store_id)
                    .order_by(EventRow.stream_seq)
                ).scalars()
            )
            published = [event for event in events if event.event_type == "plan.published"]
            assert len(published) == 2
            assert {event.aggregate_id for event in published} == {
                plan_one_id,
                plan_two_id,
            }
            requested = [event for event in events if event.event_type == "plan.replan_requested"]
            assert {event.aggregate_id for event in requested} == {job_id, second_job_id}
            assert len(events) == 5
    finally:
        _cleanup(database_engine, store_id)
