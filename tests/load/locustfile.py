"""Locust load-test workload for DispatchIQ R03 (target: 50 dashboards, 500 orders/minute).

Run against local Docker Compose or staging ONLY (never against production):
    locust -f tests/load/locustfile.py --host http://127.0.0.1:8000 \\
        --users 50 --spawn-rate 10 --run-time 2m
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

try:
    from locust import HttpUser, between, task
except ImportError:  # pragma: no cover - optional load-test runner dependency

    class HttpUser:  # type: ignore[no-redef]
        pass

    def between(min_wait: float, max_wait: float) -> float:  # type: ignore[misc]
        return (min_wait + max_wait) / 2.0

    def task(weight: int = 1):  # type: ignore[no-untyped-def]
        def _decorator(fn):  # type: ignore[no-untyped-def]
            return fn

        return _decorator


DEFAULT_STORE_ID = os.environ.get("LOAD_TEST_STORE_ID", "11111111-1111-4111-8111-111111111111")
AUTH_TOKEN = os.environ.get("LOAD_TEST_AUTH_TOKEN", "")


def _headers(*, include_idempotency: bool = False) -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if AUTH_TOKEN:
        headers["Authorization"] = f"Bearer {AUTH_TOKEN}"
    if include_idempotency:
        headers["Idempotency-Key"] = str(uuid4())
    return headers


class DashboardUser(HttpUser):
    """Simulates concurrent dispatcher dashboards polling plans, orders, riders, and KPIs."""

    wait_time = between(1.0, 3.0)

    @task(4)
    def read_current_plan(self) -> None:
        self.client.get(
            f"/api/v1/plan/current?store_id={DEFAULT_STORE_ID}",
            headers=_headers(),
            name="/api/v1/plan/current",
        )

    @task(3)
    def list_orders(self) -> None:
        self.client.get(
            f"/api/v1/orders?store_id={DEFAULT_STORE_ID}&limit=50",
            headers=_headers(),
            name="/api/v1/orders",
        )

    @task(2)
    def list_riders(self) -> None:
        self.client.get(
            f"/api/v1/riders?store_id={DEFAULT_STORE_ID}&limit=50",
            headers=_headers(),
            name="/api/v1/riders",
        )

    @task(1)
    def check_health(self) -> None:
        self.client.get("/health", name="/health")


class OrderIngestionUser(HttpUser):
    """Simulates high-rate synthetic order ingestion (target 500 orders/minute)."""

    wait_time = between(0.2, 0.5)

    @task
    def ingest_order(self) -> None:
        now = datetime.now(UTC)
        payload = {
            "store_id": DEFAULT_STORE_ID,
            "customer_location": {"type": "Point", "coordinates": [31.33, 30.06]},
            "created_at": now.isoformat().replace("+00:00", "Z"),
            "ready_at": (now + timedelta(minutes=3)).isoformat().replace("+00:00", "Z"),
            "promised_by": (now + timedelta(minutes=25)).isoformat().replace("+00:00", "Z"),
            "items": [
                {
                    "sku": "LOAD-MILK-1L",
                    "name": "Load Test Milk",
                    "quantity": 1,
                    "unit_weight_g": 1000,
                }
            ],
            "weight_g": 1000,
            "priority": 1,
        }
        self.client.post(
            "/api/v1/orders",
            json=payload,
            headers=_headers(include_idempotency=True),
            name="/api/v1/orders [POST]",
        )
