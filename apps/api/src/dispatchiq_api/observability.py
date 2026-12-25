"""Structured redacted logging, low-cardinality Prometheus metrics, and Sentry hook (R01).

Never emits credentials, authorization headers, raw prompts, or high-cardinality entity IDs
as Prometheus metric labels.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

REDACTED_KEYS: frozenset[str] = frozenset(
    {
        "authorization",
        "token",
        "access_token",
        "refresh_token",
        "api_key",
        "secret",
        "password",
        "gateway_auth_token",
        "fallback_api_key",
        "prompt",
        "instruction",
        "customer_name",
        "customer_phone",
        "address",
    }
)


def redact_mapping(payload: dict[str, Any]) -> dict[str, Any]:
    """Recursively redact sensitive keys from structured log context dictionaries."""
    sanitized: dict[str, Any] = {}
    for key, value in payload.items():
        if key.lower() in REDACTED_KEYS:
            sanitized[key] = "[REDACTED]"
        elif isinstance(value, dict):
            sanitized[key] = redact_mapping(value)
        elif isinstance(value, list):
            sanitized[key] = [
                redact_mapping(item) if isinstance(item, dict) else item for item in value
            ]
        else:
            sanitized[key] = value
    return sanitized


class RedactingJsonFormatter(logging.Formatter):
    """Structured JSON log formatter carrying request/correlation IDs with secret redaction."""

    def format(self, record: logging.LogRecord) -> str:
        base: dict[str, Any] = {
            "timestamp_utc": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for attr in ("request_id", "correlation_id", "job_id", "component"):
            val = getattr(record, attr, None)
            if val is not None:
                base[attr] = str(val)
        extra = getattr(record, "structured_fields", None)
        if isinstance(extra, dict):
            base["fields"] = redact_mapping(extra)
        return json.dumps(base, sort_keys=True, ensure_ascii=False)


class LowCardinalityMetrics:
    """Thread-safe Prometheus text exposition registry with bounded label cardinality."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._http_requests: dict[tuple[str, str, str], int] = defaultdict(int)
        self._http_duration_sum: dict[tuple[str, str], float] = defaultdict(float)
        self._http_duration_count: dict[tuple[str, str], int] = defaultdict(int)
        self._replan_jobs: dict[tuple[str, str], int] = defaultdict(int)
        self._solver_fallbacks: dict[str, int] = defaultdict(int)
        self._copilot_proposals: dict[tuple[str, str], int] = defaultdict(int)

    def record_http_request(
        self, *, method: str, route: str, status_code: int, duration_s: float
    ) -> None:
        status_class = f"{status_code // 100}xx"
        with self._lock:
            self._http_requests[(method.upper(), route, status_class)] += 1
            self._http_duration_sum[(method.upper(), route)] += max(0.0, duration_s)
            self._http_duration_count[(method.upper(), route)] += 1

    def record_replan_job(self, *, status: str, trigger: str) -> None:
        with self._lock:
            self._replan_jobs[(status, trigger)] += 1

    def record_solver_fallback(self, *, reason: str) -> None:
        with self._lock:
            self._solver_fallbacks[reason] += 1

    def record_copilot_proposal(self, *, status: str, fallback_mode: str) -> None:
        with self._lock:
            self._copilot_proposals[(status, fallback_mode)] += 1

    def render_prometheus_text(self) -> str:
        lines: list[str] = [
            "# HELP dispatchiq_http_requests_total HTTP requests by method, route, status.",
            "# TYPE dispatchiq_http_requests_total counter",
        ]
        with self._lock:
            for (method, route, status_class), count in sorted(self._http_requests.items()):
                lines.append(
                    f'dispatchiq_http_requests_total{{method="{method}",route="{route}",'
                    f'status_class="{status_class}"}} {count}'
                )
            lines.extend(
                [
                    "# HELP dispatchiq_http_request_duration_seconds_sum HTTP duration sum (s).",
                    "# TYPE dispatchiq_http_request_duration_seconds_sum counter",
                ]
            )
            for (method, route), total_s in sorted(self._http_duration_sum.items()):
                lines.append(
                    f'dispatchiq_http_request_duration_seconds_sum{{method="{method}",'
                    f'route="{route}"}} {total_s:.6f}'
                )
            lines.extend(
                [
                    "# HELP dispatchiq_http_request_duration_seconds_count HTTP duration count.",
                    "# TYPE dispatchiq_http_request_duration_seconds_count counter",
                ]
            )
            for (method, route), count in sorted(self._http_duration_count.items()):
                lines.append(
                    f'dispatchiq_http_request_duration_seconds_count{{method="{method}",'
                    f'route="{route}"}} {count}'
                )
            lines.extend(
                [
                    "# HELP dispatchiq_replan_jobs_total Re-plan jobs by status and trigger.",
                    "# TYPE dispatchiq_replan_jobs_total counter",
                ]
            )
            for (status, trigger), count in sorted(self._replan_jobs.items()):
                lines.append(
                    f'dispatchiq_replan_jobs_total{{status="{status}",trigger="{trigger}"}} {count}'
                )
            lines.extend(
                [
                    "# HELP dispatchiq_solver_fallback_total Solver fallback count by reason.",
                    "# TYPE dispatchiq_solver_fallback_total counter",
                ]
            )
            for reason, count in sorted(self._solver_fallbacks.items()):
                lines.append(f'dispatchiq_solver_fallback_total{{reason="{reason}"}} {count}')
            lines.extend(
                [
                    "# HELP dispatchiq_copilot_proposals_total Copilot proposals by status/mode.",
                    "# TYPE dispatchiq_copilot_proposals_total counter",
                ]
            )
            for (status, fallback_mode), count in sorted(self._copilot_proposals.items()):
                lines.append(
                    f'dispatchiq_copilot_proposals_total{{status="{status}",'
                    f'fallback_mode="{fallback_mode}"}} {count}'
                )

        lines.append("")
        return "\n".join(lines)


def configure_sentry(
    *,
    dsn: str | None = None,
    environment: str = "local",
    release: str | None = None,
) -> bool:
    """Optionally initialize Sentry error reporting when SENTRY_DSN is configured."""
    resolved_dsn = dsn if dsn is not None else os.environ.get("SENTRY_DSN")
    if not resolved_dsn or not resolved_dsn.strip():
        return False
    try:
        import sentry_sdk  # type: ignore[import-not-found]

        sentry_sdk.init(
            dsn=resolved_dsn.strip(),
            environment=environment,
            release=release,
            send_default_pii=False,
        )
        return True
    except ImportError:
        return False


API_METRICS = LowCardinalityMetrics()

__all__ = [
    "API_METRICS",
    "REDACTED_KEYS",
    "LowCardinalityMetrics",
    "RedactingJsonFormatter",
    "configure_sentry",
    "redact_mapping",
]
