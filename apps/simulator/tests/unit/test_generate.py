from __future__ import annotations

from datetime import UTC, date

import pytest
from dispatchiq_core.geo import (
    validate_h3_resolution,
    validate_point_in_bounds,
    validate_time_window,
)
from dispatchiq_simulator.config import load_config
from dispatchiq_simulator.generate import (
    SimulatorGenerationError,
    generate_scenario,
    scenario_to_dict,
)

SIMULATION_DAY = date(2026, 12, 13)


def test_same_inputs_produce_identical_logical_scenario() -> None:
    config = load_config()
    first = generate_scenario(config, SIMULATION_DAY, seed=41, scale="small")
    second = generate_scenario(config, SIMULATION_DAY, seed=41, scale="small")

    assert scenario_to_dict(first) == scenario_to_dict(second)


def test_different_seeds_change_scenario_data() -> None:
    config = load_config()
    first = generate_scenario(config, SIMULATION_DAY, seed=41, scale="small")
    second = generate_scenario(config, SIMULATION_DAY, seed=42, scale="small")

    assert first.run_id != second.run_id
    assert [order.model_dump(mode="json") for order in first.orders] != [
        order.model_dump(mode="json") for order in second.orders
    ]


def test_generated_entities_satisfy_core_geo_time_and_capacity_contracts() -> None:
    config = load_config()
    scenario = generate_scenario(config, SIMULATION_DAY, seed=2026, scale="small")
    bounds = config.geography.bounds.to_core_bounds()

    assert len(scenario.stores) == config.stores.count
    assert len(scenario.riders) == config.stores.count * config.riders.count_per_store
    assert len(scenario.orders) == config.demand.orders_per_day
    assert len(scenario.schedule_inputs) == len(scenario.orders)

    for store in scenario.stores:
        validate_point_in_bounds(store.location, bounds)
    for rider in scenario.riders:
        validate_point_in_bounds(rider.current_location, bounds)
        assert rider.shift_start.tzinfo == UTC
        assert rider.shift_end.tzinfo == UTC
        assert rider.capacity.max_weight_g > 0
    for order in scenario.orders:
        validate_point_in_bounds(order.customer_location, bounds)
        validate_time_window(order.created_at, order.promised_by)
        assert order.created_at.tzinfo == UTC
        assert order.ready_at.tzinfo == UTC
        assert order.weight_g > 0
        assert order.weight_g <= config.riders.capacity.max_weight_g
    for schedule_input in scenario.schedule_inputs:
        assert schedule_input.estimated_travel_time_s > 0
        assert (
            validate_h3_resolution(
                schedule_input.h3_zone,
                expected_resolution=config.geography.h3_resolution,
            )
            == config.geography.h3_resolution
        )


def test_configured_scale_controls_generated_counts() -> None:
    config = load_config()
    scenario = generate_scenario(config, SIMULATION_DAY, seed=9, scale="medium")

    assert len(scenario.stores) == 3
    assert len(scenario.riders) == 3 * config.riders.count_per_store * 2
    assert len(scenario.orders) == config.demand.orders_per_day * 3


def test_generated_locations_use_configured_local_fixture() -> None:
    config = load_config()
    scenario = generate_scenario(config, SIMULATION_DAY, seed=7)
    fixture_points = {
        (31.21, 30.01),
        (31.25, 30.05),
        (31.29, 30.01),
    }

    generated_points = {
        (point.longitude, point.latitude)
        for point in (
            *(store.location for store in scenario.stores),
            *(rider.current_location for rider in scenario.riders),
            *(order.customer_location for order in scenario.orders),
        )
    }
    assert generated_points <= fixture_points
    assert scenario_to_dict(scenario)["run"]["geography_fixture_sha256"] is not None


def test_unknown_scale_is_rejected() -> None:
    with pytest.raises(SimulatorGenerationError, match="unknown scale"):
        generate_scenario(load_config(), SIMULATION_DAY, scale="not-configured")


def test_negative_seed_is_rejected() -> None:
    with pytest.raises(SimulatorGenerationError, match="non-negative"):
        generate_scenario(load_config(), SIMULATION_DAY, seed=-1)
