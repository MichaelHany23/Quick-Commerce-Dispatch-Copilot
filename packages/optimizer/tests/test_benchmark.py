"""Hand-calculated paired-statistics and deterministic replay tests for O05 benchmark."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, time, timedelta
from uuid import UUID

import pytest
from dispatchiq_core.errors import DomainValidationError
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
from dispatchiq_optimizer.benchmark import (
    BENCHMARK_VARIANTS,
    BenchmarkConfig,
    BenchmarkDayInput,
    bootstrap_paired_ci,
    compare_paired_metrics,
    render_markdown_report,
    run_paired_benchmark,
    wilcoxon_signed_rank,
)

T0 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
STORE_ID = UUID("00000000-0000-4000-8000-000000000050")
STORE_LOC = GeoPoint(latitude=30.0444, longitude=31.2357)


class _DeterministicProvider:
    def compute_matrix(self, locations: Sequence[GeoPoint]) -> TravelTimeMatrixResult:
        rows: list[tuple[int | None, ...]] = []
        for a in locations:
            row: list[int | None] = []
            for b in locations:
                if a == b:
                    row.append(0)
                else:
                    dist = abs(a.latitude - b.latitude) + abs(a.longitude - b.longitude)
                    row.append(max(15, int(round(dist * 20_000))))
            rows.append(tuple(row))
        return TravelTimeMatrixResult(
            matrix_s=tuple(rows),
            source_name="bench_test_manhattan",
            source_version="1",
        )


def test_wilcoxon_signed_rank_matches_exact_hand_calculation() -> None:
    # 5 strictly positive distinct diffs -> W = 0, exact two-sided p = 2 / 2^5 = 0.0625.
    stat_5, p_5 = wilcoxon_signed_rank([1.0, 2.0, 3.0, 4.0, 5.0])
    assert stat_5 == 0.0
    assert p_5 == pytest.approx(0.0625)

    # 6 strictly negative distinct diffs -> W = 0, exact two-sided p = 2 / 2^6 = 0.03125.
    stat_6, p_6 = wilcoxon_signed_rank([-1.0, -2.0, -3.0, -4.0, -5.0, -6.0])
    assert stat_6 == 0.0
    assert p_6 == pytest.approx(0.03125)

    # All-zero diffs -> W = 0.0, p = 1.0 (never NaN or crash).
    stat_zero, p_zero = wilcoxon_signed_rank([0.0, 0.0, 0.0, 0.0])
    assert stat_zero == 0.0
    assert p_zero == 1.0

    with pytest.raises(DomainValidationError):
        wilcoxon_signed_rank([])


def test_bootstrap_ci_and_compare_paired_metrics_verdicts_are_honest() -> None:
    # Strongly improved lower-is-better metric (6 distinct paired diffs).
    baseline = [100.0, 120.0, 110.0, 130.0, 140.0, 115.0]
    candidate_better = [70.0, 85.0, 72.0, 90.0, 95.0, 82.0]

    improved = compare_paired_metrics(
        baseline,
        candidate_better,
        metric_name="avg_lateness_s",
        lower_is_better=True,
        bootstrap_resamples=500,
        seed=7,
    )
    assert improved.sample_size == 6
    assert improved.mean_diff < 0.0
    assert improved.ci_lower <= improved.mean_diff <= improved.ci_upper < 0.0
    assert improved.wilcoxon_p_value == pytest.approx(0.03125)
    assert improved.outcome == "improved"

    # Reversed direction -> honestly reported as "regressed".
    regressed = compare_paired_metrics(
        candidate_better,
        baseline,
        metric_name="avg_lateness_s",
        lower_is_better=True,
        bootstrap_resamples=500,
        seed=7,
    )
    assert regressed.outcome == "regressed"

    # Mixed / noisy differences -> honestly reported as "inconclusive".
    inconclusive = compare_paired_metrics(
        [10.0, 10.0, 10.0, 10.0, 10.0, 10.0],
        [9.0, 11.0, 10.0, 12.0, 8.0, 10.0],
        metric_name="avg_lateness_s",
        lower_is_better=True,
        bootstrap_resamples=500,
        seed=7,
    )
    assert inconclusive.outcome == "inconclusive"

    # Bootstrap CI determinism with fixed seed.
    ci_a = bootstrap_paired_ci([-5.0, -3.0, -7.0, -2.0], n_resamples=500, seed=99)
    ci_b = bootstrap_paired_ci([-5.0, -3.0, -7.0, -2.0], n_resamples=500, seed=99)
    assert ci_a == ci_b


def _make_tiny_day(day_id: str, seed: int) -> BenchmarkDayInput:
    store = Store(
        id=STORE_ID,
        name="Benchmark Store",
        location=STORE_LOC,
        opens_at=time(8, 0),
        closes_at=time(23, 0),
        prep_time_s=0,
    )
    riders = (
        Rider(
            id=UUID(int=60_000 + seed * 10 + 1),
            store_id=STORE_ID,
            vehicle_type=VehicleType.SCOOTER,
            capacity=RiderCapacity(max_orders=4, max_weight_g=10_000),
            shift_start=T0 - timedelta(hours=1),
            shift_end=T0 + timedelta(hours=4),
            status=RiderStatus.AVAILABLE,
            current_location=GeoPoint(latitude=30.0450, longitude=31.2360),
        ),
        Rider(
            id=UUID(int=60_000 + seed * 10 + 2),
            store_id=STORE_ID,
            vehicle_type=VehicleType.SCOOTER,
            capacity=RiderCapacity(max_orders=4, max_weight_g=10_000),
            shift_start=T0 - timedelta(hours=1),
            shift_end=T0 + timedelta(hours=4),
            status=RiderStatus.AVAILABLE,
            current_location=GeoPoint(latitude=30.0480, longitude=31.2390),
        ),
    )
    events: list[EventEnvelope] = []
    for idx in range(4):
        occurred = T0 + timedelta(minutes=idx * 5)
        order_id = UUID(int=70_000 + seed * 100 + idx)
        loc = GeoPoint(
            latitude=round(30.0460 + idx * 0.002 + seed * 0.0002, 6),
            longitude=round(31.2370 + idx * 0.002 + seed * 0.0002, 6),
        )
        payload = OrderCreatedPayload(
            order_id=order_id,
            store_id=STORE_ID,
            customer_location=loc,
            created_at=occurred,
            ready_at=occurred + timedelta(minutes=1),
            promised_by=occurred + timedelta(minutes=30),
            items=(OrderItem(sku=f"SKU-{idx}", name="Item", quantity=1, unit_weight_g=1000),),
            weight_g=1000,
        )
        events.append(
            EventEnvelope(
                event_id=UUID(int=80_000 + seed * 100 + idx),
                event_type=EventType.ORDER_CREATED,
                aggregate_type=AggregateType.ORDER,
                aggregate_id=order_id,
                occurred_at=occurred,
                received_at=occurred,
                idempotency_key=f"bench-order-{seed}-{idx}",
                actor=ActorRef(type=ActorType.SIMULATOR, id="bench-sim"),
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


def test_paired_benchmark_replay_is_reproducible_and_renders_honest_markdown() -> None:
    days = (_make_tiny_day("2026-12-01", seed=1), _make_tiny_day("2026-12-02", seed=2))
    config = BenchmarkConfig(
        replan_interval_minutes=15,
        solver_time_limit_ms=100,
        bootstrap_resamples=300,
        bootstrap_seed=42,
    )
    provider = _DeterministicProvider()

    report_1 = run_paired_benchmark(
        days,
        travel_time_provider=provider,
        config=config,
        metadata={"mode": "unit_smoke"},
    )
    report_2 = run_paired_benchmark(
        days,
        travel_time_provider=provider,
        config=config,
        metadata={"mode": "unit_smoke"},
    )

    assert len(report_1.day_results) == len(days) * len(BENCHMARK_VARIANTS)
    assert len(report_1.comparisons_vs_greedy) == 7
    assert len(report_1.comparisons_vs_fixed_zone) == 7
    assert len(report_1.report_hash) == 64

    # Logical dispatch metrics (excluding wall-clock solve latency) are identical across runs.
    for r1, r2 in zip(report_1.day_results, report_2.day_results, strict=True):
        assert r1.day_id == r2.day_id
        assert r1.variant == r2.variant
        assert r1.assigned_orders == r2.assigned_orders
        assert r1.late_order_rate == r2.late_order_rate
        assert r1.avg_lateness_s == r2.avg_lateness_s
        assert r1.distance_per_order_m == r2.distance_per_order_m

    markdown = render_markdown_report(report_1)
    assert "Synthetic-Data Disclosure" in markdown
    assert "Wilcoxon p" in markdown
    assert "Per-Day Replay Results" in markdown
    assert report_1.report_hash in markdown
