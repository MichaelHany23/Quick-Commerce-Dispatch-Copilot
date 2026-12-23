"""Authentication identity route (``GET /api/v1/auth/me``)."""

from __future__ import annotations

from typing import Annotated

from dispatchiq_core.models import Principal
from fastapi import APIRouter, Depends

from dispatchiq_api.dependencies import get_current_principal
from dispatchiq_api.schemas import AuthMeResponse

router = APIRouter(tags=["auth"])


@router.get(
    "/api/v1/auth/me",
    response_model=AuthMeResponse,
    operation_id="getAuthMe",
    summary="Inspect authenticated caller principal",
)
def get_auth_me(
    principal: Annotated[Principal, Depends(get_current_principal)],
) -> AuthMeResponse:
    """Return authenticated caller metadata without echoing bearer tokens."""
    return AuthMeResponse.from_principal(principal)


__all__ = ["router"]
