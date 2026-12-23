"""HTTP routes for T10 riders, order priority, isolated scenarios, audit, and admin settings."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID, uuid4

from dispatchiq_core.models import Principal, RiderStatus
from fastapi import APIRouter, Depends, Header, Query, Request

from dispatchiq_api.dependencies import (
    get_admin_settings_service,
    get_operations_service,
    get_scenario_service,
    require_admin_principal,
    require_dispatcher_principal,
    require_viewer_principal,
)
from dispatchiq_api.schemas import (
    OrderPriorityPatchRequest,
    OrderResponse,
    RiderAvailabilityRequest,
    RiderCapacityPatchRequest,
    RiderListResponse,
    RiderResponse,
)
from dispatchiq_api.services.operations import (
    AdminSettingsDTO,
    AdminSettingsPatchRequest,
    AdminSettingsService,
    AuditListResponse,
    OperationsService,
    ScenarioDetailResponse,
    ScenarioListResponse,
    ScenarioRunRequest,
    ScenarioService,
)

router = APIRouter(tags=["operations"])


def _correlation_id(request: Request) -> str:
    req_id = getattr(request.state, "request_id", None)
    return str(req_id) if isinstance(req_id, UUID) else str(uuid4())


@router.get(
    "/api/v1/riders",
    response_model=RiderListResponse,
    operation_id="listRiders",
    summary="List riders with cursor pagination",
)
def list_riders(
    principal: Annotated[Principal, Depends(require_viewer_principal)],
    service: Annotated[OperationsService, Depends(get_operations_service)],
    store_id: Annotated[UUID | None, Query()] = None,
    status: Annotated[RiderStatus | None, Query()] = None,
    cursor: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> RiderListResponse:
    return service.list_riders(
        principal=principal,
        store_id=store_id,
        status=status,
        cursor=cursor,
        limit=limit,
    )


@router.post(
    "/api/v1/riders/{rider_id}/availability",
    response_model=RiderResponse,
    operation_id="updateRiderAvailability",
    summary="Set rider availability (available or unavailable) with version and audit checks",
)
def update_rider_availability(
    rider_id: UUID,
    body: RiderAvailabilityRequest,
    request: Request,
    principal: Annotated[Principal, Depends(require_dispatcher_principal)],
    service: Annotated[OperationsService, Depends(get_operations_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> RiderResponse:
    return service.update_rider_availability(
        rider_id=rider_id,
        request=body,
        principal=principal,
        idempotency_key=idempotency_key,
        correlation_id=_correlation_id(request),
    )


@router.patch(
    "/api/v1/riders/{rider_id}/capacity",
    response_model=RiderResponse,
    operation_id="updateRiderCapacity",
    summary="Update rider max_orders and max_weight_g capacity safely",
)
def update_rider_capacity(
    rider_id: UUID,
    body: RiderCapacityPatchRequest,
    request: Request,
    principal: Annotated[Principal, Depends(require_dispatcher_principal)],
    service: Annotated[OperationsService, Depends(get_operations_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> RiderResponse:
    return service.update_rider_capacity(
        rider_id=rider_id,
        request=body,
        principal=principal,
        idempotency_key=idempotency_key,
        correlation_id=_correlation_id(request),
    )


@router.patch(
    "/api/v1/orders/{order_id}/priority",
    response_model=OrderResponse,
    operation_id="patchOrderPriority",
    summary="Update order priority with plan-version and idempotency checks",
)
def update_order_priority(
    order_id: UUID,
    body: OrderPriorityPatchRequest,
    request: Request,
    principal: Annotated[Principal, Depends(require_dispatcher_principal)],
    service: Annotated[OperationsService, Depends(get_operations_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> OrderResponse:
    return service.update_order_priority(
        order_id=order_id,
        request=body,
        principal=principal,
        idempotency_key=idempotency_key,
        correlation_id=_correlation_id(request),
    )


@router.get(
    "/api/v1/audit",
    response_model=AuditListResponse,
    operation_id="listAuditEntries",
    summary="Read role-filtered audit log entries",
)
def list_audit_entries(
    principal: Annotated[Principal, Depends(require_dispatcher_principal)],
    service: Annotated[OperationsService, Depends(get_operations_service)],
    store_id: Annotated[UUID | None, Query()] = None,
    actor_id: Annotated[str | None, Query()] = None,
    action: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> AuditListResponse:
    return service.list_audit_entries(
        principal=principal,
        store_id=store_id,
        actor_id=actor_id,
        action=action,
        limit=limit,
    )


@router.get(
    "/api/v1/scenarios",
    response_model=ScenarioListResponse,
    operation_id="listScenarios",
    summary="List saved isolated what-if scenarios",
)
def list_scenarios(
    principal: Annotated[Principal, Depends(require_viewer_principal)],
    service: Annotated[ScenarioService, Depends(get_scenario_service)],
    store_id: Annotated[UUID | None, Query()] = None,
) -> ScenarioListResponse:
    return service.list_scenarios(principal=principal, store_id=store_id)


@router.post(
    "/api/v1/scenarios/run",
    response_model=ScenarioDetailResponse,
    status_code=202,
    operation_id="runScenario",
    summary="Run an isolated what-if scenario without mutating live dispatch state",
)
def run_scenario(
    body: ScenarioRunRequest,
    principal: Annotated[Principal, Depends(require_viewer_principal)],
    service: Annotated[ScenarioService, Depends(get_scenario_service)],
) -> ScenarioDetailResponse:
    return service.run_scenario(request=body, principal=principal)


@router.get(
    "/api/v1/scenarios/{scenario_id}",
    response_model=ScenarioDetailResponse,
    operation_id="getScenario",
    summary="Get an isolated scenario result",
)
def get_scenario(
    scenario_id: UUID,
    principal: Annotated[Principal, Depends(require_viewer_principal)],
    service: Annotated[ScenarioService, Depends(get_scenario_service)],
) -> ScenarioDetailResponse:
    return service.get_scenario(scenario_id=scenario_id, principal=principal)


@router.get(
    "/api/v1/admin/settings",
    response_model=AdminSettingsDTO,
    operation_id="getAdminSettings",
    summary="Read runtime operational settings (admin only)",
)
def get_admin_settings(
    principal: Annotated[Principal, Depends(require_admin_principal)],
    service: Annotated[AdminSettingsService, Depends(get_admin_settings_service)],
) -> AdminSettingsDTO:
    del principal
    return service.get_settings()


@router.patch(
    "/api/v1/admin/settings",
    response_model=AdminSettingsDTO,
    operation_id="patchAdminSettings",
    summary="Update allowlisted runtime operational settings (admin only)",
)
def patch_admin_settings(
    body: AdminSettingsPatchRequest,
    request: Request,
    principal: Annotated[Principal, Depends(require_admin_principal)],
    service: Annotated[AdminSettingsService, Depends(get_admin_settings_service)],
) -> AdminSettingsDTO:
    return service.patch_settings(
        request=body,
        principal=principal,
        correlation_id=_correlation_id(request),
    )


__all__ = ["router"]
