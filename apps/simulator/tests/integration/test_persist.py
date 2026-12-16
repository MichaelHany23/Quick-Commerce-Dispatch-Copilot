from __future__ import annotations

import json
import os
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from uuid import UUID

import pytest
from alembic import command
from alembic.config import Config
from dispatchiq_core.models import Order
from dispatchiq_persistence.db import create_database_engine, create_session_factory
from dispatchiq_persistence.models import (
    EventRow,
    OrderRow,
    RiderRow,
    SimulationRunRow,
    StoreRow,
)
from dispatchiq_persistence.simulation_runs import (
    AcceptedCounts,
    SimulationRunConflictError,
    SimulationRunRepository,
)
from dispatchiq_simulator.cli import main
from dispatchiq_simulator.config import load_config
from dispatchiq_simulator.generate import generate_scenario
from dispatchiq_simulator.persist import persist_scenario_to_database
from sqlalchemy import Engine, delete, func, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
ALEMBIC_CONFIG = REPOSITORY_ROOT / "infra" / "db" / "alembic.ini"
DEFAULT_TEST_DATABASE_URL = "postgresql+psycopg://dispatchiq@127.0.0.1:55432/dispatchiq_test"
SIMULATION_DAY = date(2026, 12, 13)


@pytest.fixture(scope="module")
def test_database_url() -> str:
    """Only allow database integration tests against the local dispatchiq_test DB."""
    database_url = os.environ.get("TEST_DATABASE_URL", DEFAULT_TEST_DATABASE_URL)
    parsed = make_url(database_url)
    if (
        parsed.drivername not in {"postgresql", "postgresql+psycopg"}
        or parsed.host not in {"localhost", "127.0.0.1", "::1"}
        or parsed.database != "dispatchiq_test"
    ):
        pytest.fail(
            "Simulator persistence integration tests require a local PostgreSQL database "
            "named 'dispatchiq_test'; refusing to run against any other target."
        )
    return database_url


@pytest.fixture(scope="module")
def migrated_database(test_database_url: str) -> Iterator[str]:
    config = Config(str(ALEMBIC_CONFIG))
    config.attributes["database_url"] = test_database_url
    command.upgrade(config, "head")
    yield test_database_url


@pytest.fixture
def database_engine(migrated_database: str) -> Iterator[Engine]:
    engine = create_database_engine(migrated_database)
    yield engine
    engine.dispose()


def _cleanup_run(engine: Engine, run_id: UUID) -> None:
    with Session(engine) as session, session.begin():
        session.execute(delete(EventRow).where(EventRow.simulation_run_id == run_id))
        session.execute(delete(OrderRow).where(OrderRow.simulation_run_id == run_id))
        session.execute(delete(RiderRow).where(RiderRow.simulation_run_id == run_id))
        session.execute(delete(StoreRow).where(StoreRow.simulation_run_id == run_id))
        session.execute(delete(SimulationRunRow).where(SimulationRunRow.run_id == run_id))


def test_persist_retry_conflict_and_replay_from_generated_scenario(
    migrated_database: str,
    database_engine: Engine,
) -> None:
    config = load_config()
    scenario = generate_scenario(config, SIMULATION_DAY, seed=701, scale="small")
    _cleanup_run(database_engine, scenario.run_id)
    try:
        first = persist_scenario_to_database(scenario, config, database_url=migrated_database)
        assert first.status == "loaded"
        assert first.accepted == AcceptedCounts(
            stores=len(scenario.stores),
            riders=len(scenario.riders),
            orders=len(scenario.orders),
            events=len(scenario.events),
        )

        retry = persist_scenario_to_database(scenario, config, database_url=migrated_database)
        assert retry.status == "already_loaded"
        assert retry.accepted == first.accepted

        with Session(database_engine) as session:
            assert session.scalar(
                select(func.count())
                .select_from(StoreRow)
                .where(StoreRow.simulation_run_id == scenario.run_id)
            ) == len(scenario.stores)
            assert session.scalar(
                select(func.count())
                .select_from(RiderRow)
                .where(RiderRow.simulation_run_id == scenario.run_id)
            ) == len(scenario.riders)
            assert session.scalar(
                select(func.count())
                .select_from(OrderRow)
                .where(OrderRow.simulation_run_id == scenario.run_id)
            ) == len(scenario.orders)
            assert session.scalar(
                select(func.count())
                .select_from(EventRow)
                .where(EventRow.simulation_run_id == scenario.run_id)
            ) == len(scenario.events)

        # Keep run metadata and order/event contracts valid while changing store content.
        modified_store = scenario.stores[0].model_copy(update={"name": "Modified Store Name"})
        conflicting = replace(scenario, stores=(modified_store, *scenario.stores[1:]))
        with pytest.raises(SimulationRunConflictError):
            persist_scenario_to_database(conflicting, config, database_url=migrated_database)

        repository = SimulationRunRepository(create_session_factory(database_engine))
        replayed = repository.get_run(scenario.run_id)
        assert replayed is not None
        assert replayed.run_id == scenario.run_id
        assert {store.id for store in replayed.stores} == {store.id for store in scenario.stores}
        assert {rider.id for rider in replayed.riders} == {rider.id for rider in scenario.riders}
        assert {order.id for order in replayed.orders} == {order.id for order in scenario.orders}
        assert replayed.events == scenario.events
    finally:
        _cleanup_run(database_engine, scenario.run_id)


def test_atomic_rejection_persists_zero_rows_in_database(
    migrated_database: str,
    database_engine: Engine,
) -> None:
    config = load_config()
    scenario = generate_scenario(config, SIMULATION_DAY, seed=703, scale="small")
    target = scenario.orders[0]
    bad_order = Order.model_construct(
        id=target.id,
        store_id=target.store_id,
        customer_location=target.customer_location,
        created_at=target.created_at,
        ready_at=target.ready_at,
        promised_by=target.created_at + timedelta(minutes=5),
        items=target.items,
        weight_g=target.weight_g,
        status=target.status,
        priority=target.priority,
    )
    bad_scenario = replace(scenario, orders=(bad_order, *scenario.orders[1:]))
    _cleanup_run(database_engine, scenario.run_id)
    try:
        result = persist_scenario_to_database(bad_scenario, config, database_url=migrated_database)
        assert result.status == "rejected"
        assert result.accepted == AcceptedCounts(stores=0, riders=0, orders=0, events=0)
        assert len(result.rejected) > 0

        with Session(database_engine) as session:
            assert session.get(SimulationRunRow, scenario.run_id) is None
            for model in (StoreRow, RiderRow, OrderRow, EventRow):
                assert (
                    session.scalar(
                        select(func.count())
                        .select_from(model)
                        .where(model.simulation_run_id == scenario.run_id)
                    )
                    == 0
                )
    finally:
        _cleanup_run(database_engine, scenario.run_id)


def test_cli_load_mode_persists_and_retries_against_database(
    migrated_database: str,
    database_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config = load_config()
    scenario = generate_scenario(config, SIMULATION_DAY, seed=704, scale="small")
    monkeypatch.setenv("DATABASE_URL", migrated_database)
    _cleanup_run(database_engine, scenario.run_id)
    try:
        assert (
            main(
                [
                    "--day",
                    SIMULATION_DAY.isoformat(),
                    "--seed",
                    "704",
                    "--scale",
                    "small",
                    "--mode",
                    "load",
                ]
            )
            == 0
        )
        first_payload = json.loads(capsys.readouterr().out)
        assert first_payload["run_id"] == str(scenario.run_id)
        assert first_payload["status"] == "loaded"
        assert first_payload["rejected"] == []

        assert (
            main(
                [
                    "--day",
                    SIMULATION_DAY.isoformat(),
                    "--seed",
                    "704",
                    "--scale",
                    "small",
                    "--mode",
                    "load",
                ]
            )
            == 0
        )
        retry_payload = json.loads(capsys.readouterr().out)
        assert retry_payload["run_id"] == str(scenario.run_id)
        assert retry_payload["status"] == "already_loaded"
        assert retry_payload["accepted"] == first_payload["accepted"]
    finally:
        _cleanup_run(database_engine, scenario.run_id)
