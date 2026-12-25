"""Pinned-SHA deployment, readiness-gated promotion, and automatic rollback (R04).

Never embeds provider credentials; secrets stay in CI/host secret stores.
"""

from __future__ import annotations

import argparse
import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")
HookFn = Callable[[str], bool]


@dataclass(frozen=True)
class DeployRecord:
    """Machine-readable deployment and rollback audit record."""

    status: Literal["promoted", "rolled_back", "failed"]
    environment: str
    target_sha: str
    active_sha: str
    previous_good_sha: str | None
    solver_mode: str
    smoke_passed: bool
    rolled_back: bool
    timestamp_utc: str
    detail: str


def execute_deploy(
    *,
    environment: str,
    target_sha: str,
    previous_good_sha: str | None,
    force_greedy_fallback: bool = False,
    run_migrations: HookFn,
    deploy_release: HookFn,
    run_smoke_check: HookFn,
) -> DeployRecord:
    """Deploy a pinned commit SHA, gate promotion on smoke checks, and roll back on failure."""
    if not SHA_RE.match(target_sha):
        raise ValueError(f"target_sha must be a 7-40 char hex commit SHA, got '{target_sha}'")
    if previous_good_sha is not None and not SHA_RE.match(previous_good_sha):
        raise ValueError(f"Invalid previous_good_sha '{previous_good_sha}'")

    now_iso = datetime.now(UTC).isoformat()
    solver_mode = "greedy_only" if force_greedy_fallback else "ortools_with_fallback"

    if not run_migrations(target_sha):
        return DeployRecord(
            status="failed",
            environment=environment,
            target_sha=target_sha,
            active_sha=previous_good_sha or "none",
            previous_good_sha=previous_good_sha,
            solver_mode=solver_mode,
            smoke_passed=False,
            rolled_back=False,
            timestamp_utc=now_iso,
            detail="Pre-deploy database migration failed; traffic was not switched.",
        )

    if not deploy_release(target_sha):
        return DeployRecord(
            status="failed",
            environment=environment,
            target_sha=target_sha,
            active_sha=previous_good_sha or "none",
            previous_good_sha=previous_good_sha,
            solver_mode=solver_mode,
            smoke_passed=False,
            rolled_back=False,
            timestamp_utc=now_iso,
            detail="Release artifact deployment failed before smoke check.",
        )

    if run_smoke_check(target_sha):
        return DeployRecord(
            status="promoted",
            environment=environment,
            target_sha=target_sha,
            active_sha=target_sha,
            previous_good_sha=previous_good_sha,
            solver_mode=solver_mode,
            smoke_passed=True,
            rolled_back=False,
            timestamp_utc=now_iso,
            detail="Readiness and smoke checks passed; release promoted.",
        )

    # Smoke failed -> automatic rollback to previous_good_sha
    if previous_good_sha is not None and deploy_release(previous_good_sha):
        return DeployRecord(
            status="rolled_back",
            environment=environment,
            target_sha=target_sha,
            active_sha=previous_good_sha,
            previous_good_sha=previous_good_sha,
            solver_mode=solver_mode,
            smoke_passed=False,
            rolled_back=True,
            timestamp_utc=now_iso,
            detail=(
                f"Smoke check failed for {target_sha}; automatically rolled back to "
                f"{previous_good_sha}."
            ),
        )

    return DeployRecord(
        status="failed",
        environment=environment,
        target_sha=target_sha,
        active_sha=target_sha,
        previous_good_sha=previous_good_sha,
        solver_mode=solver_mode,
        smoke_passed=False,
        rolled_back=False,
        timestamp_utc=now_iso,
        detail="Smoke check failed and no previous good release was available for rollback.",
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Pinned-SHA deploy & rollback dry-run CLI (R04).")
    parser.add_argument("--environment", choices=("staging", "production"), default="staging")
    parser.add_argument("--target-sha", required=True)
    parser.add_argument("--previous-good-sha", default=None)
    parser.add_argument("--force-greedy-fallback", action="store_true")
    parser.add_argument("--simulate-smoke-failure", action="store_true")
    parser.add_argument("--record-out", type=Path, default=None)
    args = parser.parse_args(argv)

    record = execute_deploy(
        environment=args.environment,
        target_sha=args.target_sha,
        previous_good_sha=args.previous_good_sha,
        force_greedy_fallback=args.force_greedy_fallback,
        run_migrations=lambda _: True,
        deploy_release=lambda _: True,
        run_smoke_check=lambda _: not args.simulate_smoke_failure,
    )
    payload = json.dumps(record.__dict__, indent=2, sort_keys=True)
    if args.record_out is not None:
        args.record_out.parent.mkdir(parents=True, exist_ok=True)
        args.record_out.write_text(payload + "\n", encoding="utf-8")
    print(payload)
    return 0 if record.status == "promoted" else 1


if __name__ == "__main__":
    raise SystemExit(main())
