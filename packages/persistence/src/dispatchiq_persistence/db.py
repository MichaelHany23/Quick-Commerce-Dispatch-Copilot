"""PostgreSQL engine, session-factory, and readiness lifecycle."""

from __future__ import annotations

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker


def create_database_engine(
    database_url: str,
    *,
    pool_size: int = 5,
    max_overflow: int = 10,
    pool_timeout_s: int = 30,
) -> Engine:
    """Create a pooled PostgreSQL engine with connection health checks."""
    url = make_url(database_url)
    if url.drivername not in {"postgresql", "postgresql+psycopg"}:
        raise ValueError("database_url must use PostgreSQL")
    if not url.host or not url.database:
        raise ValueError("database_url must include a host and database name")
    if pool_size <= 0 or max_overflow < 0 or pool_timeout_s <= 0:
        raise ValueError(
            "pool_size and pool_timeout_s must be positive; max_overflow cannot be negative"
        )

    if url.drivername == "postgresql":
        url = url.set(drivername="postgresql+psycopg")
    return create_engine(
        url,
        pool_pre_ping=True,
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_timeout=pool_timeout_s,
    )


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create non-expiring sessions bound to the supplied engine."""
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def check_database_ready(engine: Engine) -> None:
    """Probe the database; connection/query failures are deliberately propagated."""
    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))


__all__ = ["check_database_ready", "create_database_engine", "create_session_factory"]
