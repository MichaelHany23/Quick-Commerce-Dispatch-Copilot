"""Process liveness and dependency readiness HTTP routes."""

from __future__ import annotations

from typing import Literal, cast

from dispatchiq_persistence.db import check_database_ready
from fastapi import APIRouter, Request
from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import JSONResponse

from dispatchiq_api.schemas import HealthResponse, ReadinessResponse

router = APIRouter(tags=["health"])


def _readiness_response(
    *,
    status_code: int,
    database: Literal["ok", "unavailable"],
    worker_queue: Literal["ok", "degraded", "unavailable"],
) -> JSONResponse:
    status: Literal["ready", "not_ready"] = (
        "ready" if database == "ok" and worker_queue == "ok" else "not_ready"
    )
    body = ReadinessResponse(
        status=status,
        database=database,
        worker_queue=worker_queue,
    )
    return JSONResponse(status_code=status_code, content=body.model_dump(mode="json"))


@router.get(
    "/health",
    response_model=HealthResponse,
    operation_id="getHealth",
    summary="Process liveness probe (no database dependency)",
)
def get_health() -> HealthResponse:
    """Return process liveness without querying external dependencies."""
    return HealthResponse(status="ok")


@router.get(
    "/ready",
    response_model=ReadinessResponse,
    operation_id="getReadiness",
    summary="Readiness probe verifying database and worker-queue availability",
)
def get_readiness(request: Request) -> JSONResponse:
    """Verify PostgreSQL connectivity and jobs-queue reachability."""
    raw_engine = getattr(request.app.state, "engine", None)
    if raw_engine is None:
        return _readiness_response(
            status_code=503,
            database="unavailable",
            worker_queue="unavailable",
        )
    engine = cast(Engine, raw_engine)
    try:
        check_database_ready(engine)
    except (SQLAlchemyError, OSError):
        return _readiness_response(
            status_code=503,
            database="unavailable",
            worker_queue="unavailable",
        )
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1 FROM jobs LIMIT 1"))
    except (SQLAlchemyError, OSError):
        return _readiness_response(
            status_code=503,
            database="ok",
            worker_queue="unavailable",
        )
    return _readiness_response(
        status_code=200,
        database="ok",
        worker_queue="ok",
    )


__all__ = ["router"]
