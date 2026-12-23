"""Focused tests for the deterministic M06 insight analysis and report renderer."""

from __future__ import annotations

import importlib.util
import json
import math
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pytest

_MODULE_PATH = Path(__file__).resolve().parents[1] / "run_insight_analysis.py"
_SPEC = importlib.util.spec_from_file_location("run_insight_analysis", _MODULE_PATH)
assert _SPEC is not None and _SPEC.loader is not None
insight = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = insight
_SPEC.loader.exec_module(insight)

DEFAULT_REPRODUCTION_COMMAND = (
    "uv run python evals/run_insight_analysis.py --days 5 --seeds 1,2,3 --scale small --write-doc"
)
FIXTURE_ARGS = [
    "--days",
    "2",
    "--seeds",
    "1,2",
    "--scale",
    "small",
    "--start-day",
    "2026-12-03",
]


@dataclass(frozen=True)
class _AnalysisRun:
    summary: dict[str, Any]
    summary_path: Path
    report_path: Path
    report_text: str
    output_dir: Path


@pytest.fixture(scope="module")
def analysis_run(tmp_path_factory: pytest.TempPathFactory) -> Iterator[_AnalysisRun]:
    output_dir = tmp_path_factory.mktemp("m06_analysis")
    report_path = output_dir / "insight-report.md"
    code = insight.main(
        [
            *FIXTURE_ARGS,
            "--output-dir",
            str(output_dir),
            "--write-doc",
            "--doc-path",
            str(report_path),
        ]
    )
    assert code == 0
    summary_path = output_dir / "insight_summary.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    report_text = report_path.read_text(encoding="utf-8")
    yield _AnalysisRun(
        summary=summary,
        summary_path=summary_path,
        report_path=report_path,
        report_text=report_text,
        output_dir=output_dir,
    )


def _without_wall_clock(summary: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in summary.items() if key != "generated_at_utc"}


def _walk_keys(payload: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(payload, dict):
        for key, value in payload.items():
            found.add(str(key))
            found.update(_walk_keys(value))
    elif isinstance(payload, list):
        for item in payload:
            found.update(_walk_keys(item))
    return found


def _assert_metric_summary(metric: dict[str, Any], expected_seeds: list[int]) -> None:
    assert set(metric) >= {"mean", "min", "max", "range", "by_seed"}
    by_seed = metric["by_seed"]
    assert [item["seed"] for item in by_seed] == expected_seeds
    seed_values = [float(item["value"]) for item in by_seed]
    assert all(int(item["sample_size_runs"]) > 0 for item in by_seed)
    assert math.isclose(float(metric["min"]), min(seed_values), rel_tol=0.0, abs_tol=1e-5)
    assert math.isclose(float(metric["max"]), max(seed_values), rel_tol=0.0, abs_tol=1e-5)
    assert math.isclose(
        float(metric["range"]),
        float(metric["max"]) - float(metric["min"]),
        rel_tol=0.0,
        abs_tol=1e-5,
    )
    assert float(metric["min"]) <= float(metric["mean"]) <= float(metric["max"])


def test_reproducibility_hash_and_required_metadata(
    analysis_run: _AnalysisRun,
    tmp_path: Path,
) -> None:
    summary = analysis_run.summary
    for key in (
        "git_commit",
        "simulator_config_hash",
        "seeds",
        "days",
        "scale",
        "analysis_hash",
    ):
        assert key in summary
        assert summary[key] not in (None, "")

    second_output_dir = tmp_path / "second"
    code = insight.main(
        [
            *FIXTURE_ARGS,
            "--output-dir",
            str(second_output_dir),
        ]
    )
    assert code == 0
    second_summary = json.loads(
        (second_output_dir / "insight_summary.json").read_text(encoding="utf-8")
    )

    assert second_summary["analysis_hash"] == summary["analysis_hash"]
    assert _without_wall_clock(second_summary) == _without_wall_clock(summary)
    assert summary["analysis_hash"] == insight._analysis_hash(
        {
            key: value
            for key, value in summary.items()
            if key != "generated_at_utc" and key != "analysis_hash"
        }
    )
    assert summary["git_commit"] == insight._resolve_git_commit()
    assert summary["seeds"] == [1, 2]
    assert summary["days"] == 2
    assert summary["scale"] == "small"
    all_keys = _walk_keys(summary)
    assert "mean_solve_time_ms" not in all_keys
    assert "p95_solve_time_ms" not in all_keys


def test_sensitivity_friday_and_batching(analysis_run: _AnalysisRun) -> None:
    summary = analysis_run.summary
    sensitivity = summary["demand_sensitivity"]
    assert sensitivity["demand_multipliers"] == [0.8, 1.0, 1.2]
    levels = sensitivity["levels"]
    assert [level["multiplier"] for level in levels] == [0.8, 1.0, 1.2]
    assert [level["orders_per_day_config"] for level in levels] == [48, 60, 72]
    assert [level["scenario_orders_per_run"] for level in levels] == [48, 60, 72]
    assert levels[1]["config_hash"] == summary["simulator_config_hash"]
    assert len({level["config_hash"] for level in levels}) == 3

    required_metrics = {
        "late_order_rate",
        "avg_lateness_s",
        "p95_lateness_s",
        "unassigned_orders",
        "rider_utilization",
        "orders_per_rider_hour",
    }
    for level in levels:
        assert level["scenario_runs"] == summary["sample_sizes"]["scenario_runs"]
        for variant in (insight.VARIANT_GREEDY, insight.VARIANT_ORTOOLS):
            variant_summary = level["variants"][variant]
            assert variant_summary["sample_size_runs"] == summary["sample_sizes"]["scenario_runs"]
            assert required_metrics <= set(variant_summary["metrics"])
            for metric_name in required_metrics:
                _assert_metric_summary(variant_summary["metrics"][metric_name], [1, 2])

    friday_section = summary["friday_and_weather"]["friday"]
    assert "Friday" in friday_section["definition"]
    friday_group = friday_section["friday"]
    non_friday_group = friday_section["non_friday"]
    assert friday_group["sample_size_runs"] == 2
    assert non_friday_group["sample_size_runs"] == 2
    assert friday_group["orders"] > 0
    assert non_friday_group["orders"] > 0
    assert friday_group["assigned_sample_size"] > 0
    assert non_friday_group["assigned_sample_size"] > 0
    assert 0.0 <= float(friday_group["late_order_rate"]) <= 1.0
    assert summary["sample_sizes"]["friday_scenario_runs"] == 2
    assert summary["sample_sizes"]["friday_days"] == ["2026-12-04"]

    weather = summary["friday_and_weather"]["weather"]
    assert weather["normal_weather_factor"] == pytest.approx(1.15)
    assert weather["high_weather_factor"] == pytest.approx(1.5)
    assert weather["normal"]["sample_size_orders"] == weather["high"]["sample_size_orders"]
    assert (
        weather["high"]["mean_estimated_travel_time_s"]
        > weather["normal"]["mean_estimated_travel_time_s"]
    )
    assert (
        weather["high"]["schedule_proxy_late_rate"] >= weather["normal"]["schedule_proxy_late_rate"]
    )

    batching = summary["batching_and_utilization"]
    greedy = batching["variants"][insight.VARIANT_GREEDY]
    ortools = batching["variants"][insight.VARIANT_ORTOOLS]
    assert greedy["sample_size_runs"] == ortools["sample_size_runs"]
    for metric_name in (
        "orders_per_route",
        "multi_order_route_share",
        "rider_utilization",
        "orders_per_rider_hour",
        "late_order_rate",
    ):
        _assert_metric_summary(greedy["metrics"][metric_name], [1, 2])
        _assert_metric_summary(ortools["metrics"][metric_name], [1, 2])
    for variant_summary in (greedy, ortools):
        active_routes = int(variant_summary["active_routes_total"])
        assigned_orders = int(variant_summary["assigned_orders"])
        expected_ratio = assigned_orders / active_routes if active_routes else 0.0
        assert variant_summary["metrics"]["orders_per_route"]["aggregate_ratio"] == pytest.approx(
            expected_ratio, abs=1e-5
        )
        assert 0.0 <= float(variant_summary["metrics"]["multi_order_route_share"]["mean"]) <= 1.0


def test_pred_contrib_attribution_tables_and_booster_call(
    analysis_run: _AnalysisRun,
) -> None:
    summary = analysis_run.summary
    lateness = summary["lateness_drivers"]
    late_model = lateness["late_risk_model"]
    demand_model = lateness["demand_forecaster"]
    assert "pred_contrib=True" in late_model["attribution_method"]
    assert "pred_contrib=True" in demand_model["attribution_method"]
    assert {row["feature"] for row in late_model["features"]} == set(insight.DECISION_FEATURE_NAMES)
    assert {row["feature"] for row in demand_model["features"]} == set(insight.FEATURE_NAMES)

    for model in (late_model, demand_model):
        features = model["features"]
        assert features
        gains = [float(row["gain"]) for row in features]
        assert gains == sorted(gains, reverse=True)
        for row in features:
            assert set(row) >= {
                "feature",
                "gain",
                "gain_share",
                "mean_abs_shap",
                "mean_signed_shap",
                "correlation_with_label",
                "finite_sample_size",
            }
            assert float(row["gain"]) >= 0.0
            assert 0.0 <= float(row["gain_share"]) <= 1.0
            assert float(row["mean_abs_shap"]) >= 0.0
            assert float(row["mean_abs_shap"]) + 1e-6 >= abs(float(row["mean_signed_shap"]))
            assert -1.0 <= float(row["correlation_with_label"]) <= 1.0
            assert float(row["finite_sample_size"]) >= 0.0
        if sum(gains) > 0.0:
            assert sum(float(row["gain_share"]) for row in features) == pytest.approx(1.0, abs=1e-4)
        assert "Highest gain feature:" in model["top_feature_summary"]

    late_samples = late_model["sample_sizes"]
    assert late_samples["total_assigned_samples"] == (
        late_samples["train"] + late_samples["calibration"] + late_samples["test"]
    )
    assert late_samples["train"] > 0
    assert late_samples["calibration"] > 0
    assert late_samples["test"] > 0
    demand_samples = demand_model["sample_sizes"]
    assert demand_samples["total_rows"] == (
        demand_samples["train"] + demand_samples["calibration_holdout"] + demand_samples["test"]
    )
    assert demand_samples["source_scenarios"] == 4
    assert demand_model["test_mae_orders"] >= 0.0

    class _FakeBooster:
        def __init__(self) -> None:
            self.seen_kwargs: dict[str, Any] | None = None
            self.seen_importance_type: str | None = None

        def predict(self, matrix: np.ndarray[Any, Any], **kwargs: Any) -> np.ndarray[Any, Any]:
            self.seen_kwargs = dict(kwargs)
            return np.ones((matrix.shape[0], 4), dtype=np.float64)

        def feature_importance(self, *, importance_type: str) -> np.ndarray[Any, Any]:
            self.seen_importance_type = importance_type
            return np.array([2.0, 1.0, 1.0], dtype=np.float64)

    booster = _FakeBooster()
    rows = insight._attribution_feature_table(
        feature_names=("a", "b", "c"),
        matrix=np.array([[1.0, 2.0, 3.0], [4.0, 5.0, 6.0]], dtype=np.float64),
        labels=[0.0, 1.0],
        booster=booster,
    )
    assert booster.seen_kwargs == {"pred_contrib": True}
    assert booster.seen_importance_type == "gain"
    assert rows[0]["feature"] == "a"
    assert rows[0]["gain"] == pytest.approx(2.0)
    assert rows[0]["gain_share"] == pytest.approx(0.5)
    assert rows[0]["mean_abs_shap"] == pytest.approx(1.0)


def test_placement_deficit_windows_and_recommendations(analysis_run: _AnalysisRun) -> None:
    placement = analysis_run.summary["placement_and_shifts"]
    hourly = placement["hourly"]
    assert len(hourly) == 24
    assert [row["cairo_hour"] for row in hourly] == list(range(24))
    for row in hourly:
        assert set(row) >= {
            "cairo_hour",
            "cairo_hour_label",
            "order_count",
            "scenario_run_sample_size",
            "store_run_sample_size",
            "assigned_sample_size",
            "is_peak_deficit",
        }
        assert int(row["scenario_run_sample_size"]) <= int(row["store_run_sample_size"])
        assert int(row["assigned_sample_size"]) <= int(row["order_count"])
    flagged_hours = {row["cairo_hour"] for row in hourly if row["is_peak_deficit"]}
    deficit_hours = {row["cairo_hour"] for row in placement["deficit_windows"]}
    assert deficit_hours == flagged_hours
    assert placement["recommendations"]
    assert any("Cairo" in item and "orders" in item for item in placement["recommendations"])
    assert any("Shift reallocation candidate" in item for item in placement["recommendations"])
    assert placement["top_demand_zones"]
    assert (
        sum(row["order_count"] for row in placement["top_demand_zones"])
        <= placement["hourly_sample_context"]["total_orders"]
    )


def test_markdown_rendering_disclosure_and_reproduction_command(
    analysis_run: _AnalysisRun,
) -> None:
    summary = analysis_run.summary
    rendered = insight.render_markdown(summary)
    assert rendered == analysis_run.report_text
    lines = rendered.splitlines()
    assert lines[0] == "# DispatchIQ Insight Analysis and Limitations Report (M06)"
    assert lines[1] == ""
    assert lines[2].startswith("> **Synthetic-Data & Non-Causal Limitations:**")
    assert rendered.index("Synthetic-Data & Non-Causal Limitations") < rendered.index(
        "## 1. Lateness Drivers & Feature Attribution"
    )
    assert summary["reproduction_command"] in rendered
    assert "```bash" in rendered
    assert summary["simulator_config_hash"] in rendered
    assert summary["analysis_hash"] in rendered
    assert "## 2. Batching & Rider Utilization" in rendered
    assert "## 3. Friday & Weather Effects" in rendered
    assert "## 4. Store/Rider Placement & Shift Recommendations" in rendered
    assert "## 5. ±20% Demand Sensitivity" in rendered
    assert "## 6. Limitations & Non-Causal Interpretation" in rendered
    assert "pred_contrib=True" in rendered
    assert "Mean \\|SHAP\\|" in rendered
    assert "do not establish causal effects" in rendered

    default_command = insight._build_reproduction_command(
        days=5,
        seeds=(1, 2, 3),
        scale="small",
        start_day=insight.DEFAULT_START_DAY,
    )
    assert default_command == DEFAULT_REPRODUCTION_COMMAND
    assert insight.parse_seeds("1,2,3") == (1, 2, 3)
    with pytest.raises(ValueError):
        insight.parse_seeds("1,1")
    with pytest.raises(ValueError):
        insight.parse_seeds("-1")


def test_checked_in_report_uses_required_reproduction_command() -> None:
    report_path = insight.REPO_ROOT / "docs" / "insight-report.md"
    assert report_path.is_file()
    text = report_path.read_text(encoding="utf-8")
    assert text.splitlines()[2].startswith("> **Synthetic-Data & Non-Causal Limitations:**")
    assert "```bash\n" + DEFAULT_REPRODUCTION_COMMAND + "\n```" in text
    assert "`insight_summary.json`" in text
    assert "## 6. Limitations & Non-Causal Interpretation" in text
