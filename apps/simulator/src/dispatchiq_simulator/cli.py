"""Command-line entry point for deterministic simulator output and persistence loading."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from datetime import date
from pathlib import Path

from dispatchiq_persistence.simulation_runs import SimulationRunConflictError
from sqlalchemy.exc import SQLAlchemyError

from dispatchiq_simulator.config import SimulatorConfigError, load_config
from dispatchiq_simulator.generate import (
    SimulatorGenerationError,
    generate_scenario,
    scenario_to_dict,
)
from dispatchiq_simulator.persist import (
    SimulatorPersistenceConfigError,
    database_url_from_env,
    persist_scenario_to_database,
)


def _day_argument(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("day must use YYYY-MM-DD format") from exc


def _seed_argument(value: str) -> int:
    try:
        seed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("seed must be a non-negative integer") from exc
    if seed < 0:
        raise argparse.ArgumentTypeError("seed must be a non-negative integer")
    return seed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dispatchiq-sim",
        description="Generate a deterministic synthetic DispatchIQ scenario (offline).",
    )
    parser.add_argument("--config", type=Path, help="YAML config path")
    parser.add_argument(
        "--day",
        required=True,
        type=_day_argument,
        help="simulation day (YYYY-MM-DD)",
    )
    parser.add_argument("--seed", type=_seed_argument, help="override the config seed")
    parser.add_argument("--scale", help="configured scenario scale (defaults to config)")
    parser.add_argument(
        "--mode",
        choices=("output", "load"),
        default="output",
        help="output JSON or request persistence loading",
    )
    parser.add_argument("--output", type=Path, help="write JSON to this file instead of stdout")
    return parser


def _write_json(payload: dict[str, object], output: Path | None) -> None:
    rendered = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    if output is None:
        print(rendered)
    else:
        output.write_text(rendered + "\n", encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.mode == "load":
            database_url = database_url_from_env()
            config = load_config(args.config)
            scenario = generate_scenario(
                config,
                args.day,
                seed=args.seed,
                scale=args.scale,
            )
            result = persist_scenario_to_database(
                scenario,
                config,
                database_url=database_url,
            )
            _write_json(result.to_dict(), args.output)
            return 1 if result.status == "rejected" else 0

        config = load_config(args.config)
        scenario = generate_scenario(
            config,
            args.day,
            seed=args.seed,
            scale=args.scale,
        )
        _write_json(scenario_to_dict(scenario), args.output)
    except (
        SimulatorConfigError,
        SimulatorGenerationError,
        SimulatorPersistenceConfigError,
        SimulationRunConflictError,
        SQLAlchemyError,
        OSError,
    ) as exc:
        print(f"dispatchiq-sim: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
