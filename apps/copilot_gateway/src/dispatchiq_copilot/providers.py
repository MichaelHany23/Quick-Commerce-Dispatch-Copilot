"""Narrow local/remote LLM provider adapters and fallback chain for DispatchIQ (C03).

Approved fallback order:
1. Local model provider (Ollama or llama.cpp)
2. Permitted remote API provider (only when explicitly configured)
3. Structured-form fallback signal (never fabricates a successful action)
"""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol

import httpx

from dispatchiq_copilot.actions import CopilotProposalOutcome
from dispatchiq_copilot.parse import ModelParseError, parse_model_output
from dispatchiq_copilot.prompts import BuiltPrompt
from dispatchiq_copilot.settings import CopilotGatewaySettings

ProviderHealthState = Literal["healthy", "degraded", "unavailable"]
FallbackMode = Literal["none", "remote_api", "structured_form"]


class ProviderError(Exception):
    """Base typed failure raised by a copilot model provider."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


class ProviderUnavailableError(ProviderError):
    """Raised when a model provider cannot be reached or returns an HTTP 5xx/4xx error."""

    def __init__(self, detail: str) -> None:
        super().__init__("provider_unavailable", detail)


class ProviderTimeoutError(ProviderError):
    """Raised when a model provider exceeds the configured request timeout."""

    def __init__(self, detail: str) -> None:
        super().__init__("provider_timeout", detail)


class ProviderMalformedResponseError(ProviderError):
    """Raised when a model provider returns an unexpected HTTP payload shape."""

    def __init__(self, detail: str) -> None:
        super().__init__("provider_malformed_response", detail)


class RateLimitExceededError(ProviderError):
    """Raised when an actor exceeds the gateway's per-minute request cap."""

    def __init__(self, detail: str) -> None:
        super().__init__("rate_limit_exceeded", detail)


@dataclass(frozen=True)
class ProviderRawResponse:
    """Raw text output and timing metadata returned by a single provider."""

    raw_text: str
    provider_name: str
    model_name: str
    latency_ms: int


@dataclass(frozen=True)
class ProviderHealthStatus:
    """Safe health summary for one configured provider."""

    status: ProviderHealthState
    provider_name: str
    model_name: str
    detail: str


class CopilotModelProvider(Protocol):
    """Narrow protocol implemented by local and fallback model providers."""

    @property
    def provider_name(self) -> str: ...

    @property
    def model_name(self) -> str: ...

    def generate(self, prompt: BuiltPrompt, *, timeout_s: float) -> ProviderRawResponse: ...

    def check_health(self, *, timeout_s: float = 3.0) -> ProviderHealthStatus: ...


class OllamaProvider:
    """Local Ollama adapter using schema-constrained JSON output via ``/api/chat``."""

    def __init__(
        self,
        *,
        base_url: str,
        model_name: str,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._model_name = model_name
        self._transport = transport

    @property
    def provider_name(self) -> str:
        return "ollama"

    @property
    def model_name(self) -> str:
        return self._model_name

    def generate(self, prompt: BuiltPrompt, *, timeout_s: float) -> ProviderRawResponse:
        started = time.monotonic()
        payload: dict[str, Any] = {
            "model": self._model_name,
            "stream": False,
            "format": prompt.json_schema,
            "options": {"temperature": 0},
            "messages": [
                {"role": "system", "content": prompt.system_prompt},
                {"role": "user", "content": prompt.user_prompt},
            ],
        }
        try:
            with httpx.Client(transport=self._transport, timeout=timeout_s) as client:
                response = client.post(f"{self._base_url}/api/chat", json=payload)
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError("Local Ollama request timed out.") from exc
        except httpx.HTTPError as exc:
            raise ProviderUnavailableError("Local Ollama endpoint is unreachable.") from exc

        if response.status_code >= 400:
            raise ProviderUnavailableError(f"Local Ollama returned HTTP {response.status_code}.")

        try:
            body = response.json()
        except ValueError as exc:
            raise ProviderMalformedResponseError("Ollama returned non-JSON body.") from exc

        message = body.get("message") if isinstance(body, dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str):
            raise ProviderMalformedResponseError(
                "Ollama response missing string 'message.content'."
            )

        latency_ms = max(0, int((time.monotonic() - started) * 1000))
        return ProviderRawResponse(
            raw_text=content,
            provider_name=self.provider_name,
            model_name=self._model_name,
            latency_ms=latency_ms,
        )

    def check_health(self, *, timeout_s: float = 3.0) -> ProviderHealthStatus:
        try:
            with httpx.Client(transport=self._transport, timeout=timeout_s) as client:
                response = client.get(f"{self._base_url}/api/tags")
            if response.status_code == 200:
                return ProviderHealthStatus(
                    status="healthy",
                    provider_name=self.provider_name,
                    model_name=self._model_name,
                    detail="Ollama endpoint reachable.",
                )
            return ProviderHealthStatus(
                status="unavailable",
                provider_name=self.provider_name,
                model_name=self._model_name,
                detail=f"Ollama health probe returned HTTP {response.status_code}.",
            )
        except httpx.HTTPError:
            return ProviderHealthStatus(
                status="unavailable",
                provider_name=self.provider_name,
                model_name=self._model_name,
                detail="Local Ollama endpoint unreachable.",
            )


class LlamaCppProvider:
    """OpenAI-compatible adapter for local llama.cpp server or permitted remote API."""

    def __init__(
        self,
        *,
        base_url: str,
        model_name: str,
        provider_name: str = "llamacpp",
        api_key: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._model_name = model_name
        self._provider_name = provider_name
        self._api_key = api_key
        self._transport = transport

    @property
    def provider_name(self) -> str:
        return self._provider_name

    @property
    def model_name(self) -> str:
        return self._model_name

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    def generate(self, prompt: BuiltPrompt, *, timeout_s: float) -> ProviderRawResponse:
        started = time.monotonic()
        payload: dict[str, Any] = {
            "model": self._model_name,
            "temperature": 0,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "copilot_proposal_outcome",
                    "strict": True,
                    "schema": prompt.json_schema,
                },
            },
            "messages": [
                {"role": "system", "content": prompt.system_prompt},
                {"role": "user", "content": prompt.user_prompt},
            ],
        }
        try:
            with httpx.Client(transport=self._transport, timeout=timeout_s) as client:
                response = client.post(
                    f"{self._base_url}/v1/chat/completions",
                    headers=self._headers(),
                    json=payload,
                )
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError(f"Provider '{self._provider_name}' timed out.") from exc
        except httpx.HTTPError as exc:
            raise ProviderUnavailableError(
                f"Provider '{self._provider_name}' is unreachable."
            ) from exc

        if response.status_code >= 400:
            raise ProviderUnavailableError(
                f"Provider '{self._provider_name}' returned HTTP {response.status_code}."
            )

        try:
            body = response.json()
        except ValueError as exc:
            raise ProviderMalformedResponseError(
                f"Provider '{self._provider_name}' returned non-JSON body."
            ) from exc

        choices = body.get("choices") if isinstance(body, dict) else None
        first = choices[0] if isinstance(choices, list) and choices else None
        message = first.get("message") if isinstance(first, dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str):
            raise ProviderMalformedResponseError(
                f"Provider '{self._provider_name}' response missing string message content."
            )

        latency_ms = max(0, int((time.monotonic() - started) * 1000))
        return ProviderRawResponse(
            raw_text=content,
            provider_name=self._provider_name,
            model_name=self._model_name,
            latency_ms=latency_ms,
        )

    def check_health(self, *, timeout_s: float = 3.0) -> ProviderHealthStatus:
        try:
            with httpx.Client(transport=self._transport, timeout=timeout_s) as client:
                response = client.get(f"{self._base_url}/health", headers=self._headers())
            if response.status_code == 200:
                return ProviderHealthStatus(
                    status="healthy",
                    provider_name=self._provider_name,
                    model_name=self._model_name,
                    detail="Provider health probe succeeded.",
                )
            return ProviderHealthStatus(
                status="unavailable",
                provider_name=self._provider_name,
                model_name=self._model_name,
                detail=f"Provider health probe returned HTTP {response.status_code}.",
            )
        except httpx.HTTPError:
            return ProviderHealthStatus(
                status="unavailable",
                provider_name=self._provider_name,
                model_name=self._model_name,
                detail="Provider endpoint unreachable.",
            )


@dataclass(frozen=True)
class ProviderChainResult:
    """Result of invoking the ordered provider fallback chain."""

    outcome: CopilotProposalOutcome | None
    fallback_mode: FallbackMode
    provider_name: str
    model_name: str | None
    latency_ms: int
    error_codes: tuple[str, ...] = ()


class FallbackProviderChain:
    """Executes local -> optional remote API -> structured-form fallback in strict order."""

    def __init__(
        self,
        *,
        local_provider: CopilotModelProvider | None = None,
        remote_fallback_provider: CopilotModelProvider | None = None,
    ) -> None:
        self._local = local_provider
        self._remote = remote_fallback_provider

    @classmethod
    def from_settings(
        cls,
        settings: CopilotGatewaySettings,
        *,
        local_transport: httpx.BaseTransport | None = None,
        remote_transport: httpx.BaseTransport | None = None,
    ) -> FallbackProviderChain:
        local: CopilotModelProvider | None = None
        if settings.provider_kind == "ollama":
            local = OllamaProvider(
                base_url=settings.local_model_url,
                model_name=settings.local_model_name,
                transport=local_transport,
            )
        elif settings.provider_kind == "llamacpp":
            local = LlamaCppProvider(
                base_url=settings.local_model_url,
                model_name=settings.local_model_name,
                provider_name="llamacpp",
                transport=local_transport,
            )

        remote: CopilotModelProvider | None = None
        if settings.fallback_api_url is not None and settings.fallback_api_model is not None:
            remote = LlamaCppProvider(
                base_url=settings.fallback_api_url,
                model_name=settings.fallback_api_model,
                provider_name="remote_api",
                api_key=(
                    settings.fallback_api_key.get_secret_value()
                    if settings.fallback_api_key is not None
                    else None
                ),
                transport=remote_transport,
            )

        return cls(local_provider=local, remote_fallback_provider=remote)

    def propose(self, prompt: BuiltPrompt, *, timeout_s: float) -> ProviderChainResult:
        started = time.monotonic()
        errors: list[str] = []

        ordered: list[tuple[CopilotModelProvider, FallbackMode]] = []
        if self._local is not None:
            ordered.append((self._local, "none"))
        if self._remote is not None:
            ordered.append((self._remote, "remote_api"))

        for provider, mode in ordered:
            try:
                raw = provider.generate(prompt, timeout_s=timeout_s)
                outcome = parse_model_output(raw.raw_text)
                return ProviderChainResult(
                    outcome=outcome,
                    fallback_mode=mode,
                    provider_name=raw.provider_name,
                    model_name=raw.model_name,
                    latency_ms=raw.latency_ms,
                    error_codes=tuple(errors),
                )
            except ProviderError as exc:
                errors.append(f"{provider.provider_name}:{exc.code}")
            except ModelParseError as exc:
                errors.append(f"{provider.provider_name}:{exc.code}")

        total_ms = max(0, int((time.monotonic() - started) * 1000))
        if not ordered:
            errors.append("no_model_provider_configured")

        return ProviderChainResult(
            outcome=None,
            fallback_mode="structured_form",
            provider_name="structured_form_fallback",
            model_name=None,
            latency_ms=total_ms,
            error_codes=tuple(errors),
        )

    def check_health(self, *, timeout_s: float = 3.0) -> Sequence[ProviderHealthStatus]:
        statuses: list[ProviderHealthStatus] = []
        if self._local is not None:
            statuses.append(self._local.check_health(timeout_s=timeout_s))
        if self._remote is not None:
            statuses.append(self._remote.check_health(timeout_s=timeout_s))
        return tuple(statuses)


class SlidingWindowRateLimiter:
    """In-memory per-actor sliding 60-second rate limiter."""

    def __init__(
        self,
        *,
        max_requests_per_minute: int,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._max = max_requests_per_minute
        self._clock = clock
        self._buckets: dict[str, deque[float]] = {}

    def check_and_record(self, actor_id: str) -> None:
        now = self._clock()
        cutoff = now - 60.0
        bucket = self._buckets.setdefault(actor_id, deque())
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= self._max:
            raise RateLimitExceededError(
                f"Rate limit exceeded ({self._max} requests/minute per actor)."
            )
        bucket.append(now)


__all__ = [
    "CopilotModelProvider",
    "FallbackMode",
    "FallbackProviderChain",
    "LlamaCppProvider",
    "OllamaProvider",
    "ProviderChainResult",
    "ProviderError",
    "ProviderHealthState",
    "ProviderHealthStatus",
    "ProviderMalformedResponseError",
    "ProviderRawResponse",
    "ProviderTimeoutError",
    "ProviderUnavailableError",
    "RateLimitExceededError",
    "SlidingWindowRateLimiter",
]
