"""Read-only post-deployment HTTP smoke check for T09 / R04 verification.

Verifies:
- ``GET /health`` -> 200 (``status == "ok"``)
- ``GET /ready`` -> 200 (``status == "ready"``, ``database == "ok"``, ``worker_queue == "ok"``)
- Unauthenticated ``GET /api/v1/orders`` -> 401 (proves auth is NOT accidentally disabled)
- Optional authenticated checks (when ``SMOKE_BEARER_TOKEN`` env var is set):
  - ``GET /api/v1/auth/me`` -> 200 (and verifies bearer token is NOT echoed in response!)
  - ``GET /api/v1/plan/current`` -> 200
  - ``GET /api/v1/forecast`` -> 200
- Optional web URL check (``--web-url``): ``GET /`` -> 200 HTML response

Never logs bearer tokens or credentials. Exits 0 only when all checks pass.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class HttpResponse:
    status: int
    body: str
    headers: dict[str, str]


HttpFetcher = Callable[[str, dict[str, str], float], HttpResponse]


def _default_fetch(url: str, headers: dict[str, str], timeout_s: float) -> HttpResponse:
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            return HttpResponse(
                status=int(resp.status),
                body=resp.read().decode("utf-8", errors="replace"),
                headers={k.lower(): v for k, v in resp.headers.items()},
            )
    except urllib.error.HTTPError as exc:
        return HttpResponse(
            status=int(exc.code),
            body=exc.read().decode("utf-8", errors="replace"),
            headers={k.lower(): v for k, v in exc.headers.items()},
        )


@dataclass(frozen=True)
class SmokeCheckResult:
    name: str
    passed: bool
    detail: str


def run_smoke_checks(
    *,
    api_url: str,
    web_url: str | None = None,
    bearer_token: str | None = None,
    timeout_s: float = 10.0,
    fetcher: HttpFetcher | None = None,
) -> tuple[bool, list[SmokeCheckResult]]:
    """Execute all non-destructive deployment smoke checks and return (all_ok, results)."""
    fetch = fetcher if fetcher is not None else _default_fetch
    base_api = api_url.rstrip("/")
    results: list[SmokeCheckResult] = []

    def _safe_json(body: str) -> dict[str, Any] | None:
        try:
            parsed = json.loads(body)
            return parsed if isinstance(parsed, dict) else None
        except json.JSONDecodeError:
            return None

    # 1. Process liveness: GET /health
    health = fetch(f"{base_api}/health", {}, timeout_s)
    health_json = _safe_json(health.body)
    results.append(
        SmokeCheckResult(
            name="api_health",
            passed=health.status == 200 and (health_json or {}).get("status") == "ok",
            detail=f"status={health.status}",
        )
    )

    # 2. Readiness: GET /ready
    ready = fetch(f"{base_api}/ready", {}, timeout_s)
    ready_json = _safe_json(ready.body)
    ready_ok = (
        ready.status == 200
        and (ready_json or {}).get("status") == "ready"
        and (ready_json or {}).get("database") == "ok"
        and (ready_json or {}).get("worker_queue") == "ok"
    )
    results.append(
        SmokeCheckResult(
            name="api_ready",
            passed=ready_ok,
            detail=f"status={ready.status} body_status={(ready_json or {}).get('status')}",
        )
    )

    # 3. Auth fail-closed check: unauthenticated /api/v1/orders MUST return 401.
    unauth = fetch(f"{base_api}/api/v1/orders", {}, timeout_s)
    results.append(
        SmokeCheckResult(
            name="api_auth_fail_closed",
            passed=unauth.status == 401,
            detail=f"unauthenticated_status={unauth.status} (expected 401)",
        )
    )

    # 4. Optional authenticated read checks (token never echoed or logged).
    if bearer_token:
        auth_headers = {"Authorization": f"Bearer {bearer_token}"}
        me = fetch(f"{base_api}/api/v1/auth/me", auth_headers, timeout_s)
        token_leaked = bearer_token in me.body
        results.append(
            SmokeCheckResult(
                name="api_auth_me",
                passed=me.status == 200 and not token_leaked,
                detail=f"status={me.status} token_leaked={token_leaked}",
            )
        )
        plan = fetch(f"{base_api}/api/v1/plan/current", auth_headers, timeout_s)
        results.append(
            SmokeCheckResult(
                name="api_plan_current",
                passed=plan.status == 200,
                detail=f"status={plan.status}",
            )
        )
        forecast = fetch(f"{base_api}/api/v1/forecast", auth_headers, timeout_s)
        results.append(
            SmokeCheckResult(
                name="api_forecast",
                passed=forecast.status == 200,
                detail=f"status={forecast.status}",
            )
        )

    # 5. Optional web frontend check.
    if web_url:
        web = fetch(web_url.rstrip("/") + "/", {}, timeout_s)
        web_ok = web.status == 200 and "<html" in web.body.lower()
        results.append(
            SmokeCheckResult(
                name="web_index",
                passed=web_ok,
                detail=f"status={web.status}",
            )
        )

    all_passed = all(r.passed for r in results)
    return all_passed, results


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run T09 read-only post-deployment smoke checks.")
    parser.add_argument("--api-url", required=True, help="Deployed API base URL (HTTPS).")
    parser.add_argument("--web-url", default=None, help="Deployed Web base URL (HTTPS).")
    parser.add_argument("--timeout-s", type=float, default=10.0)
    args = parser.parse_args(argv)

    token = os.environ.get("SMOKE_BEARER_TOKEN", "").strip() or None
    ok, results = run_smoke_checks(
        api_url=args.api_url,
        web_url=args.web_url,
        bearer_token=token,
        timeout_s=args.timeout_s,
    )
    summary = {
        "ok": ok,
        "checks": [{"name": r.name, "passed": r.passed, "detail": r.detail} for r in results],
    }
    print(json.dumps(summary, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
