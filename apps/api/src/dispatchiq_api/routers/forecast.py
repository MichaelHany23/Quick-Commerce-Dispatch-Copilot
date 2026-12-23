"""HTTP route for persisted demand forecast intervals (``GET /api/v1/forecast``)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from dispatchiq_core.models import Principal
from fastapi import APIRouter, Depends, Query

from dispatchiq_api.dependencies import get_forecast_service, require_viewer_principal
from dispatchiq_api.schemas import ForecastResponse
from dispatchiq_api.services.forecast import ForecastService

router = APIRouter(tags=["forecast"])


@router.get(
    "/api/v1/forecast",
    response_model=ForecastResponse,
    operation_id="getForecast",
    summary="Get zone/store demand forecast intervals and freshness status",
)
def get_forecast(
    principal: Annotated[Principal, Depends(require_viewer_principal)],
    service: Annotated[ForecastService, Depends(get_forecast_service)],
    zone_id: Annotated[str | None, Query()] = None,
    store_id: Annotated[UUID | None, Query()] = None,
    start_utc: Annotated[datetime | None, Query()] = None,
    horizon_minutes: Annotated[int | None, Query(ge=15, le=1440)] = None,
) -> ForecastResponse:
    return service.get_forecast(
        principal=principal,
        zone_id=zone_id,
        store_id=store_id,
        start_utc=start_utc,
        horizon_minutes=horizon_minutes,
    )


__all__ = ["router"]
