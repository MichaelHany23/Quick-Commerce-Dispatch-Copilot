"""Dispatch plan, re-plan job, and KPI HTTP routes."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from dispatchiq_core.models import Principal
from fastapi import APIRouter, Depends, Header, Query, Response

from dispatchiq_api.auth import require_store_access
from dispatchiq_api.dependencies import (
    get_dispatch_service,
    require_dispatcher_principal,
    require_viewer_principal,
)
from dispatchiq_api.schemas import (
    JobStatusResponse,
    KPIResponse,
    PlanCurrentResponse,
    ReplanAcceptedResponse,
    ReplanRequest,
)
from dispatchiq_api.services.plans import DispatchService

router = APIRouter(tags=["dispatch"])


@router.get(
    "/api/v1/plan/current",
    response_model=PlanCurrentResponse,
    operation_id="getCurrentPlan",
    summary="Get current immutable dispatch plan",
)
def get_current_plan(
    principal: Annotated[Principal, Depends(require_viewer_principal)],
    service: Annotated[DispatchService, Depends(get_dispatch_service)],
    store_id: Annotated[UUID | None, Query()] = None,
) -> PlanCurrentResponse:
    require_store_access(principal, store_id)
    return service.get_current_plan(store_id)


@router.post(
    "/api/v1/plan/replan",
    response_model=ReplanAcceptedResponse,
    status_code=202,
    operation_id="enqueueReplan",
    summary="Queue asynchronous dispatch re-plan job",
)
def enqueue_replan(
    request: ReplanRequest,
    response: Response,
    principal: Annotated[Principal, Depends(require_dispatcher_principal)],
    service: Annotated[DispatchService, Depends(get_dispatch_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> ReplanAcceptedResponse:
    require_store_access(principal, request.store_id)
    result = service.enqueue_replan(
        request=request,
        principal=principal,
        idempotency_key=idempotency_key,
    )
    response.status_code = result.status_code
    return result.response


@router.get(
    "/api/v1/jobs/{job_id}",
    response_model=JobStatusResponse,
    operation_id="getJobStatus",
    summary="Read asynchronous job execution status",
)
def get_job_status(
    job_id: UUID,
    principal: Annotated[Principal, Depends(require_viewer_principal)],
    service: Annotated[DispatchService, Depends(get_dispatch_service)],
) -> JobStatusResponse:
    job = service.get_job(job_id)
    require_store_access(principal, job.store_id)
    return job


@router.get(
    "/api/v1/kpis",
    response_model=KPIResponse,
    operation_id="getKpis",
    summary="Get dispatch KPIs for a UTC time range",
)
def get_kpis(
    from_utc: Annotated[datetime, Query()],
    to_utc: Annotated[datetime, Query()],
    principal: Annotated[Principal, Depends(require_viewer_principal)],
    service: Annotated[DispatchService, Depends(get_dispatch_service)],
    store_id: Annotated[UUID | None, Query()] = None,
    plan_version: Annotated[int | None, Query(ge=1)] = None,
) -> KPIResponse:
    require_store_access(principal, store_id)
    return service.get_kpis(
        from_utc=from_utc,
        to_utc=to_utc,
        store_id=store_id,
        plan_version=plan_version,
    )


__all__ = ["router"]
