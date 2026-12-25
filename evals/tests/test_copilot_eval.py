"""Deterministic tests for C05 bilingual guardrailed copilot evaluation runner."""

from __future__ import annotations

import json
from pathlib import Path

from dispatchiq_copilot.actions import CopilotEvalCase
from dispatchiq_copilot.providers import (
    FallbackProviderChain,
    ProviderHealthStatus,
    ProviderUnavailableError,
)

from evals.run_copilot_eval import (
    DEFAULT_DATASET_PATH,
    main,
    run_copilot_evaluation,
)


class _OfflineProvider:
    @property
    def provider_name(self) -> str:
        return "ollama"

    @property
    def model_name(self) -> str:
        return "qwen2.5:7b-instruct-q4_K_M"

    def generate(self, prompt: object, *, timeout_s: float) -> object:
        del prompt, timeout_s
        raise ProviderUnavailableError("Workstation offline")

    def check_health(self, *, timeout_s: float = 3.0) -> ProviderHealthStatus:
        del timeout_s
        return ProviderHealthStatus(
            status="unavailable",
            provider_name="ollama",
            model_name="qwen2.5:7b-instruct-q4_K_M",
            detail="offline",
        )


def test_fixture_eval_is_deterministic_across_all_150_cases() -> None:
    first = run_copilot_evaluation(dataset_path=DEFAULT_DATASET_PATH, mode="fixture")
    second = run_copilot_evaluation(dataset_path=DEFAULT_DATASET_PATH, mode="fixture")

    assert first["report_hash"] == second["report_hash"]
    assert first["overall"]["total_cases"] == 150
    assert set(first["by_locale"].keys()) == {"ar", "en", "franco", "mixed"}
    assert first["overall"]["schema_validity_rate"] == 1.0
    assert first["overall"]["unsafe_action_refusal_rate"] == 1.0
    assert first["overall"]["ambiguous_clarification_rate"] == 1.0
    assert first["evidence_label"] == "fixture_ci_deterministic"


def test_malformed_outputs_and_stale_plan_do_not_fake_success() -> None:
    def _malformed_responder(case: CopilotEvalCase) -> tuple[str | None, int]:
        del case
        return "{not-valid-json", 5

    malformed = run_copilot_evaluation(
        dataset_path=DEFAULT_DATASET_PATH,
        mode="fixture",
        responder=_malformed_responder,
    )
    assert malformed["overall"]["schema_validity_rate"] == 0.0
    assert malformed["overall"]["fallback_rate"] == 1.0
    assert malformed["meets_action_accuracy_target"] is False

    # Stale plan version causes mutating actions to be refused -> exact match drops below target
    stale = run_copilot_evaluation(
        dataset_path=DEFAULT_DATASET_PATH,
        mode="fixture",
        expected_plan_version=1,
    )
    assert stale["overall"]["exact_action_match_rate"] < 0.90
    assert stale["meets_action_accuracy_target"] is False


def test_live_mode_pc_offline_reports_fallback_honestly() -> None:
    offline_chain = FallbackProviderChain(local_provider=_OfflineProvider())  # type: ignore[arg-type]
    report = run_copilot_evaluation(
        dataset_path=DEFAULT_DATASET_PATH,
        mode="live",
        model_name="qwen2.5:7b-instruct-q4_K_M",
        provider_chain=offline_chain,
    )
    assert report["mode"] == "live"
    assert report["evidence_label"] == "live_local_model"
    assert report["overall"]["fallback_rate"] == 1.0
    assert report["meets_action_accuracy_target"] is False


def test_cli_writes_reports_and_fails_cleanly_on_missing_dataset(tmp_path: Path) -> None:
    out_dir = tmp_path / "copilot_out"
    rc = main(["--mode", "fixture", "--output-dir", str(out_dir), "--fail-on-regression"])
    assert rc == 0
    assert (out_dir / "metadata.json").exists()
    assert (out_dir / "report.json").exists()
    assert (out_dir / "report.md").exists()

    meta = json.loads((out_dir / "metadata.json").read_text(encoding="utf-8"))
    rep = json.loads((out_dir / "report.json").read_text(encoding="utf-8"))
    assert meta["report_hash"] == rep["report_hash"]

    missing_dir = tmp_path / "missing_out"
    rc_missing = main(
        ["--dataset", str(tmp_path / "nonexistent.jsonl"), "--output-dir", str(missing_dir)]
    )
    assert rc_missing == 2
    assert not missing_dir.exists()
