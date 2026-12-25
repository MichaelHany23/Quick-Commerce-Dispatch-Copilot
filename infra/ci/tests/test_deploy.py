"""Deterministic tests for R04 pinned-SHA deployment, smoke gating, and rollback."""

from __future__ import annotations

from pathlib import Path

import pytest

from infra.ci.deploy import execute_deploy, main


def test_deploy_promotes_when_migrations_and_smoke_pass() -> None:
    record = execute_deploy(
        environment="staging",
        target_sha="abcdef1234",
        previous_good_sha="1234567890",
        run_migrations=lambda _: True,
        deploy_release=lambda _: True,
        run_smoke_check=lambda _: True,
    )
    assert record.status == "promoted"
    assert record.active_sha == "abcdef1234"
    assert record.rolled_back is False


def test_deploy_rolls_back_automatically_on_smoke_failure() -> None:
    deployed: list[str] = []

    def _deploy(sha: str) -> bool:
        deployed.append(sha)
        return True

    record = execute_deploy(
        environment="staging",
        target_sha="abcdef1234",
        previous_good_sha="1234567890",
        run_migrations=lambda _: True,
        deploy_release=_deploy,
        run_smoke_check=lambda _: False,
    )
    assert record.status == "rolled_back"
    assert record.rolled_back is True
    assert record.active_sha == "1234567890"
    assert deployed == ["abcdef1234", "1234567890"]


def test_deploy_rejects_unpinned_sha_and_supports_greedy_flag(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="commit SHA"):
        execute_deploy(
            environment="staging",
            target_sha="latest",
            previous_good_sha=None,
            run_migrations=lambda _: True,
            deploy_release=lambda _: True,
            run_smoke_check=lambda _: True,
        )

    out_file = tmp_path / "deploy_record.json"
    rc = main(
        [
            "--environment",
            "staging",
            "--target-sha",
            "abcdef1234",
            "--previous-good-sha",
            "1234567890",
            "--force-greedy-fallback",
            "--record-out",
            str(out_file),
        ]
    )
    assert rc == 0
    assert "greedy_only" in out_file.read_text(encoding="utf-8")
