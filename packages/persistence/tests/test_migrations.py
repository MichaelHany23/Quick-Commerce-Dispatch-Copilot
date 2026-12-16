from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from dispatchiq_persistence.models import Base
from sqlalchemy import inspect

ALEMBIC_CONFIG = Path(__file__).resolve().parents[3] / "infra" / "db" / "alembic.ini"

EXPECTED_TABLES = {
    "assignments",
    "audit_log",
    "events",
    "forecasts",
    "idempotency_records",
    "jobs",
    "orders",
    "plans",
    "riders",
    "scenarios",
    "simulation_runs",
    "stores",
}

SIMULATION_RUN_LINKED_TABLES = ("stores", "riders", "orders", "events")


def _config(database_url: str) -> Config:
    config = Config(str(ALEMBIC_CONFIG))
    config.attributes["database_url"] = database_url
    return config


def test_alembic_revisions_and_metadata_define_simulation_runs() -> None:
    scripts = ScriptDirectory.from_config(Config(str(ALEMBIC_CONFIG)))
    revisions = [rev.revision for rev in scripts.walk_revisions("base", "heads")]
    assert revisions == ["0002_simulation_runs", "0001_initial_schema"]

    simulation_runs_table = Base.metadata.tables["simulation_runs"]
    assert set(simulation_runs_table.columns.keys()) == {
        "run_id",
        "config_version",
        "config_hash",
        "content_hash",
        "simulation_day",
        "seed",
        "scale",
        "geography_fixture_sha256",
        "store_count",
        "rider_count",
        "order_count",
        "event_count",
        "created_at",
    }

    for table_name in SIMULATION_RUN_LINKED_TABLES:
        table = Base.metadata.tables[table_name]
        column = table.columns["simulation_run_id"]
        assert column.nullable is True
        fks = [fk for fk in column.foreign_keys if fk.column.table.name == "simulation_runs"]
        assert len(fks) == 1
        assert fks[0].ondelete == "RESTRICT"
        assert f"ix_{table_name}_simulation_run_id" in {ix.name for ix in table.indexes}


def test_migration_up_down_up_round_trip(migrated_database: str) -> None:
    config = _config(migrated_database)
    command.downgrade(config, "base")
    command.upgrade(config, "head")

    from dispatchiq_persistence.db import create_database_engine

    engine = create_database_engine(migrated_database)
    try:
        inspector = inspect(engine)
        assert set(inspector.get_table_names()) >= EXPECTED_TABLES

        run_columns = {col["name"]: col for col in inspector.get_columns("simulation_runs")}
        assert set(run_columns) >= {
            "run_id",
            "config_version",
            "config_hash",
            "content_hash",
            "simulation_day",
            "seed",
            "scale",
            "geography_fixture_sha256",
            "store_count",
            "rider_count",
            "order_count",
            "event_count",
            "created_at",
        }
        assert run_columns["geography_fixture_sha256"]["nullable"] is True

        for table_name in SIMULATION_RUN_LINKED_TABLES:
            columns = {col["name"]: col for col in inspector.get_columns(table_name)}
            assert columns["simulation_run_id"]["nullable"] is True
            fks = [
                fk
                for fk in inspector.get_foreign_keys(table_name)
                if fk["constrained_columns"] == ["simulation_run_id"]
            ]
            assert len(fks) == 1
            assert fks[0]["referred_table"] == "simulation_runs"
            assert fks[0]["referred_columns"] == ["run_id"]
            assert fks[0]["options"].get("ondelete") == "RESTRICT"
            indexes = {ix["name"] for ix in inspector.get_indexes(table_name)}
            assert f"ix_{table_name}_simulation_run_id" in indexes
    finally:
        engine.dispose()
