from __future__ import annotations

import json
from pathlib import Path

import pytest
from dispatchiq_simulator.cli import main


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


def test_cli_rejects_persistence_mode_until_d05(capsys: pytest.CaptureFixture[str]) -> None:
    result = main(["--day", "2026-12-13", "--mode", "load"])

    assert result == 2
    assert "belongs to D05" in capsys.readouterr().err


def test_cli_rejects_invalid_day() -> None:
    with pytest.raises(SystemExit) as exc_info:
        main(["--day", "not-a-day"])

    assert exc_info.value.code == 2


def test_cli_help_is_available(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc_info:
        main(["--help"])

    assert exc_info.value.code == 0
    assert "--day" in capsys.readouterr().out
