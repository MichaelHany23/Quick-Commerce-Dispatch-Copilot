"""FastAPI dependency providers for the orders and dispatch runtime."""

from __future__ import annotations

from datetime import timedelta
from typing import Annotated, cast

from dispatchiq_core.models import Principal, UserRole
from dispatchiq_core.ports import Clock
from dispatchiq_persistence.repositories.forecasts import SqlAlchemyForecastUnitOfWork
from dispatchiq_persistence.repositories.operations import SqlAlchemyOperationsUnitOfWork
from dispatchiq_persistence.repositories.orders import SqlAlchemyOrderUnitOfWork
from dispatchiq_persistence.repositories.plans import SqlAlchemyDispatchUnitOfWork
from fastapi import Depends, Request
from sqlalchemy.orm import Session, sessionmaker

from dispatchiq_api.auth import (
    ADMIN_ROLES,
    DISPATCHER_ROLES,
    VIEWER_ROLES,
    AuthenticationError,
    JWTConfig,
    require_roles,
    verify_access_token,
)
from dispatchiq_api.services.copilot import (
    CopilotUnitOfWork,
    CopilotUnitOfWorkFactory,
    CopilotWorkflowService,
)
from dispatchiq_api.services.forecast import ForecastService, ForecastUnitOfWorkFactory
from dispatchiq_api.services.operations import (
    AdminSettingsService,
    OperationsService,
    OperationsUnitOfWorkFactory,
    ScenarioService,
)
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


_DEMO_ROLE_MAP: dict[str, UserRole] = {
    "viewer": UserRole.VIEWER,
    "dispatcher": UserRole.DISPATCHER,
    "admin": UserRole.ADMIN,
}


def local_demo_principal(
    clock: Clock,
    *,
    demo_role_header: str | None = None,
) -> Principal:
    """Return the synthetic local-only principal for explicit local demo mode."""
    role = UserRole.DISPATCHER
    if demo_role_header is not None and demo_role_header.strip():
        normalized = demo_role_header.strip().lower()
        resolved = _DEMO_ROLE_MAP.get(normalized)
        if resolved is None:
            raise ProblemError(
                status=422,
                code="validation_error",
                title="Validation failed",
                detail="X-Demo-Role must be one of: viewer, dispatcher, admin.",
            )
        role = resolved

    return Principal(
        actor_id=f"local-demo-{role.value}",
        roles=frozenset({role}),
        store_ids=None,
        expires_at=clock.now_utc() + timedelta(days=1),
    )


def get_current_principal(request: Request) -> Principal:
    """Authenticate caller via signed HS256 JWT or guarded local-only demo mode."""
    settings = getattr(request.app.state, "settings", None)
    auth_header = request.headers.get("Authorization")
    if auth_header is not None:
        scheme, _, token = auth_header.partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            raise ProblemError(
                status=401,
                code="unauthenticated",
                title="Unauthenticated",
                detail="Authorization header must use Bearer token format.",
            )
        if settings is None or not settings.jwt_secret:
            raise ProblemError(
                status=401,
                code="unauthenticated",
                title="Unauthenticated",
                detail="JWT authentication is not configured.",
            )
        jwt_config = JWTConfig(
            secret=settings.jwt_secret,
            issuer=settings.jwt_issuer,
            audience=settings.jwt_audience,
            max_ttl_s=settings.jwt_max_ttl_s,
        )
        try:
            return verify_access_token(
                token.strip(), config=jwt_config, now=get_clock(request).now_utc()
            )
        except AuthenticationError as exc:
            raise ProblemError(
                status=401,
                code="unauthenticated",
                title="Unauthenticated",
                detail=exc.detail,
            ) from exc

    if settings is not None and settings.local_demo_auth:
        if settings.app_env != "local":
            raise ValueError("LOCAL_DEMO_AUTH can only be enabled when APP_ENV=local")
        return local_demo_principal(
            get_clock(request),
            demo_role_header=request.headers.get("X-Demo-Role"),
        )
    raise ProblemError(
        status=401,
        code="unauthenticated",
        title="Unauthenticated",
        detail="Authentication is required.",
    )


def require_viewer_principal(
    principal: Annotated[Principal, Depends(get_current_principal)],
) -> Principal:
    """Require any authenticated workspace role (viewer, dispatcher, or admin)."""
    return require_roles(principal, VIEWER_ROLES)


def require_dispatcher_principal(
    principal: Annotated[Principal, Depends(get_current_principal)],
) -> Principal:
    """Require dispatcher or admin role for operational mutations."""
    return require_roles(principal, DISPATCHER_ROLES)


def require_admin_principal(
    principal: Annotated[Principal, Depends(get_current_principal)],
) -> Principal:
    """Require admin role for privileged administrative operations."""
    return require_roles(principal, ADMIN_ROLES)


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


def get_operations_unit_of_work_factory(request: Request) -> OperationsUnitOfWorkFactory:
    """Build a per-transaction operations unit of work using the app session factory."""
    session_factory = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        raise RuntimeError("Database session factory is not configured")
    factory = cast(sessionmaker[Session], session_factory)
    return lambda: SqlAlchemyOperationsUnitOfWork(factory)


def get_operations_service(
    unit_of_work_factory: Annotated[
        OperationsUnitOfWorkFactory, Depends(get_operations_unit_of_work_factory)
    ],
    clock: Annotated[Clock, Depends(get_clock)],
) -> OperationsService:
    """Construct the T10 operational service for a request."""
    return OperationsService(unit_of_work_factory=unit_of_work_factory, clock=clock)


def get_scenario_service(request: Request) -> ScenarioService:
    """Return the app-scoped isolated what-if scenario service."""
    service = getattr(request.app.state, "scenario_service", None)
    if service is None:
        service = ScenarioService(clock=get_clock(request))
        request.app.state.scenario_service = service
    return cast(ScenarioService, service)


def get_admin_settings_service(request: Request) -> AdminSettingsService:
    """Return the app-scoped admin settings service."""
    service = getattr(request.app.state, "admin_settings_service", None)
    if service is None:
        service = AdminSettingsService(clock=get_clock(request))
        request.app.state.admin_settings_service = service
    return cast(AdminSettingsService, service)


def get_forecast_unit_of_work_factory(request: Request) -> ForecastUnitOfWorkFactory:
    """Build a per-transaction forecast unit of work using the app session factory."""
    session_factory = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        raise RuntimeError("Database session factory is not configured")
    factory = cast(sessionmaker[Session], session_factory)
    return lambda: SqlAlchemyForecastUnitOfWork(factory)


def get_forecast_service(
    unit_of_work_factory: Annotated[
        ForecastUnitOfWorkFactory, Depends(get_forecast_unit_of_work_factory)
    ],
    clock: Annotated[Clock, Depends(get_clock)],
) -> ForecastService:
    """Construct the M05 forecast read service for a request."""
    return ForecastService(unit_of_work_factory=unit_of_work_factory, clock=clock)


def get_copilot_service(request: Request) -> CopilotWorkflowService:
    """Return the app-scoped C04 copilot workflow service."""
    service = getattr(request.app.state, "copilot_service", None)
    if service is None:
        uow_factory = cast(
            CopilotUnitOfWorkFactory,
            cast(object, get_operations_unit_of_work_factory(request)),
        )
        service = CopilotWorkflowService(
            unit_of_work_factory=uow_factory,
            clock=get_clock(request),
        )
        request.app.state.copilot_service = service
    return cast(CopilotWorkflowService, service)


__all__ = [
    "CopilotUnitOfWork",
    "ProblemError",
    "get_admin_settings_service",
    "get_clock",
    "get_copilot_service",
    "get_current_principal",
    "get_dispatch_service",
    "get_dispatch_unit_of_work_factory",
    "get_forecast_service",
    "get_forecast_unit_of_work_factory",
    "get_operations_service",
    "get_operations_unit_of_work_factory",
    "get_order_service",
    "get_order_unit_of_work_factory",
    "get_scenario_service",
    "local_demo_principal",
    "require_admin_principal",
    "require_dispatcher_principal",
    "require_viewer_principal",
]
