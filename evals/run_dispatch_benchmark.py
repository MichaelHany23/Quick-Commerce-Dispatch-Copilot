"""CLI runner for the O05 paired dispatch benchmark (30 days x 5 seeds by default).

Replays identical deterministic simulator event streams through:
- ``nearest_available_rider`` (greedy baseline)
- ``fixed_zone_fcfs`` (fixed-zone baseline)
- ``ortools_rolling`` (OR-Tools VRPTW + O03 fallback + O04 rolling-horizon)

Writes raw run metadata (``metadata.json``), machine-readable results
(``report.json``), and a Markdown summary (``report.md``) into ``--output-dir``.
Do not commit large raw benchmark datasets.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from datetime import date, timedelta
from pathlib import Path

from dispatchiq_optimizer.benchmark import (
    BenchmarkConfig,
    BenchmarkDayInput,
    render_markdown_report,
    run_paired_benchmark,
)
from dispatchiq_simulator.config import load_config
from dispatchiq_simulator.generate import generate_scenario
from dispatchiq_worker.travel_time import InMemoryTravelTimeProvider


def _parse_seeds(raw: str) -> tuple[int, ...]:
    parts = [item.strip() for item in raw.split(",") if item.strip()]
    if not parts:
        raise ValueError("--seeds must contain at least one integer seed")
    seeds = tuple(int(part) for part in parts)
    if any(seed < 0 for seed in seeds):
        raise ValueError("All seeds must be non-negative integers")
    return seeds


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run the O05 paired dispatch benchmark across baselines and OR-Tools."
    )
    parser.add_argument(
        "--start-day",
        type=date.fromisoformat,
        default=date(2026, 12, 1),
        help="First simulated calendar day (YYYY-MM-DD, default: 2026-12-01).",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=30,
        help="Number of consecutive simulated days (default: 30).",
    )
    parser.add_argument(
        "--seeds",
        type=str,
        default="1,2,3,4,5",
        help="Comma-separated simulator seeds (default: 1,2,3,4,5).",
    )
    parser.add_argument(
        "--scale",
        choices=("small", "medium", "large"),
        default="small",
        help="Simulator scale profile (default: small).",
    )
    parser.add_argument(
        "--replan-interval-minutes",
        type=int,
        default=15,
        help="Rolling-horizon replan interval in minutes (default: 15).",
    )
    parser.add_argument(
        "--solver-time-limit-ms",
        type=int,
        default=250,
        help="OR-Tools solver time limit per cycle in milliseconds (default: 250).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("evals/reports/dispatch_benchmark"),
        help="Directory where metadata.json, report.json, and report.md are written.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.days <= 0:
        raise ValueError("--days must be positive")
    seeds = _parse_seeds(args.seeds)

    sim_config = load_config()
    bounds = sim_config.geography.bounds.to_core_bounds()
    travel_provider = InMemoryTravelTimeProvider(bounds=bounds, speed_mps=10)

    day_inputs: list[BenchmarkDayInput] = []
    run_ids: list[str] = []
    for day_offset in range(args.days):
        sim_day = args.start_day + timedelta(days=day_offset)
        for seed in seeds:
            scenario = generate_scenario(sim_config, sim_day, seed=seed, scale=args.scale)
            run_ids.append(str(scenario.run_id))
            primary_store = scenario.stores[0]
            store_riders = tuple(r for r in scenario.riders if r.store_id == primary_store.id)
            store_order_ids = {o.id for o in scenario.orders if o.store_id == primary_store.id}
            store_events = tuple(e for e in scenario.events if e.aggregate_id in store_order_ids)
            day_inputs.append(
                BenchmarkDayInput(
                    day_id=sim_day.isoformat(),
                    seed=seed,
                    store=primary_store,
                    riders=store_riders,
                    events=store_events,
                )
            )

    bench_config = BenchmarkConfig(
        replan_interval_minutes=args.replan_interval_minutes,
        solver_time_limit_ms=args.solver_time_limit_ms,
    )
    metadata = {
        "days": args.days,
        "scale": args.scale,
        "seeds": list(seeds),
        "simulator_config_hash": sim_config.config_hash,
        "simulator_config_version": sim_config.config_version,
        "start_day": args.start_day.isoformat(),
        "run_count": len(run_ids),
    }

    report = run_paired_benchmark(
        day_inputs,
        travel_time_provider=travel_provider,
        config=bench_config,
        metadata=metadata,
    )

    output_dir: Path = args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "metadata.json").write_text(
        json.dumps({**metadata, "run_ids": run_ids}, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    (output_dir / "report.json").write_text(
        json.dumps(report.to_dict(), indent=2, sort_keys=True),
        encoding="utf-8",
    )
    (output_dir / "report.md").write_text(
        render_markdown_report(report),
        encoding="utf-8",
    )
    print(f"Benchmark complete: report_hash={report.report_hash} output={output_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
