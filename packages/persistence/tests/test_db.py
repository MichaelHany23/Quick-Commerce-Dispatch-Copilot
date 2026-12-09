from __future__ import annotations

import pytest
from dispatchiq_persistence.db import (
    check_database_ready,
    create_database_engine,
    create_session_factory,
)
from dispatchiq_persistence.unit_of_work import SqlAlchemyUnitOfWork
from sqlalchemy import Column, Integer, MetaData, Table, create_engine, select


def test_postgres_engine_requires_postgres_url() -> None:
    with pytest.raises(ValueError, match="PostgreSQL"):
        create_database_engine("sqlite://")


def test_readiness_probe_executes_simple_query() -> None:
    engine = create_engine("sqlite://")
    try:
        check_database_ready(engine)
    finally:
        engine.dispose()


def test_unit_of_work_commits_and_rolls_back() -> None:
    engine = create_engine("sqlite://")
    metadata = MetaData()
    values = Table("values_table", metadata, Column("value", Integer, primary_key=True))
    metadata.create_all(engine)
    session_factory = create_session_factory(engine)

    try:
        with SqlAlchemyUnitOfWork(session_factory) as uow:
            uow.session.execute(values.insert().values(value=1))

        with (
            pytest.raises(RuntimeError, match="rollback"),
            SqlAlchemyUnitOfWork(session_factory) as uow,
        ):
            uow.session.execute(values.insert().values(value=2))
            raise RuntimeError("rollback")

        with engine.connect() as connection:
            assert connection.execute(select(values.c.value)).scalars().all() == [1]
    finally:
        engine.dispose()


def test_unit_of_work_rejects_access_outside_context() -> None:
    engine = create_engine("sqlite://")
    uow = SqlAlchemyUnitOfWork(create_session_factory(engine))
    try:
        with pytest.raises(RuntimeError, match="not active"):
            _ = uow.session
    finally:
        engine.dispose()
