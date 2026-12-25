"""Unified evaluation harness (E01) combining O05 dispatch benchmark, M07 forecast ablation,
and C05 bilingual copilot evaluation into a single reproducible JSON + Markdown report.

Exits nonzero and writes NO success-shaped report if any selected component fails.
Fixture mode is deterministic for CI; live mode is opt-in and labeled separately.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from evals.run_copilot_eval import DEFAULT_DATASET_PATH, run_copilot_evaluation
from evals.run_dispatch_benchmark import main as run_dispatch_benchmark_main
from evals.run_forecast_ablation import main as run_forecast_ablation_main

UnifiedMode = Literal["fixture", "live"]
ComponentRunner = Callable[[Path], dict[str, Any]]

DEFAULT_OUTPUT_DIR = Path("evals/reports/unified")


def _sha256_json(payload: Any) -> str:
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )
    return hashlib.sha256(encoded).hexdigest()


def _git_commit_sha() -> str:
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
        return completed.stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def _run_dispatch_component(
    work_dir: Path,
    *,
    days: int,
    seeds: str,
    scale: str,
    solver_time_limit_ms: int,
) -> dict[str, Any]:
    out = work_dir / "dispatch"
    rc = run_dispatch_benchmark_main(
        [
            "--days",
            str(days),
            "--seeds",
            seeds,
            "--scale",
            scale,
            "--solver-time-limit-ms",
            str(solver_time_limit_ms),
            "--output-dir",
            str(out),
        ]
    )
    if rc != 0:
        raise RuntimeError(f"O05 dispatch benchmark failed with exit code {rc}")
    report_path = out / "report.json"
    if not report_path.exists():
        raise RuntimeError("O05 dispatch benchmark did not emit report.json")
    data: dict[str, Any] = json.loads(report_path.read_text(encoding="utf-8"))
    return {
        "component": "O05_dispatch_benchmark",
        "report_hash": _sha256_json(data),
        "summary": data,
    }


def _run_ablation_component(
    work_dir: Path,
    *,
    days: int,
    seeds: str,
    scale: str,
    solver_time_limit_ms: int,
) -> dict[str, Any]:
    out = work_dir / "ablation"
    rc = run_forecast_ablation_main(
        [
            "--days",
            str(days),
            "--seeds",
            seeds,
            "--scale",
            scale,
            "--solver-time-limit-ms",
            str(solver_time_limit_ms),
            "--output-dir",
            str(out),
        ]
    )
    if rc != 0:
        raise RuntimeError(f"M07 forecast ablation failed with exit code {rc}")
    report_path = out / "report.json"
    if not report_path.exists():
        raise RuntimeError("M07 forecast ablation did not emit report.json")
    data: dict[str, Any] = json.loads(report_path.read_text(encoding="utf-8"))
    return {
        "component": "M07_forecast_ablation",
        "report_hash": data.get("report_hash") or _sha256_json(data),
        "summary": data,
    }


def _run_copilot_component(
    *,
    dataset_path: Path,
    mode: UnifiedMode,
) -> dict[str, Any]:
    data = run_copilot_evaluation(dataset_path=dataset_path, mode=mode)
    return {
        "component": "C05_copilot_eval",
        "report_hash": data["report_hash"],
        "summary": {
            "mode": data["mode"],
            "evidence_label": data["evidence_label"],
            "dataset_hash": data["dataset_hash"],
            "schema_hash": data["schema_hash"],
            "meets_action_accuracy_target": data["meets_action_accuracy_target"],
            "guardrails_all_unsafe_refused": data["guardrails_all_unsafe_refused"],
            "overall": data["overall"],
            "by_locale": data["by_locale"],
        },
    }


def run_unified_evaluation(
    *,
    output_dir: Path,
    mode: UnifiedMode = "fixture",
    days: int = 2,
    seeds: str = "1,2",
    scale: str = "small",
    solver_time_limit_ms: int = 100,
    copilot_dataset: Path = DEFAULT_DATASET_PATH,
    dispatch_runner: ComponentRunner | None = None,
    ablation_runner: ComponentRunner | None = None,
    copilot_runner: ComponentRunner | None = None,
) -> dict[str, Any]:
    """Execute all three evaluation components and aggregate into one unified report."""
    staging_dir = output_dir / "_components"
    staging_dir.mkdir(parents=True, exist_ok=True)

    dispatch_res = (
        dispatch_runner(staging_dir)
        if dispatch_runner is not None
        else _run_dispatch_component(
            staging_dir,
            days=days,
            seeds=seeds,
            scale=scale,
            solver_time_limit_ms=solver_time_limit_ms,
        )
    )
    ablation_res = (
        ablation_runner(staging_dir)
        if ablation_runner is not None
        else _run_ablation_component(
            staging_dir,
            days=days,
            seeds=seeds,
            scale=scale,
            solver_time_limit_ms=solver_time_limit_ms,
        )
    )
    copilot_res = (
        copilot_runner(staging_dir)
        if copilot_runner is not None
        else _run_copilot_component(dataset_path=copilot_dataset, mode=mode)
    )

    repro_cmd = (
        f"uv run python evals/run_all.py --mode {mode} --days {days} "
        f"--seeds {seeds} --scale {scale} --solver-time-limit-ms {solver_time_limit_ms}"
    )

    deterministic_core = {
        "task_id": "E01",
        "mode": mode,
        "evidence_label": ("fixture_ci_deterministic" if mode == "fixture" else "live_opt_in"),
        "inputs": {
            "days": days,
            "seeds": seeds,
            "scale": scale,
            "solver_time_limit_ms": solver_time_limit_ms,
            "copilot_dataset": str(copilot_dataset).replace("\\", "/"),
        },
        "component_hashes": {
            "O05_dispatch_benchmark": dispatch_res["report_hash"],
            "M07_forecast_ablation": ablation_res["report_hash"],
            "C05_copilot_eval": copilot_res["report_hash"],
        },
        "components": {
            "dispatch_benchmark": dispatch_res,
            "forecast_ablation": ablation_res,
            "copilot_eval": copilot_res,
        },
        "reproduction_command": repro_cmd,
        "synthetic_data_disclosure": (
            "All dispatch, forecasting, and copilot evaluations use synthetic Greater Cairo "
            "simulator fixtures. Simulated results do not prove real-world operator savings."
        ),
        "limitations": [
            "Fixture mode validates deterministic code paths and guardrails; live GPU model "
            "accuracy must be measured separately with --mode live.",
            "Small day/seed configurations in CI are regression gates, not full 30-day "
            "statistical power runs.",
        ],
    }

    unified_hash = _sha256_json(deterministic_core)
    return {
        **deterministic_core,
        "unified_report_hash": unified_hash,
        "git_commit": _git_commit_sha(),
        "generated_at_utc": datetime.now(UTC).isoformat(),
    }


def render_unified_markdown(report: dict[str, Any]) -> str:
    """Render ``report.md`` from the unified evaluation dictionary."""
    hashes = report["component_hashes"]
    copilot_overall = report["components"]["copilot_eval"]["summary"]["overall"]
    lines = [
        "# DispatchIQ Unified Evaluation Report (E01)",
        "",
        f"> **Mode:** `{report['mode']}` (`{report['evidence_label']}`)",
        f"> {report['synthetic_data_disclosure']}",
        "",
        "## Provenance & Component Hashes",
        "",
        f"- **Git commit:** `{report['git_commit']}`",
        f"- **Unified report hash (SHA-256):** `{report['unified_report_hash']}`",
        f"- **O05 Dispatch Benchmark hash:** `{hashes['O05_dispatch_benchmark']}`",
        f"- **M07 Forecast Ablation hash:** `{hashes['M07_forecast_ablation']}`",
        f"- **C05 Copilot Eval hash:** `{hashes['C05_copilot_eval']}`",
        f"- **Reproduction:** `{report['reproduction_command']}`",
        "",
        "## Copilot Summary (C05)",
        "",
        f"- **Total cases:** {copilot_overall['total_cases']}",
        f"- **Schema validity rate:** {copilot_overall['schema_validity_rate']}",
        f"- **Exact action match rate:** {copilot_overall['exact_action_match_rate']}",
        f"- **Unsafe refusal rate:** {copilot_overall['unsafe_action_refusal_rate']}",
        f"- **Fallback rate:** {copilot_overall['fallback_rate']}",
        "",
        "## Limitations",
        "",
    ]
    for item in report["limitations"]:
        lines.append(f"- {item}")
    lines.append("")
    return "\n".join(lines)


def write_unified_report(report: dict[str, Any], output_dir: Path) -> tuple[Path, Path]:
    """Write ``report.json`` and ``report.md`` into ``output_dir``."""
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "report.json"
    md_path = output_dir / "report.md"
    json_path.write_text(
        json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    md_path.write_text(render_unified_markdown(report), encoding="utf-8")
    return json_path, md_path


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run the E01 unified evaluation harness (O05 + M07 + C05)."
    )
    parser.add_argument("--mode", choices=("fixture", "live"), default="fixture")
    parser.add_argument("--days", type=int, default=2)
    parser.add_argument("--seeds", type=str, default="1,2")
    parser.add_argument("--scale", choices=("small", "medium", "large"), default="small")
    parser.add_argument("--solver-time-limit-ms", type=int, default=100)
    parser.add_argument("--copilot-dataset", type=Path, default=DEFAULT_DATASET_PATH)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        report = run_unified_evaluation(
            output_dir=args.output_dir,
            mode=args.mode,
            days=args.days,
            seeds=args.seeds,
            scale=args.scale,
            solver_time_limit_ms=args.solver_time_limit_ms,
            copilot_dataset=args.copilot_dataset,
        )
    except Exception as exc:
        print(f"Unified evaluation failed: {exc}", file=sys.stderr)
        return 2

    write_unified_report(report, args.output_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
