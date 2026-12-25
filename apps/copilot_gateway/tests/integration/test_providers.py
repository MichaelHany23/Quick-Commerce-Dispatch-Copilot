"""Integration tests for C03 providers, fallback chain, auth, rate caps, and gateway health."""

from __future__ import annotations

import json
from uuid import UUID

import httpx
from dispatchiq_copilot.main import create_gateway_app
from dispatchiq_copilot.prompts import BuiltPrompt, build_copilot_prompt
from dispatchiq_copilot.providers import (
    FallbackProviderChain,
    LlamaCppProvider,
    OllamaProvider,
    ProviderHealthStatus,
    ProviderMalformedResponseError,
    ProviderRawResponse,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from dispatchiq_copilot.settings import CopilotGatewaySettings
from fastapi.testclient import TestClient
from pydantic import SecretStr

RIDER_ID = UUID("22222222-2222-4222-8222-111111111111")
GATEWAY_TOKEN = "test-gateway-bearer-token-xyz"
REMOTE_KEY = "test-remote-api-key-secret"

VALID_PROPOSAL_JSON = json.dumps(
    {
        "outcome_type": "action",
        "actions": [
            {
                "action_type": "set_rider_unavailable",
                "rider_id": str(RIDER_ID),
                "duration_minutes": 30,
            }
        ],
        "risk_level": "medium",
    }
)


class _FakeProvider:
    def __init__(
        self,
        *,
        name: str,
        model: str,
        response_text: str | None = None,
        error: Exception | None = None,
        healthy: bool = True,
    ) -> None:
        self._name = name
        self._model = model
        self._response_text = response_text
        self._error = error
        self._healthy = healthy

    @property
    def provider_name(self) -> str:
        return self._name

    @property
    def model_name(self) -> str:
        return self._model

    def generate(self, prompt: BuiltPrompt, *, timeout_s: float) -> ProviderRawResponse:
        del prompt, timeout_s
        if self._error is not None:
            raise self._error
        return ProviderRawResponse(
            raw_text=self._response_text or "",
            provider_name=self._name,
            model_name=self._model,
            latency_ms=18,
        )

    def check_health(self, *, timeout_s: float = 3.0) -> ProviderHealthStatus:
        del timeout_s
        return ProviderHealthStatus(
            status="healthy" if self._healthy else "unavailable",
            provider_name=self._name,
            model_name=self._model,
            detail="ok" if self._healthy else "offline",
        )


def _settings(*, max_rpm: int = 30, max_chars: int = 500) -> CopilotGatewaySettings:
    return CopilotGatewaySettings(
        provider_kind="ollama",
        local_model_url="http://127.0.0.1:11434",
        local_model_name="qwen2.5:7b-instruct-q4_K_M",
        fallback_api_url="https://fallback.example.invalid",
        fallback_api_model="qwen2.5-7b-remote",
        fallback_api_key=SecretStr(REMOTE_KEY),
        gateway_auth_token=SecretStr(GATEWAY_TOKEN),
        request_timeout_s=5.0,
        max_message_chars=max_chars,
        max_requests_per_minute=max_rpm,
    )


def test_ollama_and_llamacpp_http_adapters_via_mock_transport() -> None:
    prompt = build_copilot_prompt("Mark Rider 4 unavailable for 30 minutes")

    ollama_transport = httpx.MockTransport(
        lambda request: (
            httpx.Response(200, json={"models": []})
            if request.url.path == "/api/tags"
            else httpx.Response(200, json={"message": {"content": VALID_PROPOSAL_JSON}})
        )
    )
    ollama = OllamaProvider(
        base_url="http://127.0.0.1:11434",
        model_name="qwen2.5:7b-instruct-q4_K_M",
        transport=ollama_transport,
    )
    assert ollama.check_health().status == "healthy"
    raw = ollama.generate(prompt, timeout_s=5.0)
    assert raw.raw_text == VALID_PROPOSAL_JSON

    # Verify LlamaCpp sends Authorization header and parses OpenAI-style response
    seen_auth: list[str] = []

    def _llama_handler(request: httpx.Request) -> httpx.Response:
        seen_auth.append(request.headers.get("Authorization", ""))
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "ok"})
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": VALID_PROPOSAL_JSON}}]},
        )

    llama = LlamaCppProvider(
        base_url="https://fallback.example.invalid",
        model_name="qwen2.5-7b-remote",
        provider_name="remote_api",
        api_key=REMOTE_KEY,
        transport=httpx.MockTransport(_llama_handler),
    )
    assert llama.check_health().status == "healthy"
    raw_llama = llama.generate(prompt, timeout_s=5.0)
    assert raw_llama.raw_text == VALID_PROPOSAL_JSON
    assert f"Bearer {REMOTE_KEY}" in seen_auth


def test_fallback_chain_local_to_remote_to_structured_form() -> None:
    prompt = build_copilot_prompt("Mark Rider 4 unavailable for 30 minutes")

    # 1. Local healthy -> uses local with fallback_mode="none"
    chain_local = FallbackProviderChain(
        local_provider=_FakeProvider(
            name="ollama", model="qwen-local", response_text=VALID_PROPOSAL_JSON
        ),
        remote_fallback_provider=_FakeProvider(
            name="remote_api", model="qwen-remote", response_text=VALID_PROPOSAL_JSON
        ),
    )
    res_local = chain_local.propose(prompt, timeout_s=5.0)
    assert res_local.outcome is not None
    assert res_local.fallback_mode == "none"
    assert res_local.provider_name == "ollama"

    # 2. Local timeout -> falls back to remote_api
    chain_remote = FallbackProviderChain(
        local_provider=_FakeProvider(
            name="ollama", model="qwen-local", error=ProviderTimeoutError("timed out")
        ),
        remote_fallback_provider=_FakeProvider(
            name="remote_api", model="qwen-remote", response_text=VALID_PROPOSAL_JSON
        ),
    )
    res_remote = chain_remote.propose(prompt, timeout_s=5.0)
    assert res_remote.outcome is not None
    assert res_remote.fallback_mode == "remote_api"
    assert res_remote.provider_name == "remote_api"
    assert res_remote.error_codes == ("ollama:provider_timeout",)

    # 3. Local offline + remote malformed -> structured_form fallback (never fake success)
    chain_form = FallbackProviderChain(
        local_provider=_FakeProvider(
            name="ollama", model="qwen-local", error=ProviderUnavailableError("PC offline")
        ),
        remote_fallback_provider=_FakeProvider(
            name="remote_api",
            model="qwen-remote",
            error=ProviderMalformedResponseError("bad payload"),
        ),
    )
    res_form = chain_form.propose(prompt, timeout_s=5.0)
    assert res_form.outcome is None
    assert res_form.fallback_mode == "structured_form"
    assert res_form.error_codes == (
        "ollama:provider_unavailable",
        "remote_api:provider_malformed_response",
    )

    # 4. Malformed JSON from model also falls back cleanly
    chain_bad_json = FallbackProviderChain(
        local_provider=_FakeProvider(name="ollama", model="qwen-local", response_text="not json"),
    )
    res_bad_json = chain_bad_json.propose(prompt, timeout_s=5.0)
    assert res_bad_json.outcome is None
    assert res_bad_json.fallback_mode == "structured_form"
    assert res_bad_json.error_codes == ("ollama:malformed_json",)


def test_gateway_auth_rate_limit_validation_and_offline_health() -> None:
    now = [100.0]
    offline_chain = FallbackProviderChain(
        local_provider=_FakeProvider(
            name="ollama",
            model="qwen-local",
            error=ProviderUnavailableError("PC off"),
            healthy=False,
        )
    )
    app = create_gateway_app(
        _settings(max_rpm=2, max_chars=120),
        provider_chain=offline_chain,
        clock=lambda: now[0],
    )
    client = TestClient(app)

    # /health works even when local model is offline
    health = client.get("/health")
    assert health.status_code == 200
    health_body = health.json()
    assert health_body["status"] == "ok"
    assert health_body["provider_status"] == "unavailable"
    assert health_body["fallback_mode"] == "structured_form"
    assert GATEWAY_TOKEN not in health.text
    assert REMOTE_KEY not in health.text

    payload = {
        "actor_id": "dispatcher-1",
        "instruction": "Mark Rider 4 unavailable for 30 minutes",
        "locale": "en",
    }

    # Missing token -> 401
    assert client.post("/v1/propose", json=payload).status_code == 401

    # Wrong token -> 403
    assert (
        client.post(
            "/v1/propose",
            headers={"Authorization": "Bearer wrong-token"},
            json=payload,
        ).status_code
        == 403
    )

    auth_headers = {"Authorization": f"Bearer {GATEWAY_TOKEN}"}

    # Valid auth with offline PC -> returns explicit structured_form fallback (never fake action)
    first = client.post("/v1/propose", headers=auth_headers, json=payload)
    assert first.status_code == 200
    first_body = first.json()
    assert first_body["status"] == "fallback_structured_form"
    assert first_body["outcome"] is None
    assert first_body["fallback_mode"] == "structured_form"
    assert GATEWAY_TOKEN not in first.text
    assert REMOTE_KEY not in first.text

    # Oversized instruction -> 422
    too_long = client.post(
        "/v1/propose",
        headers=auth_headers,
        json={**payload, "instruction": "a" * 200},
    )
    assert too_long.status_code == 422

    # 3rd request within same 60s window for same actor -> 429 rate limited
    rate_limited = client.post("/v1/propose", headers=auth_headers, json=payload)
    assert rate_limited.status_code == 429

    # Advancing clock past 60s resets window
    now[0] += 61.0
    recovered = client.post("/v1/propose", headers=auth_headers, json=payload)
    assert recovered.status_code == 200
