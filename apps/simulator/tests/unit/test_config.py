from __future__ import annotations

from copy import deepcopy
from pathlib import Path

import pytest
from dispatchiq_simulator.config import (
    SimulatorConfigError,
    load_config,
    load_yaml_subset,
    validate_config_data,
)


def test_default_config_is_strict_and_hash_is_stable() -> None:
    first = load_config()
    second = load_config()

    assert first.config_version == 1
    assert first.config_hash == second.config_hash
    assert len(first.config_hash) == 64
    assert len(first.demand.hourly_profile) == 24
    assert len(first.travel_time.congestion_by_hour) == 24


def test_config_hash_changes_when_assumptions_change() -> None:
    config = load_config()
    changed = config.model_copy(update={"seed": config.seed + 1})

    assert changed.config_hash != config.config_hash


def test_missing_and_unknown_configuration_keys_are_rejected() -> None:
    config = load_config()
    data = config.model_dump(mode="python")

    missing = deepcopy(data)
    del missing["seed"]
    with pytest.raises(SimulatorConfigError) as missing_error:
        validate_config_data(missing)
    assert missing_error.value.code == "config_validation_error"

    unknown = deepcopy(data)
    unknown["unexpected"] = True
    with pytest.raises(SimulatorConfigError):
        validate_config_data(unknown)


def test_invalid_bounds_and_promise_values_are_rejected() -> None:
    data = load_config().model_dump(mode="python")
    data["geography"]["bounds"]["min_latitude"] = 31.0
    with pytest.raises(SimulatorConfigError):
        validate_config_data(data)

    data = load_config().model_dump(mode="python")
    data["promise"]["window_min_s"] = 100
    with pytest.raises(SimulatorConfigError):
        validate_config_data(data)


def test_invalid_scale_and_demand_bounds_are_rejected() -> None:
    data = load_config().model_dump(mode="python")
    data["scales"]["large"]["order_multiplier"] = 101.0
    with pytest.raises(SimulatorConfigError):
        validate_config_data(data)

    data = load_config().model_dump(mode="python")
    data["demand"]["hourly_profile"] = (-0.1, *data["demand"]["hourly_profile"][1:])
    with pytest.raises(SimulatorConfigError):
        validate_config_data(data)


def test_environment_overrides_seed_and_default_scale() -> None:
    config = load_config(
        env={
            "DISPATCHIQ_SIM_SEED": "2026",
            "DISPATCHIQ_SIM_DEFAULT_SCALE": "medium",
        }
    )

    assert config.seed == 2026
    assert config.default_scale == "medium"


def test_invalid_environment_seed_is_rejected() -> None:
    with pytest.raises(SimulatorConfigError) as exc_info:
        load_config(env={"DISPATCHIQ_SIM_SEED": "-1"})

    assert exc_info.value.code == "config_override_error"


def test_yaml_subset_rejects_duplicate_keys_and_bad_indentation() -> None:
    with pytest.raises(SimulatorConfigError):
        load_yaml_subset("root: 1\nroot: 2\n")
    with pytest.raises(SimulatorConfigError):
        load_yaml_subset("root:\n   child: 1\n")


def test_yaml_subset_parses_lists_and_inline_comments() -> None:
    parsed = load_yaml_subset('name: "value # kept"\nvalues:\n  - 1\n  - 2 # ignored\n')

    assert parsed == {"name": "value # kept", "values": [1, 2]}


def test_missing_config_file_is_an_explicit_error(tmp_path: Path) -> None:
    with pytest.raises(SimulatorConfigError) as exc_info:
        load_config(tmp_path / "missing.yaml")

    assert exc_info.value.code == "config_file_error"
