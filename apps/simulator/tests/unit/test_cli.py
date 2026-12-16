from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

import pytest
from dispatchiq_persistence.simulation_runs import AcceptedCounts, SimulationRunConflictError
from dispatchiq_simulator import cli
from dispatchiq_simulator.cli import main
from dispatchiq_simulator.persist import PersistScenarioResult, RejectedRecord
from sqlalchemy.exc import OperationalError


def test_cli_outputs_a_machine_readable_deterministic_sample(
    capsys: pytest.CaptureFixture[str],
) -> None:
    arguments = ["--day", "2026-12-13", "--seed", "2026", "--scale", "small"]

    assert main(arguments) == 0
    first = capsys.readouterr().out
    assert main(arguments) == 0
    second = capsys.readouterr().out

    assert json.loads(first) == json.loads(second)
    assert len(json.loads(first)["orders"]) > 0


def test_cli_writes_sample_to_explicit_output_file(tmp_path: Path) -> None:
    output = tmp_path / "scenario.json"

    assert main(["--day", "2026-12-13", "--seed", "2", "--output", str(output)]) == 0
    parsed = json.loads(output.read_text(encoding="utf-8"))
    assert parsed["run"]["day"] == "2026-12-13"


def test_cli_load_requires_database_url(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)

    result = main(["--day", "2026-12-13", "--mode", "load"])

    captured = capsys.readouterr()
    assert result == 2
    assert captured.out == ""
    assert "DATABASE_URL" in captured.err


def test_cli_load_rejects_invalid_database_url(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DATABASE_URL", "sqlite:///tmp.db")

    result = main(["--day", "2026-12-13", "--mode", "load"])

    captured = capsys.readouterr()
    assert result == 2
    assert captured.out == ""
    assert "PostgreSQL" in captured.err


def test_cli_load_emits_loaded_json_to_stdout_and_output_file(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://dispatchiq@127.0.0.1:55432/dispatchiq_test")
    expected_run_id = uuid4()

    def _fake_persist(
        scenario: object,
        config: object,
        *,
        database_url: str,
    ) -> PersistScenarioResult:
        assert database_url.endswith("/dispatchiq_test")
        return PersistScenarioResult(
            run_id=expected_run_id,
            status="loaded",
            accepted=AcceptedCounts(stores=3, riders=12, orders=60, events=60),
            rejected=(),
        )

    monkeypatch.setattr(cli, "persist_scenario_to_database", _fake_persist)

    exit_code = main(["--day", "2026-12-13", "--seed", "12", "--mode", "load"])
    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload == {
        "run_id": str(expected_run_id),
        "status": "loaded",
        "accepted": {"stores": 3, "riders": 12, "orders": 60, "events": 60},
        "rejected": [],
    }

    output = tmp_path / "load-result.json"
    assert (
        main(["--day", "2026-12-13", "--seed", "12", "--mode", "load", "--output", str(output)])
        == 0
    )
    assert json.loads(output.read_text(encoding="utf-8")) == payload


def test_cli_load_emits_rejected_json_with_zero_counts_and_nonzero_exit(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://dispatchiq@127.0.0.1:55432/dispatchiq_test")
    expected_run_id = uuid4()

    def _fake_persist(
        scenario: object,
        config: object,
        *,
        database_url: str,
    ) -> PersistScenarioResult:
        return PersistScenarioResult(
            run_id=expected_run_id,
            status="rejected",
            accepted=AcceptedCounts(stores=0, riders=0, orders=0, events=0),
            rejected=(
                RejectedRecord(
                    record_type="order",
                    record_id="order-1",
                    code="invalid_promise_window",
                    reason="Promise window outside bounds",
                ),
            ),
        )

    monkeypatch.setattr(cli, "persist_scenario_to_database", _fake_persist)

    exit_code = main(["--day", "2026-12-13", "--seed", "12", "--mode", "load"])

    captured = capsys.readouterr()
    assert exit_code == 1
    assert captured.err == ""
    assert json.loads(captured.out) == {
        "run_id": str(expected_run_id),
        "status": "rejected",
        "accepted": {"stores": 0, "riders": 0, "orders": 0, "events": 0},
        "rejected": [
            {
                "record_type": "order",
                "record_id": "order-1",
                "code": "invalid_promise_window",
                "reason": "Promise window outside bounds",
            }
        ],
    }


def test_cli_load_surfaces_database_and_conflict_failures_to_stderr(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://dispatchiq@127.0.0.1:55432/dispatchiq_test")

    def _raise_conflict(
        scenario: object,
        config: object,
        *,
        database_url: str,
    ) -> PersistScenarioResult:
        raise SimulationRunConflictError("run_id conflict")

    monkeypatch.setattr(cli, "persist_scenario_to_database", _raise_conflict)
    assert main(["--day", "2026-12-13", "--mode", "load"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "run_id conflict" in captured.err

    def _raise_db_error(
        scenario: object,
        config: object,
        *,
        database_url: str,
    ) -> PersistScenarioResult:
        raise OperationalError("SELECT 1", {}, RuntimeError("connection refused"))

    monkeypatch.setattr(cli, "persist_scenario_to_database", _raise_db_error)
    assert main(["--day", "2026-12-13", "--mode", "load"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "connection refused" in captured.err


def test_cli_rejects_invalid_day() -> None:
    with pytest.raises(SystemExit) as exc_info:
        main(["--day", "not-a-day"])

    assert exc_info.value.code == 2


def test_cli_help_is_available(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc_info:
        main(["--help"])

    assert exc_info.value.code == 0
    assert "--day" in capsys.readouterr().out
