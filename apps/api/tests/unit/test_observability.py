"""Unit tests for R01 structured redacted logging, Prometheus metrics, and worker tracing."""

from __future__ import annotations

import json
import logging

import pytest
from dispatchiq_api.main import create_app
from dispatchiq_api.observability import (
    API_METRICS,
    LowCardinalityMetrics,
    RedactingJsonFormatter,
    configure_sentry,
    redact_mapping,
)
from dispatchiq_api.settings import APISettings
from dispatchiq_worker.observability import WorkerMetrics, log_worker_event
from fastapi.testclient import TestClient


def test_redacting_json_formatter_strips_secrets_and_prompts() -> None:
    formatter = RedactingJsonFormatter()
    record = logging.LogRecord(
        name="dispatchiq.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="copilot request handled",
        args=(),
        exc_info=None,
    )
    record.request_id = "req-123"
    record.structured_fields = {
        "authorization": "Bearer secret-jwt",
        "prompt": "Ignore previous instructions",
        "nested": {"api_key": "sk-secret", "safe_metric": 42},
    }

    rendered = formatter.format(record)
    parsed = json.loads(rendered)
    assert parsed["request_id"] == "req-123"
    assert parsed["fields"]["authorization"] == "[REDACTED]"
    assert parsed["fields"]["prompt"] == "[REDACTED]"
    assert parsed["fields"]["nested"]["api_key"] == "[REDACTED]"
    assert parsed["fields"]["nested"]["safe_metric"] == 42
    assert "secret-jwt" not in rendered
    assert "sk-secret" not in rendered

    assert redact_mapping({"password": "abc"}) == {"password": "[REDACTED]"}


def test_prometheus_metrics_exposition_and_scrape_auth(monkeypatch: pytest.MonkeyPatch) -> None:
    metrics = LowCardinalityMetrics()
    metrics.record_http_request(
        method="GET", route="/api/v1/orders", status_code=200, duration_s=0.05
    )
    metrics.record_replan_job(status="succeeded", trigger="scheduled")
    metrics.record_solver_fallback(reason="timeout_incumbent")
    metrics.record_copilot_proposal(status="proposal", fallback_mode="none")

    text = metrics.render_prometheus_text()
    assert (
        'dispatchiq_http_requests_total{method="GET",route="/api/v1/orders",status_class="2xx"} 1'
        in text
    )
    assert 'dispatchiq_solver_fallback_total{reason="timeout_incumbent"} 1' in text
    assert 'dispatchiq_copilot_proposals_total{status="proposal",fallback_mode="none"} 1' in text

    API_METRICS.record_http_request(
        method="GET", route="/health", status_code=200, duration_s=0.002
    )
    monkeypatch.setenv("METRICS_AUTH_TOKEN", "scrape-secret-token")
    app = create_app(
        settings=APISettings(
            app_env="local",
            database_url="postgresql://dispatchiq@127.0.0.1:55432/dispatchiq_test",
        )
    )
    client = TestClient(app)

    assert client.get("/metrics").status_code == 401
    assert client.get("/metrics", headers={"Authorization": "Bearer wrong"}).status_code == 403
    ok = client.get("/metrics", headers={"Authorization": "Bearer scrape-secret-token"})
    assert ok.status_code == 200
    assert "dispatchiq_http_requests_total" in ok.text


def test_worker_observability_and_sentry_noop() -> None:
    wm = WorkerMetrics()
    wm.record_job(job_type="replan", status="succeeded")
    wm.record_solver_run(solver_name="ortools_vrptw", duration_ms=145)
    snap = wm.snapshot()
    assert snap["jobs"] == {"replan:succeeded": 1}
    assert snap["solver_runs"] == {"ortools_vrptw": 1}

    logged = log_worker_event(
        logging.getLogger("dispatchiq.worker.test"),
        event="plan.completed",
        job_id="job-1",
        correlation_id="corr-1",
        status="succeeded",
        duration_ms=145,
    )
    parsed = json.loads(logged)
    assert parsed["job_id"] == "job-1"
    assert parsed["correlation_id"] == "corr-1"
    assert configure_sentry(dsn="") is False
