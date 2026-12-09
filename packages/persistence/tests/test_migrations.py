from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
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
    "stores",
}


def _config(database_url: str) -> Config:
    config = Config(str(ALEMBIC_CONFIG))
    config.attributes["database_url"] = database_url
    return config


def test_migration_up_down_up_round_trip(migrated_database: str) -> None:
    config = _config(migrated_database)
    command.downgrade(config, "base")
    command.upgrade(config, "head")

    from dispatchiq_persistence.db import create_database_engine

    engine = create_database_engine(migrated_database)
    try:
        assert set(inspect(engine).get_table_names()) >= EXPECTED_TABLES
    finally:
        engine.dispose()
