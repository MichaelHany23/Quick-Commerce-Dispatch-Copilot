"""Offline command-line entry point for deterministic simulator output."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from datetime import date
from pathlib import Path

from dispatchiq_simulator.config import SimulatorConfigError, load_config
from dispatchiq_simulator.generate import (
    SimulatorGenerationError,
    generate_scenario,
    scenario_to_dict,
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


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.mode == "load":
        print(
            "Persistence loading is not implemented in D04; it belongs to D05.",
            file=sys.stderr,
        )
        return 2
    try:
        config = load_config(args.config)
        scenario = generate_scenario(
            config,
            args.day,
            seed=args.seed,
            scale=args.scale,
        )
        rendered = json.dumps(
            scenario_to_dict(scenario),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        if args.output is None:
            print(rendered)
        else:
            args.output.write_text(rendered + "\n", encoding="utf-8")
    except (SimulatorConfigError, SimulatorGenerationError, OSError) as exc:
        print(f"dispatchiq-sim: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
