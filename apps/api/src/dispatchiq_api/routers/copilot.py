"""HTTP routes for C04 copilot proposal preview, confirmation, and bounded 60s undo."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID, uuid4

from dispatchiq_core.models import Principal
from fastapi import APIRouter, Depends, Header, Request

from dispatchiq_api.dependencies import (
    get_copilot_service,
    require_dispatcher_principal,
    require_viewer_principal,
)
from dispatchiq_api.services.copilot import (
    CopilotConfirmRequest,
    CopilotConfirmResponse,
    CopilotMessageRequest,
    CopilotMessageResponse,
    CopilotUndoRequest,
    CopilotUndoResponse,
    CopilotWorkflowService,
)

router = APIRouter(tags=["copilot"])


def _correlation_id(request: Request) -> str:
    req_id = getattr(request.state, "request_id", None)
    return str(req_id) if isinstance(req_id, UUID) else str(uuid4())


@router.post(
    "/api/v1/copilot/message",
    response_model=CopilotMessageResponse,
    operation_id="postCopilotMessage",
    summary="Submit instruction for dry-run proposal preview (no live writes)",
)
def post_copilot_message(
    body: CopilotMessageRequest,
    principal: Annotated[Principal, Depends(require_viewer_principal)],
    service: Annotated[CopilotWorkflowService, Depends(get_copilot_service)],
) -> CopilotMessageResponse:
    return service.handle_message(request=body, principal=principal)


@router.post(
    "/api/v1/copilot/confirm",
    response_model=CopilotConfirmResponse,
    operation_id="confirmCopilotProposal",
    summary="Confirm and apply a validated proposal with idempotency checks",
)
def confirm_copilot_proposal(
    body: CopilotConfirmRequest,
    request: Request,
    principal: Annotated[Principal, Depends(require_dispatcher_principal)],
    service: Annotated[CopilotWorkflowService, Depends(get_copilot_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> CopilotConfirmResponse:
    return service.confirm_proposal(
        request=body,
        principal=principal,
        idempotency_key=idempotency_key,
        correlation_id=_correlation_id(request),
    )


@router.post(
    "/api/v1/copilot/undo",
    response_model=CopilotUndoResponse,
    operation_id="undoCopilotProposal",
    summary="Undo a reversible single-entity copilot mutation within the 60-second undo window",
)
def undo_copilot_proposal(
    body: CopilotUndoRequest,
    request: Request,
    principal: Annotated[Principal, Depends(require_dispatcher_principal)],
    service: Annotated[CopilotWorkflowService, Depends(get_copilot_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> CopilotUndoResponse:
    return service.undo_proposal(
        request=body,
        principal=principal,
        idempotency_key=idempotency_key,
        correlation_id=_correlation_id(request),
    )


__all__ = ["router"]
