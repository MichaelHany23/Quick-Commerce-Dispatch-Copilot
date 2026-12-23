"""Deterministic tests for the M07 forecast-aware dispatch ablation runner."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, time, timedelta
from uuid import UUID

from dispatchiq_core.events import (
    AggregateType,
    EventEnvelope,
    EventType,
    OrderCreatedPayload,
)
from dispatchiq_core.models import (
    ActorRef,
    ActorType,
    GeoPoint,
    OrderItem,
    Rider,
    RiderCapacity,
    RiderStatus,
    Store,
    VehicleType,
)
from dispatchiq_core.ports import TravelTimeMatrixResult
from dispatchiq_optimizer.benchmark import BenchmarkConfig, BenchmarkDayInput

from evals.run_forecast_ablation import (
    DecisionTimeSignalTravelProvider,
    render_ablation_markdown,
    run_forecast_ablation,
)

T0 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
STORE_ID = UUID("00000000-0000-4000-8000-000000000070")
STORE_LOC = GeoPoint(latitude=30.0444, longitude=31.2357)


class _DeterministicBaseProvider:
    def compute_matrix(self, locations: Sequence[GeoPoint]) -> TravelTimeMatrixResult:
        rows: list[tuple[int | None, ...]] = []
        for a in locations:
            row: list[int | None] = []
            for b in locations:
                if a == b:
                    row.append(0)
                else:
                    dist = abs(a.latitude - b.latitude) + abs(a.longitude - b.longitude)
                    row.append(max(20, int(round(dist * 20_000))))
            rows.append(tuple(row))
        return TravelTimeMatrixResult(
            matrix_s=tuple(rows),
            source_name="test_base",
            source_version="1",
        )


def _make_day(day_id: str, seed: int) -> BenchmarkDayInput:
    store = Store(
        id=STORE_ID,
        name="Ablation Store",
        location=STORE_LOC,
        opens_at=time(8, 0),
        closes_at=time(23, 0),
        prep_time_s=0,
    )
    riders = (
        Rider(
            id=UUID(int=91_000 + seed * 10 + 1),
            store_id=STORE_ID,
            vehicle_type=VehicleType.SCOOTER,
            capacity=RiderCapacity(max_orders=4, max_weight_g=10_000),
            shift_start=T0 - timedelta(hours=1),
            shift_end=T0 + timedelta(hours=4),
            status=RiderStatus.AVAILABLE,
            current_location=GeoPoint(latitude=30.0450, longitude=31.2360),
        ),
    )
    events: list[EventEnvelope] = []
    for idx in range(3):
        occurred = T0 + timedelta(minutes=idx * 5)
        order_id = UUID(int=92_000 + seed * 100 + idx)
        payload = OrderCreatedPayload(
            order_id=order_id,
            store_id=STORE_ID,
            customer_location=GeoPoint(
                latitude=round(30.0465 + idx * 0.002 + seed * 0.0002, 6),
                longitude=round(31.2375 + idx * 0.002 + seed * 0.0002, 6),
            ),
            created_at=occurred,
            ready_at=occurred + timedelta(minutes=1),
            promised_by=occurred + timedelta(minutes=30),
            items=(OrderItem(sku=f"SKU-{idx}", name="Item", quantity=1, unit_weight_g=1000),),
            weight_g=1000,
        )
        events.append(
            EventEnvelope(
                event_id=UUID(int=93_000 + seed * 100 + idx),
                event_type=EventType.ORDER_CREATED,
                aggregate_type=AggregateType.ORDER,
                aggregate_id=order_id,
                occurred_at=occurred,
                received_at=occurred,
                idempotency_key=f"ablation-order-{seed}-{idx}",
                actor=ActorRef(type=ActorType.SIMULATOR, id="sim"),
                payload=payload.model_dump(mode="json"),
            )
        )
    return BenchmarkDayInput(
        day_id=day_id,
        seed=seed,
        store=store,
        riders=riders,
        events=tuple(events),
    )


def test_forecast_ablation_replays_both_variants_reproducibly_and_renders_report() -> None:
    days = (_make_day("2026-12-01", seed=1), _make_day("2026-12-02", seed=2))
    base_provider = _DeterministicBaseProvider()
    signal_provider = DecisionTimeSignalTravelProvider(
        base_provider,
        correction_factor=1.15,
        model_version="travel_time_residual_v1",
    )
    cfg = BenchmarkConfig(solver_time_limit_ms=100, bootstrap_resamples=200, bootstrap_seed=7)
    meta = {
        "feature_version": 1,
        "signal_model_version": "travel_time_residual_v1",
        "simulator_config_hash": "a" * 64,
        "git_commit_sha": "testsha",
    }

    r1 = run_forecast_ablation(
        days,
        baseline_provider=base_provider,
        signal_provider=signal_provider,
        config=cfg,
        metadata=meta,
    )
    r2 = run_forecast_ablation(
        days,
        baseline_provider=base_provider,
        signal_provider=signal_provider,
        config=cfg,
        metadata=meta,
    )

    assert len(r1.report_hash) == 64
    assert r1.greedy_ablation.sample_size == 2
    assert r1.optimizer_ablation.sample_size == 2
    assert len(r1.greedy_ablation.comparisons) == 8
    assert len(r1.optimizer_ablation.comparisons) == 8

    # Logical metrics are 100% reproducible across repeated runs.
    for arm1, arm2 in (
        (r1.greedy_ablation, r2.greedy_ablation),
        (r1.optimizer_ablation, r2.optimizer_ablation),
    ):
        for d1, d2 in zip(arm1.signal_days, arm2.signal_days, strict=True):
            assert d1.assigned_orders == d2.assigned_orders
            assert d1.late_order_rate == d2.late_order_rate
            assert d1.avg_lateness_s == d2.avg_lateness_s
            assert d1.distance_per_order_m == d2.distance_per_order_m

    md = render_ablation_markdown(r1)
    assert "Synthetic-Data & Evidence Disclosure" in md
    assert "Greedy Baseline: Signals Enabled vs. Disabled" in md
    assert "OR-Tools Rolling Optimizer: Signals Enabled vs. Disabled" in md
    assert r1.report_hash in md
