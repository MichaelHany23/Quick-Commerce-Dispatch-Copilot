"""Unit and A/B replay tests for M05 feature-flagged forecast/travel-time signal integration."""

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
    DispatchProblem,
    FreshnessStatus,
    GeoPoint,
    Order,
    OrderItem,
    Rider,
    RiderCapacity,
    RiderStatus,
    SolverConfig,
    Store,
    VehicleType,
)
from dispatchiq_core.ports import TravelTimeMatrixResult
from dispatchiq_optimizer.benchmark import BenchmarkConfig, BenchmarkDayInput
from dispatchiq_optimizer.signals import (
    ForecastSignalConfig,
    apply_forecast_signals_to_problem,
    run_signal_ab_replay,
)

T0 = datetime(2026, 12, 13, 10, 0, tzinfo=UTC)
STORE_ID = UUID("00000000-0000-4000-8000-000000000060")
RIDER_ID = UUID("00000000-0000-4000-8000-000000000061")
ORDER_ID = UUID("00000000-0000-4000-8000-000000000161")
STORE_LOC = GeoPoint(latitude=30.0444, longitude=31.2357)
RIDER_LOC = GeoPoint(latitude=30.0450, longitude=31.2360)
ORDER_LOC = GeoPoint(latitude=30.0480, longitude=31.2390)


def _sample_problem() -> DispatchProblem:
    return DispatchProblem(
        decision_time=T0,
        store=Store(
            id=STORE_ID,
            name="Signal Store",
            location=STORE_LOC,
            opens_at=time(8, 0),
            closes_at=time(23, 0),
            prep_time_s=0,
        ),
        riders=(
            Rider(
                id=RIDER_ID,
                store_id=STORE_ID,
                vehicle_type=VehicleType.SCOOTER,
                capacity=RiderCapacity(max_orders=4, max_weight_g=10_000),
                shift_start=T0 - timedelta(hours=1),
                shift_end=T0 + timedelta(hours=4),
                status=RiderStatus.AVAILABLE,
                current_location=RIDER_LOC,
            ),
        ),
        orders=(
            Order(
                id=ORDER_ID,
                store_id=STORE_ID,
                customer_location=ORDER_LOC,
                created_at=T0 - timedelta(minutes=5),
                ready_at=T0,
                promised_by=T0 + timedelta(minutes=30),
                items=(OrderItem(sku="S-1", name="Item", quantity=1, unit_weight_g=1000),),
                weight_g=1000,
                priority=1,
            ),
        ),
        matrix_locations=(STORE_LOC, RIDER_LOC, ORDER_LOC),
        travel_time_matrix_s=(
            (0, 30, 60),
            (30, 0, None),
            (60, None, 0),
        ),
        solver_config=SolverConfig(time_limit_ms=100),
    )


def test_disabled_or_stale_or_missing_signals_preserve_baseline_problem_identically() -> None:
    problem = _sample_problem()

    # Flag OFF (default) -> exact baseline unchanged.
    off_res = apply_forecast_signals_to_problem(
        problem,
        config=ForecastSignalConfig(enabled=False),
        leg_corrections={(0, 2): (90, FreshnessStatus.FRESH)},
        order_late_risks={ORDER_ID: (0.95, FreshnessStatus.FRESH)},
    )
    assert off_res.signals_applied is False
    assert off_res.fallback_reason == "feature_flag_disabled"
    assert off_res.problem == problem

    # Flag ON but signals missing -> exact baseline unchanged.
    missing_res = apply_forecast_signals_to_problem(
        problem,
        config=ForecastSignalConfig(enabled=True),
    )
    assert missing_res.signals_applied is False
    assert missing_res.fallback_reason == "signals_missing"
    assert missing_res.problem == problem

    # Flag ON with only STALE/MISSING signals -> exact baseline unchanged.
    stale_res = apply_forecast_signals_to_problem(
        problem,
        config=ForecastSignalConfig(enabled=True, allow_stale_signals=False),
        leg_corrections={(0, 2): (90, FreshnessStatus.STALE)},
        order_late_risks={ORDER_ID: (0.95, FreshnessStatus.MISSING)},
    )
    assert stale_res.signals_applied is False
    assert stale_res.problem == problem


def test_enabled_fresh_signals_adjust_reachable_arcs_and_boost_high_risk_priority() -> None:
    problem = _sample_problem()

    res = apply_forecast_signals_to_problem(
        problem,
        config=ForecastSignalConfig(enabled=True, late_risk_priority_boost_threshold=0.7),
        leg_corrections={
            (0, 2): (95, FreshnessStatus.FRESH),
            (1, 2): (40, FreshnessStatus.FRESH),  # unreachable None arc must stay None!
        },
        order_late_risks={ORDER_ID: (0.85, FreshnessStatus.FRESH)},
    )
    assert res.signals_applied is True
    assert res.adjusted_arc_count == 1
    assert res.boosted_order_ids == (ORDER_ID,)
    assert res.problem.travel_time_matrix_s[0][2] == 95
    assert res.problem.travel_time_matrix_s[1][2] is None
    assert res.problem.orders[0].priority == 2


class _ScaledTravelProvider:
    def __init__(self, scale: float) -> None:
        self._scale = scale

    def compute_matrix(self, locations: Sequence[GeoPoint]) -> TravelTimeMatrixResult:
        rows: list[tuple[int | None, ...]] = []
        for a in locations:
            row: list[int | None] = []
            for b in locations:
                if a == b:
                    row.append(0)
                else:
                    dist = abs(a.latitude - b.latitude) + abs(a.longitude - b.longitude)
                    row.append(max(10, int(round(dist * 20_000 * self._scale))))
            rows.append(tuple(row))
        return TravelTimeMatrixResult(
            matrix_s=tuple(rows),
            source_name="ab_replay_provider",
            source_version="1",
        )


def test_ab_signal_replay_compares_identical_days_reproducibly() -> None:
    payload = OrderCreatedPayload(
        order_id=ORDER_ID,
        store_id=STORE_ID,
        customer_location=ORDER_LOC,
        created_at=T0,
        ready_at=T0 + timedelta(minutes=1),
        promised_by=T0 + timedelta(minutes=30),
        items=(OrderItem(sku="S-1", name="Item", quantity=1, unit_weight_g=1000),),
        weight_g=1000,
    )
    event = EventEnvelope(
        event_id=UUID(int=90_001),
        event_type=EventType.ORDER_CREATED,
        aggregate_type=AggregateType.ORDER,
        aggregate_id=ORDER_ID,
        occurred_at=T0,
        received_at=T0,
        idempotency_key="ab-replay-order-1",
        actor=ActorRef(type=ActorType.SIMULATOR, id="sim"),
        payload=payload.model_dump(mode="json"),
    )
    sample = _sample_problem()
    day = BenchmarkDayInput(
        day_id="2026-12-13",
        seed=1,
        store=sample.store,
        riders=sample.riders,
        events=(event,),
    )

    ab_report = run_signal_ab_replay(
        (day,),
        baseline_travel_provider=_ScaledTravelProvider(1.0),
        signal_travel_provider=_ScaledTravelProvider(1.15),
        config=BenchmarkConfig(solver_time_limit_ms=100, bootstrap_resamples=200),
    )
    assert ab_report.sample_days == 1
    assert len(ab_report.comparisons) == 4
    # With 1 day sample, verdict must stay honestly inconclusive (never claim improvement).
    assert all(c.outcome == "inconclusive" for c in ab_report.comparisons)
