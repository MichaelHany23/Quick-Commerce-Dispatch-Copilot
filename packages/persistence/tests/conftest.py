from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from dispatchiq_persistence.db import create_database_engine
from sqlalchemy import Engine
from sqlalchemy.engine import make_url

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
ALEMBIC_CONFIG = REPOSITORY_ROOT / "infra" / "db" / "alembic.ini"
DEFAULT_TEST_DATABASE_URL = "postgresql+psycopg://dispatchiq@127.0.0.1:55432/dispatchiq_test"


@pytest.fixture(scope="session")
def test_database_url() -> str:
    """Only allow destructive migration tests against the local dispatchiq_test DB."""
    database_url = os.environ.get("TEST_DATABASE_URL", DEFAULT_TEST_DATABASE_URL)
    parsed = make_url(database_url)
    if (
        parsed.drivername not in {"postgresql", "postgresql+psycopg"}
        or parsed.host not in {"localhost", "127.0.0.1", "::1"}
        or parsed.database != "dispatchiq_test"
    ):
        pytest.fail(
            "Persistence integration tests require a local PostgreSQL database named "
            "'dispatchiq_test'; refusing to run against any other target."
        )
    return database_url


def _alembic_config(database_url: str) -> Config:
    config = Config(str(ALEMBIC_CONFIG))
    config.attributes["database_url"] = database_url
    return config


@pytest.fixture(scope="session")
def migrated_database(test_database_url: str) -> Iterator[str]:
    command.upgrade(_alembic_config(test_database_url), "head")
    yield test_database_url


@pytest.fixture
def database_engine(migrated_database: str) -> Iterator[Engine]:
    engine = create_database_engine(migrated_database)
    yield engine
    engine.dispose()
