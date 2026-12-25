"""Secret-authenticated FastAPI gateway for the local DispatchIQ copilot (C03).

Exposes only ``GET /health`` and ``POST /v1/propose``. Never exposes raw Ollama/llama.cpp
ports and never mutates live dispatch state.
"""

from __future__ import annotations

import hmac
from collections.abc import Callable
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from dispatchiq_copilot.actions import CopilotProposalOutcome
from dispatchiq_copilot.prompts import PROMPT_VERSION, build_copilot_prompt
from dispatchiq_copilot.providers import (
    FallbackMode,
    FallbackProviderChain,
    ProviderHealthState,
    RateLimitExceededError,
    SlidingWindowRateLimiter,
)
from dispatchiq_copilot.settings import CopilotGatewaySettings


class GatewayProposeRequest(BaseModel):
    """Typed proposal request accepted by ``POST /v1/propose``."""

    model_config = ConfigDict(extra="forbid")

    actor_id: str = Field(min_length=1, max_length=128)
    instruction: str = Field(min_length=1, max_length=4000)
    locale: str = Field(default="en", min_length=2, max_length=16)
    trusted_facts: dict[str, Any] = Field(default_factory=dict)
    untrusted_snippets: list[dict[str, str]] = Field(default_factory=list, max_length=50)


class ProviderHealthDTO(BaseModel):
    """Safe provider health snapshot."""

    status: ProviderHealthState
    provider_name: str
    model_name: str
    detail: str


class GatewayHealthResponse(BaseModel):
    """Gateway liveness and provider availability response."""

    status: Literal["ok"] = "ok"
    provider_status: ProviderHealthState
    active_provider: str
    model_name: str | None
    fallback_mode: FallbackMode
    providers: list[ProviderHealthDTO]


class GatewayProposeResponse(BaseModel):
    """Typed proposal outcome or explicit structured-form fallback response."""

    status: Literal["ok", "fallback_structured_form"]
    outcome: CopilotProposalOutcome | None
    fallback_mode: FallbackMode
    provider_name: str
    model_name: str | None
    prompt_version: str
    latency_ms: int
    error_codes: list[str]


def create_gateway_app(
    settings: CopilotGatewaySettings,
    *,
    provider_chain: FallbackProviderChain | None = None,
    clock: Callable[[], float] | None = None,
) -> FastAPI:
    """Create the bounded, secret-authenticated copilot gateway FastAPI application."""
    chain = provider_chain or FallbackProviderChain.from_settings(settings)
    limiter = (
        SlidingWindowRateLimiter(
            max_requests_per_minute=settings.max_requests_per_minute,
            clock=clock,
        )
        if clock is not None
        else SlidingWindowRateLimiter(max_requests_per_minute=settings.max_requests_per_minute)
    )
    expected_token = settings.gateway_auth_token.get_secret_value()

    def require_gateway_token(
        authorization: Annotated[str | None, Header(alias="Authorization")] = None,
    ) -> None:
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Missing or malformed gateway bearer token.",
            )
        provided = authorization[len("Bearer ") :].strip()
        if not provided or not hmac.compare_digest(provided, expected_token):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Invalid gateway bearer token.",
            )

    app = FastAPI(
        title="DispatchIQ Copilot Gateway",
        version="0.1.0",
        docs_url=None,
        redoc_url=None,
    )

    @app.get("/health", response_model=GatewayHealthResponse)
    def get_health() -> GatewayHealthResponse:
        statuses = list(chain.check_health())
        dtos = [
            ProviderHealthDTO(
                status=item.status,
                provider_name=item.provider_name,
                model_name=item.model_name,
                detail=item.detail,
            )
            for item in statuses
        ]
        healthy = [item for item in statuses if item.status == "healthy"]
        if healthy:
            primary = healthy[0]
            fallback_mode: FallbackMode = (
                "remote_api" if primary.provider_name == "remote_api" else "none"
            )
            overall: ProviderHealthState = "healthy" if fallback_mode == "none" else "degraded"
            return GatewayHealthResponse(
                provider_status=overall,
                active_provider=primary.provider_name,
                model_name=primary.model_name,
                fallback_mode=fallback_mode,
                providers=dtos,
            )

        return GatewayHealthResponse(
            provider_status="unavailable",
            active_provider="structured_form_fallback",
            model_name=None,
            fallback_mode="structured_form",
            providers=dtos,
        )

    @app.post(
        "/v1/propose",
        response_model=GatewayProposeResponse,
        dependencies=[Depends(require_gateway_token)],
    )
    def propose_action(body: GatewayProposeRequest) -> GatewayProposeResponse:
        try:
            limiter.check_and_record(body.actor_id)
        except RateLimitExceededError as exc:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=exc.detail,
            ) from exc

        try:
            prompt = build_copilot_prompt(
                body.instruction,
                locale=body.locale,
                trusted_facts=body.trusted_facts,
                untrusted_snippets=body.untrusted_snippets,
                max_message_chars=settings.max_message_chars,
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc

        result = chain.propose(prompt, timeout_s=settings.request_timeout_s)
        return GatewayProposeResponse(
            status="ok" if result.outcome is not None else "fallback_structured_form",
            outcome=result.outcome,
            fallback_mode=result.fallback_mode,
            provider_name=result.provider_name,
            model_name=result.model_name,
            prompt_version=PROMPT_VERSION,
            latency_ms=result.latency_ms,
            error_codes=list(result.error_codes),
        )

    return app


__all__ = [
    "GatewayHealthResponse",
    "GatewayProposeRequest",
    "GatewayProposeResponse",
    "ProviderHealthDTO",
    "create_gateway_app",
]
