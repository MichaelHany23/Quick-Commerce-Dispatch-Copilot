"""Deterministic CI smoke subset of Solomon-structured VRPTW benchmark cases (O02)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Any
from uuid import UUID

import pytest
from dispatchiq_core.models import (
    DispatchProblem,
    GeoPoint,
    Order,
    OrderItem,
    PlanStatus,
    Rider,
    RiderCapacity,
    RiderStatus,
    SolverConfig,
    Store,
    VehicleType,
)
from dispatchiq_optimizer.baseline import nearest_available_rider
from dispatchiq_optimizer.ortools_solver import solve_vrptw
from dispatchiq_optimizer.validation import validate_dispatch_plan

T0 = datetime(2026, 12, 13, 10, 0, tzinfo=UTC)
STORE_ID = UUID("00000000-0000-4000-8000-000000000040")


@dataclass(frozen=True)
class _SolomonMiniSpec:
    instance: str
    geometry_class: str
    depot_xy: tuple[float, float]
    customer_xy: tuple[tuple[float, float], ...]
    rider_count: int
    max_orders: int
    max_weight_g: int
    reference_travel_s: int
    comparison_source: str


_CI_SOLOMON_SUBSET: tuple[_SolomonMiniSpec, ...] = (
    # Clustered (C1-style): two tight spatial clusters east and west of depot.
    _SolomonMiniSpec(
        instance="C1-mini",
        geometry_class="clustered",
        depot_xy=(0.0, 0.0),
        customer_xy=(
            (10.0, 2.0),
            (11.0, 3.0),
            (12.0, 1.0),
            (-10.0, -2.0),
            (-11.0, -3.0),
            (-12.0, -1.0),
        ),
        rider_count=2,
        max_orders=4,
        max_weight_g=10_000,
        reference_travel_s=400,
        comparison_source="dispatchiq_solomon_c1_mini_v1",
    ),
    # Random (R1-style): dispersed customers across all four quadrants.
    _SolomonMiniSpec(
        instance="R1-mini",
        geometry_class="random",
        depot_xy=(0.0, 0.0),
        customer_xy=(
            (8.0, 12.0),
            (-14.0, 6.0),
            (15.0, -9.0),
            (-7.0, -13.0),
            (4.0, 11.0),
            (-11.0, -8.0),
        ),
        rider_count=2,
        max_orders=4,
        max_weight_g=10_000,
        reference_travel_s=700,
        comparison_source="dispatchiq_solomon_r1_mini_v1",
    ),
    # Mixed (RC1-style): one tight cluster plus dispersed outliers.
    _SolomonMiniSpec(
        instance="RC1-mini",
        geometry_class="mixed",
        depot_xy=(0.0, 0.0),
        customer_xy=(
            (9.0, 9.0),
            (10.0, 8.0),
            (8.5, 10.0),
            (-15.0, 4.0),
            (14.0, -10.0),
            (-6.0, -12.0),
        ),
        rider_count=2,
        max_orders=4,
        max_weight_g=10_000,
        reference_travel_s=680,
        comparison_source="dispatchiq_solomon_rc1_mini_v1",
    ),
)


def _xy_to_geopoint(x: float, y: float) -> GeoPoint:
    # Map small Euclidean benchmark coordinates into valid Cairo Governorate WGS84 range.
    return GeoPoint(
        latitude=round(30.0444 + y * 0.001, 6),
        longitude=round(31.2357 + x * 0.001, 6),
    )


def _build_solomon_problem(spec: _SolomonMiniSpec) -> DispatchProblem:
    depot_loc = _xy_to_geopoint(*spec.depot_xy)
    coords_xy = [spec.depot_xy, *spec.customer_xy]
    locations = tuple(_xy_to_geopoint(x, y) for x, y in coords_xy)

    size = len(coords_xy)
    matrix: list[tuple[int | None, ...]] = []
    for i in range(size):
        row: list[int | None] = []
        for j in range(size):
            if i == j:
                row.append(0)
            else:
                dx = coords_xy[i][0] - coords_xy[j][0]
                dy = coords_xy[i][1] - coords_xy[j][1]
                # Documented cost convention: round(euclidean * 10) integer seconds.
                row.append(max(1, int(round(math.hypot(dx, dy) * 10.0))))
        matrix.append(tuple(row))

    riders = tuple(
        Rider(
            id=UUID(int=40_000 + idx),
            store_id=STORE_ID,
            vehicle_type=VehicleType.SCOOTER,
            capacity=RiderCapacity(max_orders=spec.max_orders, max_weight_g=spec.max_weight_g),
            shift_start=T0 - timedelta(hours=1),
            shift_end=T0 + timedelta(hours=2),
            status=RiderStatus.AVAILABLE,
            current_location=depot_loc,
        )
        for idx in range(spec.rider_count)
    )

    orders = tuple(
        Order(
            id=UUID(int=50_000 + idx),
            store_id=STORE_ID,
            customer_location=locations[idx + 1],
            created_at=T0 - timedelta(minutes=2),
            ready_at=T0,
            promised_by=T0 + timedelta(minutes=45),
            items=(OrderItem(sku=f"S-{idx}", name=f"Order {idx}", quantity=1, unit_weight_g=1000),),
            weight_g=1000,
        )
        for idx in range(len(spec.customer_xy))
    )

    return DispatchProblem(
        decision_time=T0,
        store=Store(
            id=STORE_ID,
            name=f"Solomon {spec.instance}",
            location=depot_loc,
            opens_at=time(8, 0),
            closes_at=time(23, 0),
            prep_time_s=0,
        ),
        riders=riders,
        orders=orders,
        matrix_locations=locations,
        travel_time_matrix_s=tuple(matrix),
        solver_config=SolverConfig(
            time_limit_ms=250,
            lateness_weight=100,
            travel_time_weight=1,
            unassigned_penalty=100_000,
            workload_imbalance_weight=0,
        ),
    )


@pytest.mark.parametrize("spec", _CI_SOLOMON_SUBSET, ids=lambda s: s.instance)
def test_solomon_ci_subset_meets_invariants_cost_convention_and_tolerance(
    spec: _SolomonMiniSpec,
) -> None:
    problem = _build_solomon_problem(spec)

    ortools_plan = solve_vrptw(problem)
    baseline_plan = nearest_available_rider(problem)

    assert validate_dispatch_plan(problem, ortools_plan).valid is True
    assert validate_dispatch_plan(problem, baseline_plan).valid is True

    record: dict[str, Any] = {
        "instance": spec.instance,
        "geometry_class": spec.geometry_class,
        "configuration": problem.solver_config.model_dump(),
        "objective": ortools_plan.objective.model_dump(),
        "runtime_ms": ortools_plan.solver_time_ms,
        "comparison_source": spec.comparison_source,
    }
    assert record["instance"] == spec.instance
    assert record["comparison_source"] == spec.comparison_source
    assert record["runtime_ms"] >= 0

    assert ortools_plan.status in {PlanStatus.SUCCEEDED, PlanStatus.DEGRADED}
    assert ortools_plan.objective.unassigned_count == 0
    assert ortools_plan.objective.lateness_s == 0
    assert ortools_plan.objective.travel_time_s <= int(spec.reference_travel_s * 1.10)
    assert ortools_plan.objective.travel_time_s <= baseline_plan.objective.travel_time_s
