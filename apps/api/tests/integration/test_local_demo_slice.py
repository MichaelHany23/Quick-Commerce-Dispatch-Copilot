"""End-to-end T08 local demo slice integration test against local dispatchiq_test."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from uuid import UUID

import pytest
from alembic import command
from alembic.config import Config
from dispatchiq_api.main import create_app
from dispatchiq_api.routers import stream as stream_router
from dispatchiq_api.settings import APISettings
from dispatchiq_persistence.db import create_database_engine, create_session_factory
from dispatchiq_persistence.models import (
    AssignmentRow,
    EventRow,
    JobRow,
    OrderRow,
    PlanRow,
    RiderRow,
    SimulationRunRow,
    StoreRow,
)
from dispatchiq_simulator.config import load_config
from dispatchiq_simulator.generate import generate_scenario
from dispatchiq_simulator.seed_demo import seed_demo
from dispatchiq_worker.main import build_runner
from dispatchiq_worker.settings import WorkerSettings
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
ALEMBIC_CONFIG = REPOSITORY_ROOT / "infra" / "db" / "alembic.ini"
DEFAULT_TEST_DATABASE_URL = "postgresql+psycopg://dispatchiq@127.0.0.1:55432/dispatchiq_test"
DEMO_DAY = date(2026, 12, 13)
DEMO_DECISION_TIME = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)
DEMO_SEED = 1234
DEMO_SCALE = "small"


class _FixedClock:
    def __init__(self, now: datetime) -> None:
        self._now = now

    def now_utc(self) -> datetime:
        return self._now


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
            "Local demo integration test requires local PostgreSQL database "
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


def _cleanup_demo_run(engine: Engine, run_id: UUID, store_ids: list[UUID]) -> None:
    with Session(engine) as session, session.begin():
        plan_ids = list(
            session.execute(select(PlanRow.id).where(PlanRow.store_id.in_(store_ids)))
            .scalars()
            .all()
        )
        job_ids = list(
            session.execute(select(JobRow.id).where(JobRow.store_id.in_(store_ids))).scalars().all()
        )
        if plan_ids:
            session.execute(delete(AssignmentRow).where(AssignmentRow.plan_id.in_(plan_ids)))
            session.execute(
                delete(EventRow).where(
                    EventRow.aggregate_type == "plan",
                    EventRow.aggregate_id.in_(plan_ids),
                )
            )
        if job_ids:
            session.execute(
                delete(EventRow).where(
                    EventRow.aggregate_type == "plan",
                    EventRow.aggregate_id.in_(job_ids),
                )
            )
        session.execute(delete(JobRow).where(JobRow.store_id.in_(store_ids)))
        session.execute(delete(PlanRow).where(PlanRow.store_id.in_(store_ids)))
        session.execute(delete(EventRow).where(EventRow.simulation_run_id == run_id))
        session.execute(delete(OrderRow).where(OrderRow.simulation_run_id == run_id))
        session.execute(delete(RiderRow).where(RiderRow.simulation_run_id == run_id))
        session.execute(delete(StoreRow).where(StoreRow.simulation_run_id == run_id))
        session.execute(delete(SimulationRunRow).where(SimulationRunRow.run_id == run_id))


def test_local_demo_seed_worker_api_and_stream_slice(
    migrated_database_url: str,
    database_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = load_config()
    demo_clock = _FixedClock(DEMO_DECISION_TIME)
    scenario = generate_scenario(config, DEMO_DAY, seed=DEMO_SEED, scale=DEMO_SCALE)
    store_ids = [store.id for store in scenario.stores]
    primary_store_id = store_ids[0]
    _cleanup_demo_run(database_engine, scenario.run_id, store_ids)
    try:
        # 1. Seed twice to verify idempotency.
        first_seed = seed_demo(
            config,
            DEMO_DAY,
            seed=DEMO_SEED,
            scale=DEMO_SCALE,
            database_url=migrated_database_url,
            clock=demo_clock,
        )
        assert first_seed.load.status == "loaded"
        assert len(first_seed.replan_jobs) == len(store_ids)
        assert all(job.created for job in first_seed.replan_jobs)

        second_seed = seed_demo(
            config,
            DEMO_DAY,
            seed=DEMO_SEED,
            scale=DEMO_SCALE,
            database_url=migrated_database_url,
            clock=demo_clock,
        )
        assert second_seed.load.status == "already_loaded"
        assert all(not job.created for job in second_seed.replan_jobs)

        # Record stream cursor before the worker publishes plans.
        with Session(database_engine) as session:
            before_seq = session.scalar(
                select(EventRow.stream_seq)
                .where(EventRow.store_id == primary_store_id)
                .order_by(EventRow.stream_seq.desc())
                .limit(1)
            )
        assert before_seq is not None

        # 2. Run worker with explicit bounds and in-memory travel-time provider.
        worker_env = {
            "DATABASE_URL": migrated_database_url,
            "WORKER_ID": "t08-smoke-worker",
            "DISPATCH_BOUNDS_MIN_LATITUDE": "30.0",
            "DISPATCH_BOUNDS_MIN_LONGITUDE": "31.2",
            "DISPATCH_BOUNDS_MAX_LATITUDE": "30.1",
            "DISPATCH_BOUNDS_MAX_LONGITUDE": "31.3",
        }
        worker_settings = WorkerSettings.from_env(worker_env)
        runner, worker_engine = build_runner(
            settings=worker_settings,
            environ=worker_env,
            clock=demo_clock,
        )
        try:
            for _ in store_ids:
                assert runner.run_once() is True
        finally:
            worker_engine.dispose()

        with Session(database_engine) as session:
            job_statuses = list(
                session.execute(select(JobRow.status).where(JobRow.store_id.in_(store_ids)))
                .scalars()
                .all()
            )
            assert len(job_statuses) == len(store_ids)
            assert all(status in {"succeeded", "degraded"} for status in job_statuses)

        # 3. Verify API endpoints with explicit local demo principal and CORS.
        api_settings = APISettings(
            app_env="local",
            database_url=migrated_database_url,
            local_demo_auth=True,
            cors_allowed_origins=("http://127.0.0.1:5173",),
        )
        app = create_app(settings=api_settings, clock=demo_clock)
        app.state.engine = database_engine
        app.state.session_factory = create_session_factory(database_engine)
        monkeypatch.setattr(stream_router, "POLL_INTERVAL_S", 0.05)

        client = TestClient(app)
        assert client.get("/health").status_code == 200
        ready = client.get("/ready")
        assert ready.status_code == 200
        assert ready.json() == {
            "status": "ready",
            "database": "ok",
            "worker_queue": "ok",
        }

        orders = client.get(f"/api/v1/orders?store_id={primary_store_id}")
        assert orders.status_code == 200
        assert len(orders.json()["items"]) > 0

        plan = client.get(f"/api/v1/plan/current?store_id={primary_store_id}")
        assert plan.status_code == 200
        plan_body = plan.json()
        assert plan_body["status"] in {"succeeded", "degraded"}
        assert plan_body["plan"]["version"] >= 1
        assert len(plan_body["plan"]["assignments"]) > 0

        kpis = client.get(
            "/api/v1/kpis",
            params={
                "from_utc": "2026-12-13T00:00:00Z",
                "to_utc": "2026-12-14T00:00:00Z",
                "store_id": str(primary_store_id),
            },
        )
        assert kpis.status_code == 200
        assert kpis.json()["status"] == "ok"
        assert kpis.json()["total_orders"] > 0

        with client.stream(
            "GET",
            f"/api/v1/stream?store_id={primary_store_id}",
            headers={"Last-Event-ID": str(before_seq)},
        ) as response:
            assert response.status_code == 200
            seen_plan_published = False
            for line in response.iter_lines():
                if line.startswith("data: "):
                    payload = json.loads(line.removeprefix("data: "))
                    if payload.get("event_type") == "plan.published":
                        seen_plan_published = True
                        break
            assert seen_plan_published is True
    finally:
        _cleanup_demo_run(database_engine, scenario.run_id, store_ids)
