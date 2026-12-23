"""Unit tests for the T09 read-only post-deployment smoke check script."""

from __future__ import annotations

import json

from infra.ci.smoke_check import HttpResponse, run_smoke_checks


def test_smoke_checks_pass_when_all_endpoints_are_healthy_and_auth_fails_closed() -> None:
    secret_token = "eyJ.secret.token"

    def fake_fetch(url: str, headers: dict[str, str], timeout_s: float) -> HttpResponse:
        del timeout_s
        if url.endswith("/health"):
            return HttpResponse(200, json.dumps({"status": "ok"}), {})
        if url.endswith("/ready"):
            return HttpResponse(
                200,
                json.dumps({"status": "ready", "database": "ok", "worker_queue": "ok"}),
                {},
            )
        if url.endswith("/api/v1/orders"):
            return HttpResponse(401, json.dumps({"code": "unauthenticated"}), {})
        if url.endswith("/api/v1/auth/me"):
            assert headers.get("Authorization") == f"Bearer {secret_token}"
            return HttpResponse(
                200, json.dumps({"actor_id": "smoke-viewer", "roles": ["viewer"]}), {}
            )
        if url.endswith("/api/v1/plan/current"):
            return HttpResponse(200, json.dumps({"status": "no_plan", "plan": None}), {})
        if url.endswith("/api/v1/forecast"):
            return HttpResponse(200, json.dumps({"freshness_status": "missing", "buckets": []}), {})
        if url.startswith("https://web.example.com"):
            return HttpResponse(200, "<!doctype html><html><body>DispatchIQ</body></html>", {})
        return HttpResponse(404, "not found", {})

    ok, results = run_smoke_checks(
        api_url="https://api.example.com",
        web_url="https://web.example.com",
        bearer_token=secret_token,
        fetcher=fake_fetch,
    )
    assert ok is True
    assert len(results) == 7
    assert all(r.passed for r in results)
    # Secret token must never appear in any check detail.
    assert all(secret_token not in r.detail for r in results)


def test_smoke_checks_fail_when_ready_503_or_auth_accidentally_open() -> None:
    def broken_fetch(url: str, headers: dict[str, str], timeout_s: float) -> HttpResponse:
        del headers, timeout_s
        if url.endswith("/health"):
            return HttpResponse(200, json.dumps({"status": "ok"}), {})
        if url.endswith("/ready"):
            return HttpResponse(
                503,
                json.dumps({"status": "not_ready", "database": "error", "worker_queue": "error"}),
                {},
            )
        if url.endswith("/api/v1/orders"):
            return HttpResponse(200, json.dumps({"items": []}), {})  # accidentally open!
        return HttpResponse(404, "", {})

    ok, results = run_smoke_checks(
        api_url="https://api.example.com",
        fetcher=broken_fetch,
    )
    assert ok is False
    by_name = {r.name: r.passed for r in results}
    assert by_name["api_health"] is True
    assert by_name["api_ready"] is False
    assert by_name["api_auth_fail_closed"] is False
