"""Alembic environment using the canonical persistence metadata."""

from __future__ import annotations

import os
from logging.config import fileConfig
from typing import Any

from alembic import context
from dispatchiq_persistence.models import Base
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def include_object(
    object_: Any,
    name: str,
    type_: str,
    reflected: bool,
    compare_to: Any,
) -> bool:
    """Keep PostGIS extension-owned catalog tables out of schema autogeneration."""
    return not (type_ == "table" and reflected and compare_to is None and name == "spatial_ref_sys")


def _database_url() -> str:
    configured = config.attributes.get("database_url") or os.environ.get("DATABASE_URL")
    if configured:
        database_url = str(configured)
    else:
        database_url = config.get_main_option("sqlalchemy.url")
        if not database_url:
            raise RuntimeError(
                "Set DATABASE_URL or sqlalchemy.url before running database migrations"
            )

    url = make_url(database_url)
    if url.drivername == "postgresql":
        url = url.set(drivername="postgresql+psycopg")
    return url.render_as_string(hide_password=False)


def run_migrations_offline() -> None:
    """Run migrations without creating a DBAPI connection."""
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        include_object=include_object,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations using the configured connection or a new engine."""
    supplied_connection: Any = config.attributes.get("connection")
    if supplied_connection is not None:
        context.configure(
            connection=supplied_connection,
            target_metadata=target_metadata,
            compare_type=True,
            include_object=include_object,
        )
        with context.begin_transaction():
            context.run_migrations()
        return

    connectable = create_engine(_database_url(), poolclass=NullPool)
    try:
        with connectable.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                compare_type=True,
                include_object=include_object,
            )
            with context.begin_transaction():
                context.run_migrations()
    finally:
        connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
