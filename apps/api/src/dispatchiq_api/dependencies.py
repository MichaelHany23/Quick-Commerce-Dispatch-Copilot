"""FastAPI dependency providers for the orders and dispatch runtime."""

from __future__ import annotations

from datetime import timedelta
from typing import Annotated, cast

from dispatchiq_core.models import Principal, UserRole
from dispatchiq_core.ports import Clock
from dispatchiq_persistence.repositories.orders import SqlAlchemyOrderUnitOfWork
from dispatchiq_persistence.repositories.plans import SqlAlchemyDispatchUnitOfWork
from fastapi import Depends, Request
from sqlalchemy.orm import Session, sessionmaker

from dispatchiq_api.services.orders import (
    OrderService,
    OrderUnitOfWorkFactory,
)
from dispatchiq_api.services.plans import (
    DispatchService,
    DispatchUnitOfWorkFactory,
)


class ProblemError(Exception):
    """Typed HTTP problem raised before a service is invoked."""

    def __init__(self, *, status: int, code: str, title: str, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.code = code
        self.title = title
        self.detail = detail


def local_demo_principal(clock: Clock) -> Principal:
    """Return the synthetic local-only dispatcher principal for explicit local demo mode."""
    return Principal(
        actor_id="local-demo-dispatcher",
        roles=frozenset({UserRole.DISPATCHER}),
        store_ids=None,
        expires_at=clock.now_utc() + timedelta(days=1),
    )


def get_current_principal(request: Request) -> Principal:
    """Deny requests unless LOCAL_DEMO_AUTH is explicitly enabled with APP_ENV=local."""
    settings = getattr(request.app.state, "settings", None)
    if settings is not None and settings.local_demo_auth:
        if settings.app_env != "local":
            raise ValueError("LOCAL_DEMO_AUTH can only be enabled when APP_ENV=local")
        return local_demo_principal(get_clock(request))
    raise ProblemError(
        status=401,
        code="unauthenticated",
        title="Unauthenticated",
        detail="Authentication is required.",
    )


def get_clock(request: Request) -> Clock:
    """Return the application UTC clock from app state."""
    clock = getattr(request.app.state, "clock", None)
    if clock is None:
        raise RuntimeError("Clock dependency is not configured")
    return cast(Clock, clock)


def get_order_unit_of_work_factory(request: Request) -> OrderUnitOfWorkFactory:
    """Build a per-transaction order unit of work using the app session factory."""
    session_factory = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        raise RuntimeError("Database session factory is not configured")
    factory = cast(sessionmaker[Session], session_factory)
    return lambda: SqlAlchemyOrderUnitOfWork(factory)


def get_order_service(
    unit_of_work_factory: Annotated[
        OrderUnitOfWorkFactory, Depends(get_order_unit_of_work_factory)
    ],
    clock: Annotated[Clock, Depends(get_clock)],
) -> OrderService:
    """Construct the order application service for a request."""
    return OrderService(unit_of_work_factory=unit_of_work_factory, clock=clock)


def get_dispatch_unit_of_work_factory(request: Request) -> DispatchUnitOfWorkFactory:
    """Build a per-transaction dispatch unit of work using the app session factory."""
    session_factory = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        raise RuntimeError("Database session factory is not configured")
    factory = cast(sessionmaker[Session], session_factory)
    clock = get_clock(request)
    return lambda: SqlAlchemyDispatchUnitOfWork(factory, clock=clock)


def get_dispatch_service(
    unit_of_work_factory: Annotated[
        DispatchUnitOfWorkFactory, Depends(get_dispatch_unit_of_work_factory)
    ],
    clock: Annotated[Clock, Depends(get_clock)],
) -> DispatchService:
    """Construct the dispatch application service for a request."""
    return DispatchService(unit_of_work_factory=unit_of_work_factory, clock=clock)


__all__ = [
    "ProblemError",
    "get_clock",
    "get_current_principal",
    "get_dispatch_service",
    "get_dispatch_unit_of_work_factory",
    "get_order_service",
    "get_order_unit_of_work_factory",
    "local_demo_principal",
]
