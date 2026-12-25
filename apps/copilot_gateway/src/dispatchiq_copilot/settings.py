"""Validated gateway settings with redacted secrets for the DispatchIQ copilot (C03)."""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

ProviderKind = Literal["ollama", "llamacpp", "disabled"]


def _validate_http_url(url: str, field_name: str) -> str:
    stripped = url.strip()
    parsed = urlparse(stripped)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"{field_name} must be a valid http:// or https:// URL")
    return stripped.rstrip("/")


class CopilotGatewaySettings(BaseModel):
    """Typed runtime configuration for the local copilot gateway.

    Secret fields use ``SecretStr`` so tokens and API keys are never exposed in ``repr()``,
    ``str()``, or structured logs.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    provider_kind: ProviderKind = "ollama"
    local_model_url: str = "http://127.0.0.1:11434"
    local_model_name: str = Field(
        default="qwen2.5:7b-instruct-q4_K_M", min_length=1, max_length=128
    )
    fallback_api_url: str | None = None
    fallback_api_model: str | None = Field(default=None, min_length=1, max_length=128)
    fallback_api_key: SecretStr | None = None
    gateway_auth_token: SecretStr
    request_timeout_s: float = Field(default=15.0, ge=1.0, le=60.0)
    max_message_chars: int = Field(default=1000, ge=1, le=2000)
    max_requests_per_minute: int = Field(default=30, ge=1, le=300)

    @field_validator("local_model_url")
    @classmethod
    def _check_local_url(cls, value: str) -> str:
        return _validate_http_url(value, "local_model_url")

    @field_validator("fallback_api_url")
    @classmethod
    def _check_fallback_url(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        return _validate_http_url(value, "fallback_api_url")

    @field_validator("gateway_auth_token")
    @classmethod
    def _check_auth_token(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().strip():
            raise ValueError("gateway_auth_token must not be empty")
        return value

    @model_validator(mode="after")
    def _check_fallback_consistency(self) -> CopilotGatewaySettings:
        if self.fallback_api_url is not None and not self.fallback_api_model:
            raise ValueError("fallback_api_model is required when fallback_api_url is configured")
        return self

    def safe_summary(self) -> dict[str, object]:
        """Return a log-safe dictionary with all secret fields redacted."""
        return {
            "provider_kind": self.provider_kind,
            "local_model_url": self.local_model_url,
            "local_model_name": self.local_model_name,
            "fallback_configured": self.fallback_api_url is not None,
            "fallback_api_model": self.fallback_api_model,
            "request_timeout_s": self.request_timeout_s,
            "max_message_chars": self.max_message_chars,
            "max_requests_per_minute": self.max_requests_per_minute,
        }

    @classmethod
    def from_env(
        cls,
        environ: Mapping[str, str] | None = None,
    ) -> CopilotGatewaySettings:
        """Load and validate gateway settings from environment variables."""
        env = os.environ if environ is None else environ
        raw_token = env.get("COPILOT_GATEWAY_AUTH_TOKEN", "")
        raw_fallback_key = env.get("COPILOT_FALLBACK_API_KEY")
        raw_fallback_url = env.get("COPILOT_FALLBACK_API_URL")
        raw_fallback_model = env.get("COPILOT_FALLBACK_API_MODEL")
        raw_provider = env.get("COPILOT_PROVIDER_KIND", "ollama").strip().lower()
        if raw_provider not in ("ollama", "llamacpp", "disabled"):
            raise ValueError(
                f"Unsupported COPILOT_PROVIDER_KIND '{raw_provider}'. "
                "Expected one of: ollama, llamacpp, disabled."
            )
        provider_kind: ProviderKind = raw_provider  # type: ignore[assignment]

        return cls(
            provider_kind=provider_kind,
            local_model_url=env.get("COPILOT_LOCAL_MODEL_URL", "http://127.0.0.1:11434"),
            local_model_name=env.get("COPILOT_LOCAL_MODEL_NAME", "qwen2.5:7b-instruct-q4_K_M"),
            fallback_api_url=raw_fallback_url or None,
            fallback_api_model=raw_fallback_model or None,
            fallback_api_key=SecretStr(raw_fallback_key) if raw_fallback_key else None,
            gateway_auth_token=SecretStr(raw_token),
            request_timeout_s=float(env.get("COPILOT_REQUEST_TIMEOUT_S", "15.0")),
            max_message_chars=int(env.get("COPILOT_MAX_MESSAGE_CHARS", "1000")),
            max_requests_per_minute=int(env.get("COPILOT_MAX_REQUESTS_PER_MINUTE", "30")),
        )


__all__ = ["CopilotGatewaySettings", "ProviderKind"]
