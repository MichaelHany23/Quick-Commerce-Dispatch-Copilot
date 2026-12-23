"""Order ingestion and read HTTP routes."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from dispatchiq_core.models import OrderStatus, Principal
from fastapi import APIRouter, Depends, Header, Query, Response

from dispatchiq_api.auth import require_store_access
from dispatchiq_api.dependencies import (
    get_order_service,
    require_dispatcher_principal,
    require_viewer_principal,
)
from dispatchiq_api.schemas import (
    OrderCreateRequest,
    OrderDetailResponse,
    OrderListResponse,
    OrderResponse,
)
from dispatchiq_api.services.orders import OrderService

router = APIRouter(tags=["orders"])


@router.post(
    "/api/v1/orders",
    response_model=OrderResponse,
    status_code=201,
    operation_id="createOrder",
    summary="Ingest an order idempotently",
)
def create_order(
    request: OrderCreateRequest,
    response: Response,
    principal: Annotated[Principal, Depends(require_dispatcher_principal)],
    service: Annotated[OrderService, Depends(get_order_service)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> OrderResponse:
    require_store_access(principal, request.store_id)
    result = service.ingest_order(
        request=request,
        principal=principal,
        idempotency_key=idempotency_key,
    )
    response.status_code = result.status_code
    return result.order


@router.get(
    "/api/v1/orders",
    response_model=OrderListResponse,
    operation_id="listOrders",
    summary="List orders with cursor pagination",
)
def list_orders(
    principal: Annotated[Principal, Depends(require_viewer_principal)],
    service: Annotated[OrderService, Depends(get_order_service)],
    store_id: Annotated[UUID | None, Query()] = None,
    status: Annotated[OrderStatus | None, Query()] = None,
    cursor: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> OrderListResponse:
    require_store_access(principal, store_id)
    return service.list_orders(
        store_id=store_id,
        status=status,
        cursor=cursor,
        limit=limit,
    )


@router.get(
    "/api/v1/orders/{order_id}",
    response_model=OrderDetailResponse,
    operation_id="getOrderDetail",
    summary="Get order detail, assignment, and late-risk score",
)
def get_order_detail(
    order_id: UUID,
    principal: Annotated[Principal, Depends(require_viewer_principal)],
    service: Annotated[OrderService, Depends(get_order_service)],
) -> OrderDetailResponse:
    detail = service.get_order(order_id)
    require_store_access(principal, detail.order.store_id)
    return detail


__all__ = ["router"]
