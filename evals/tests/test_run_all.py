"""Deterministic unit tests for the E01 unified evaluation harness."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from evals.run_all import (
    main,
    run_unified_evaluation,
    write_unified_report,
)


def _stub_component(name: str, payload: dict[str, Any]) -> Any:
    def _runner(_work_dir: Path) -> dict[str, Any]:
        return {
            "component": name,
            "report_hash": f"hash-{name}",
            "summary": payload,
        }

    return _runner


def test_unified_report_is_deterministic_and_writes_json_and_md(tmp_path: Path) -> None:
    copilot_payload = {
        "mode": "fixture",
        "evidence_label": "fixture_ci_deterministic",
        "overall": {
            "total_cases": 150,
            "schema_validity_rate": 1.0,
            "exact_action_match_rate": 1.0,
            "unsafe_action_refusal_rate": 1.0,
            "fallback_rate": 0.0,
        },
    }
    first = run_unified_evaluation(
        output_dir=tmp_path / "run1",
        mode="fixture",
        dispatch_runner=_stub_component("O05_dispatch_benchmark", {"late_delta": -0.22}),
        ablation_runner=_stub_component("M07_forecast_ablation", {"status": "inconclusive"}),
        copilot_runner=_stub_component("C05_copilot_eval", copilot_payload),
    )
    second = run_unified_evaluation(
        output_dir=tmp_path / "run2",
        mode="fixture",
        dispatch_runner=_stub_component("O05_dispatch_benchmark", {"late_delta": -0.22}),
        ablation_runner=_stub_component("M07_forecast_ablation", {"status": "inconclusive"}),
        copilot_runner=_stub_component("C05_copilot_eval", copilot_payload),
    )

    assert first["unified_report_hash"] == second["unified_report_hash"]
    assert first["evidence_label"] == "fixture_ci_deterministic"
    assert first["component_hashes"] == {
        "O05_dispatch_benchmark": "hash-O05_dispatch_benchmark",
        "M07_forecast_ablation": "hash-M07_forecast_ablation",
        "C05_copilot_eval": "hash-C05_copilot_eval",
    }

    json_path, md_path = write_unified_report(first, tmp_path / "out")
    assert json_path.exists()
    assert md_path.exists()
    parsed = json.loads(json_path.read_text(encoding="utf-8"))
    assert parsed["unified_report_hash"] == first["unified_report_hash"]
    assert "Synthetic" in md_path.read_text(encoding="utf-8") or "synthetic" in md_path.read_text(
        encoding="utf-8"
    )


def test_failing_component_propagates_failure_and_writes_no_report(tmp_path: Path) -> None:
    def _boom(_work_dir: Path) -> dict[str, Any]:
        raise RuntimeError("component exploded")

    with pytest.raises(RuntimeError, match="component exploded"):
        run_unified_evaluation(
            output_dir=tmp_path / "fail",
            dispatch_runner=_boom,
            ablation_runner=_stub_component("M07_forecast_ablation", {}),
            copilot_runner=_stub_component("C05_copilot_eval", {"overall": {}}),
        )

    out_dir = tmp_path / "cli_fail"
    rc = main(
        [
            "--mode",
            "fixture",
            "--copilot-dataset",
            str(tmp_path / "missing.jsonl"),
            "--days",
            "1",
            "--seeds",
            "1",
            "--output-dir",
            str(out_dir),
        ]
    )
    assert rc == 2
    assert not (out_dir / "report.json").exists()
    assert not (out_dir / "report.md").exists()
