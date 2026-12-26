"""FastAPI application factory, request IDs, and RFC 7807 error mapping."""

from __future__ import annotations

import logging
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID, uuid4

from dispatchiq_core.errors import DispatchIQError
from dispatchiq_core.ports import Clock
from dispatchiq_persistence.db import create_database_engine, create_session_factory
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import JSONResponse, Response

from dispatchiq_api.dependencies import ProblemError, get_clock, get_current_principal
from dispatchiq_api.routers.auth import router as auth_router
from dispatchiq_api.routers.copilot import router as copilot_router
from dispatchiq_api.routers.dispatch import router as dispatch_router
from dispatchiq_api.routers.forecast import router as forecast_router
from dispatchiq_api.routers.health import router as health_router
from dispatchiq_api.routers.metrics import router as metrics_router
from dispatchiq_api.routers.operations import router as operations_router
from dispatchiq_api.routers.orders import router as orders_router
from dispatchiq_api.routers.stream import router as stream_router
from dispatchiq_api.schemas import FieldError, ProblemDetails, build_openapi_spec
from dispatchiq_api.services.orders import SystemClock
from dispatchiq_api.settings import APISettings

logger = logging.getLogger(__name__)

_STATUS_BY_ERROR_CODE: dict[str, int] = {
    "validation_error": 422,
    "unknown_store": 422,
    "unreachable_location": 422,
    "out_of_bounds_location": 422,
    "unknown_entity": 404,
    "order_not_found": 404,
    "rider_not_found": 404,
    "scenario_not_found": 404,
    "job_not_found": 404,
    "forbidden": 403,
    "unauthenticated": 401,
    "idempotency_conflict": 409,
    "order_already_exists": 409,
    "event_version_conflict": 409,
    "invalid_transition": 409,
    "capacity_exceeded": 409,
    "stale_plan_version": 409,
    "proposal_expired": 409,
    "outside_shift": 409,
}
_TITLE_BY_STATUS: dict[int, str] = {
    400: "Bad request",
    401: "Unauthenticated",
    403: "Forbidden",
    404: "Not found",
    405: "Method not allowed",
    409: "Conflict",
    422: "Validation failed",
    429: "Too many requests",
    500: "Internal server error",
    503: "Service unavailable",
}


def _ensure_request_id(request: Request) -> UUID:
    request_id = getattr(request.state, "request_id", None)
    if isinstance(request_id, UUID):
        return request_id
    generated = uuid4()
    request.state.request_id = generated
    return generated


def _problem_response(
    request: Request,
    *,
    status: int,
    code: str,
    detail: str,
    title: str | None = None,
    errors: list[FieldError] | None = None,
) -> JSONResponse:
    problem = ProblemDetails(
        title=title or _TITLE_BY_STATUS.get(status, "Error"),
        status=status,
        detail=detail,
        code=code,
        request_id=_ensure_request_id(request),
        errors=errors or [],
    )
    payload = problem.model_dump(mode="json")
    return JSONResponse(
        content=payload,
        status_code=status,
        media_type="application/problem+json",
        headers={"X-Request-ID": str(problem.request_id)},
    )


def _field_errors_from_request_validation(exc: RequestValidationError) -> list[FieldError]:
    errors: list[FieldError] = []
    for raw in exc.errors():
        raw_type = str(raw.get("type", "validation_error"))
        raw_loc = raw.get("loc", ())
        ignored_loc = {"body", "query", "path", "header"}
        parts = [str(part) for part in raw_loc if str(part) not in ignored_loc]
        field = ".".join(parts) if parts else "request"
        message = str(raw.get("msg", "Invalid value"))
        errors.append(FieldError(field=field or "request", message=message, code=raw_type))
    return errors


def _field_errors_from_details(details: dict[str, Any]) -> list[FieldError]:
    raw = details.get("errors")
    if not isinstance(raw, list):
        return []
    errors: list[FieldError] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        field = item.get("field")
        message = item.get("message")
        code = item.get("code")
        if isinstance(field, str) and isinstance(message, str) and isinstance(code, str):
            errors.append(
                FieldError(
                    field=field or "request",
                    message=message,
                    code=code,
                )
            )
    return errors


def create_app(
    *,
    settings: APISettings | None = None,
    clock: Clock | None = None,
) -> FastAPI:
    """Create the DispatchIQ HTTP application with secure-by-default auth."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        resolved_settings = settings if settings is not None else APISettings.from_env()
        engine = create_database_engine(resolved_settings.database_url)
        app.state.settings = resolved_settings
        app.state.engine = engine
        app.state.session_factory = create_session_factory(engine)
        try:
            yield
        finally:
            engine.dispose()
            app.state.engine = None
            app.state.session_factory = None

    app = FastAPI(
        title="DispatchIQ API",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.clock = clock if clock is not None else SystemClock()
    if settings is not None:
        app.state.settings = settings
        cors_origins = settings.cors_allowed_origins
    else:
        raw_cors = os.environ.get("CORS_ALLOWED_ORIGINS", "")
        cors_origins = tuple(origin for part in raw_cors.split(",") if (origin := part.strip()))

    if cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(cors_origins),
            allow_credentials=False,
            allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
            allow_headers=[
                "Authorization",
                "Content-Type",
                "Idempotency-Key",
                "Last-Event-ID",
                "X-Demo-Role",
            ],
            expose_headers=["X-Request-ID"],
        )

    @app.middleware("http")
    async def attach_request_id(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        request_id = uuid4()
        request.state.request_id = request_id
        response = await call_next(request)
        response.headers["X-Request-ID"] = str(request_id)
        return response

    @app.exception_handler(ProblemError)
    async def handle_problem_error(request: Request, exc: ProblemError) -> JSONResponse:
        return _problem_response(
            request,
            status=exc.status,
            code=exc.code,
            title=exc.title,
            detail=exc.detail,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_request_validation(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        errors = _field_errors_from_request_validation(exc)
        is_malformed_json = any(str(raw.get("type")) == "json_invalid" for raw in exc.errors())
        if is_malformed_json:
            return _problem_response(
                request,
                status=400,
                code="malformed_request",
                title="Malformed request",
                detail="The request body is not valid JSON.",
                errors=errors,
            )
        return _problem_response(
            request,
            status=422,
            code="validation_error",
            title="Validation failed",
            detail="Request validation failed.",
            errors=errors,
        )

    @app.exception_handler(DispatchIQError)
    async def handle_domain_error(request: Request, exc: DispatchIQError) -> JSONResponse:
        status = _STATUS_BY_ERROR_CODE.get(exc.code, 400)
        return _problem_response(
            request,
            status=status,
            code=exc.code,
            detail=exc.message,
            errors=_field_errors_from_details(exc.details),
        )

    @app.exception_handler(SQLAlchemyError)
    async def handle_database_error(request: Request, exc: SQLAlchemyError) -> JSONResponse:
        logger.warning(
            "database_unavailable request_id=%s error_type=%s",
            _ensure_request_id(request),
            type(exc).__name__,
        )
        return _problem_response(
            request,
            status=503,
            code="database_unavailable",
            title="Service unavailable",
            detail="The database is currently unavailable. Try again later.",
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_error(
        request: Request,
        exc: StarletteHTTPException,
    ) -> JSONResponse:
        code_by_status = {
            404: "not_found",
            405: "method_not_allowed",
        }
        code = code_by_status.get(exc.status_code, "http_error")
        detail = exc.detail if isinstance(exc.detail, str) else "HTTP request failed."
        return _problem_response(
            request,
            status=exc.status_code,
            code=code,
            detail=detail,
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        logger.exception(
            "unhandled_error request_id=%s error_type=%s",
            _ensure_request_id(request),
            type(exc).__name__,
        )
        return _problem_response(
            request,
            status=500,
            code="internal_error",
            title="Internal server error",
            detail="An unexpected error occurred.",
        )

    app.include_router(health_router)
    app.include_router(metrics_router)
    app.include_router(auth_router)
    app.include_router(orders_router)
    app.include_router(operations_router)
    app.include_router(dispatch_router)
    app.include_router(forecast_router)
    app.include_router(stream_router)
    app.include_router(copilot_router)
    app.dependency_overrides.clear()

    def _canonical_openapi() -> dict[str, Any]:
        return build_openapi_spec()

    app.openapi = _canonical_openapi  # type: ignore[method-assign]
    return app


app = create_app()


__all__ = ["app", "create_app", "get_clock", "get_current_principal"]
