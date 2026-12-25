"""Internal Prometheus exposition endpoint (``GET /metrics``) for R01."""

from __future__ import annotations

import hmac
import os
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Response, status

from dispatchiq_api.observability import API_METRICS

router = APIRouter(tags=["observability"])

PROMETHEUS_CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"


@router.get(
    "/metrics",
    operation_id="getMetrics",
    summary="Internal low-cardinality Prometheus metrics endpoint",
    include_in_schema=False,
)
def get_metrics(
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
) -> Response:
    expected = os.environ.get("METRICS_AUTH_TOKEN", "").strip()
    if expected:
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Metrics scrape authentication required.",
            )
        provided = authorization[len("Bearer ") :].strip()
        if not hmac.compare_digest(provided, expected):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Invalid metrics scrape token.",
            )

    return Response(
        content=API_METRICS.render_prometheus_text(),
        media_type=PROMETHEUS_CONTENT_TYPE,
    )


__all__ = ["PROMETHEUS_CONTENT_TYPE", "router"]
