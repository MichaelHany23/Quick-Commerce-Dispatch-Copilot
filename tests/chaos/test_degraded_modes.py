"""Chaos and degraded-mode resilience drills for DispatchIQ (R03).

Exercises:
1. Database unavailable -> /health stays 200 ok, /ready fails with 503 database=unavailable
2. Worker job queue unavailable -> /ready fails with 503 worker_queue=unavailable
3. Solver timeout/failure -> O03 fallback ladder retains degraded/prior plan (never silent empty)
4. Local LLM/PC unavailable -> C03/C04 returns explicit structured_form fallback
"""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from uuid import UUID

from dispatchiq_api.main import create_app
from dispatchiq_api.settings import APISettings
from dispatchiq_copilot.prompts import build_copilot_prompt
from dispatchiq_copilot.providers import FallbackProviderChain, ProviderUnavailableError
from dispatchiq_core.models import (
    DegradedReason,
    DispatchProblem,
    GeoPoint,
    Order,
    OrderItem,
    OrderStatus,
    PlanStatus,
    Rider,
    RiderCapacity,
    RiderStatus,
    Store,
    VehicleType,
)
from dispatchiq_optimizer.fallback import (
    FallbackBranch,
    FallbackLadderConfig,
    solve_with_fallback,
)
from fastapi.testclient import TestClient


class _DownProvider:
    @property
    def provider_name(self) -> str:
        return "ollama"

    @property
    def model_name(self) -> str:
        return "qwen2.5:7b-instruct-q4_K_M"

    def generate(self, prompt: object, *, timeout_s: float) -> object:
        del prompt, timeout_s
        raise ProviderUnavailableError("Workstation tunnel down")

    def check_health(self, *, timeout_s: float = 3.0) -> object:
        del timeout_s
        raise ProviderUnavailableError("Workstation tunnel down")


def test_chaos_database_unavailable_keeps_liveness_ok_and_fails_readiness() -> None:
    app = create_app(
        settings=APISettings(
            app_env="local",
            database_url="postgresql://dispatchiq@127.0.0.1:55432/dispatchiq_test",
        )
    )
    app.state.engine = None  # Simulate DB engine unavailable
    client = TestClient(app)

    assert client.get("/health").status_code == 200
    ready = client.get("/ready")
    assert ready.status_code == 503
    body = ready.json()
    assert body["status"] == "not_ready"
    assert body["database"] == "unavailable"
    assert body["worker_queue"] == "unavailable"


def test_chaos_solver_failure_triggers_explicit_degraded_fallback() -> None:
    now = datetime(2026, 12, 25, 10, 0, tzinfo=UTC)
    store_id = UUID("11111111-1111-4111-8111-111111111111")
    rider_id = UUID("22222222-2222-4222-8222-111111111111")
    order_id = UUID("33333333-3333-4333-8333-111111111111")

    store = Store(
        id=store_id,
        name="Chaos Store",
        location=GeoPoint(longitude=31.33, latitude=30.06),
        opens_at=time(6, 0),
        closes_at=time(23, 0),
        prep_time_s=180,
    )
    rider = Rider(
        id=rider_id,
        store_id=store_id,
        vehicle_type=VehicleType.SCOOTER,
        capacity=RiderCapacity(max_orders=3, max_weight_g=15_000),
        shift_start=now - timedelta(hours=1),
        shift_end=now + timedelta(hours=5),
        status=RiderStatus.AVAILABLE,
        current_location=GeoPoint(longitude=31.33, latitude=30.06),
    )
    order = Order(
        id=order_id,
        store_id=store_id,
        customer_location=GeoPoint(longitude=31.34, latitude=30.07),
        created_at=now - timedelta(minutes=5),
        ready_at=now,
        promised_by=now + timedelta(minutes=30),
        items=(OrderItem(sku="SKU-1", name="Water", quantity=1, unit_weight_g=1000),),
        weight_g=1000,
        status=OrderStatus.ACCEPTED,
        priority=1,
    )
    problem = DispatchProblem(
        store=store,
        riders=(rider,),
        orders=(order,),
        matrix_locations=(store.location, rider.current_location, order.customer_location),
        travel_time_matrix_s=(
            (0, 0, 300),
            (0, 0, 300),
            (300, 300, 0),
        ),
        decision_time=now,
    )

    def _failing_primary(_problem: DispatchProblem) -> object:
        raise TimeoutError("Injected OR-Tools solver timeout")

    fallback = solve_with_fallback(
        problem,
        primary_solver=_failing_primary,  # type: ignore[arg-type]
        prior_plan=None,
        config=FallbackLadderConfig(enable_heuristic_fallback=True),
    )
    assert fallback.branch is FallbackBranch.HEURISTIC_FALLBACK
    assert fallback.plan is not None
    assert fallback.plan.status is PlanStatus.DEGRADED
    assert fallback.plan.degraded_reason is DegradedReason.HEURISTIC_FALLBACK


def test_chaos_copilot_llm_unavailable_falls_back_to_structured_form() -> None:
    chain = FallbackProviderChain(local_provider=_DownProvider())  # type: ignore[arg-type]
    prompt = build_copilot_prompt("Mark Rider 4 unavailable for 30 minutes")
    result = chain.propose(prompt, timeout_s=2.0)

    assert result.outcome is None
    assert result.fallback_mode == "structured_form"
    assert result.provider_name == "structured_form_fallback"
    assert "ollama:provider_unavailable" in result.error_codes
