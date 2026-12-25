"""Checksum-verified non-production database restore drill script (R02).

Refuses to restore into non-local/production databases unless explicitly authorized.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

from infra.ci.backup import sanitize_db_target, sha256_file

CommandRunner = Callable[[Sequence[str]], int]
LOCAL_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})


@dataclass(frozen=True)
class RestoreDrillResult:
    """Traceable restore drill verification output."""

    status: str
    backup_file: str
    verified_sha256: str
    target: str
    restored_at_utc: str


def verify_safe_restore_target(database_url: str, *, allow_non_local: bool = False) -> None:
    """Reject restoring into non-local databases unless ``allow_non_local=True``."""
    parsed = urlparse(database_url)
    host = (parsed.hostname or "").lower()
    db_name = parsed.path.lstrip("/").lower()
    if not host or not db_name:
        raise ValueError("Invalid TARGET_DATABASE_URL for restore.")
    if not allow_non_local and host not in LOCAL_HOSTS:
        raise PermissionError(
            f"Refusing to restore into non-local host '{host}' without --allow-non-local."
        )


def _default_runner(cmd: Sequence[str]) -> int:
    return subprocess.run(list(cmd), check=False).returncode


def run_restore_drill(
    *,
    backup_file: Path,
    target_database_url: str,
    allow_non_local: bool = False,
    runner: CommandRunner = _default_runner,
) -> RestoreDrillResult:
    """Verify backup SHA-256 manifest, restore via ``pg_restore``, and return drill summary."""
    verify_safe_restore_target(target_database_url, allow_non_local=allow_non_local)
    if not backup_file.exists():
        raise FileNotFoundError(f"Backup file not found: {backup_file}")

    manifest_path = backup_file.with_suffix(".manifest.json")
    if not manifest_path.exists():
        raise FileNotFoundError(f"Backup manifest missing: {manifest_path}")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    expected_sha = str(manifest.get("sha256", ""))
    actual_sha = sha256_file(backup_file)
    if not expected_sha or actual_sha != expected_sha:
        raise ValueError(
            f"Backup checksum mismatch for {backup_file.name}: expected {expected_sha}, "
            f"got {actual_sha}."
        )

    cmd = [
        "pg_restore",
        "--clean",
        "--if-exists",
        "--no-owner",
        "--dbname",
        target_database_url,
        str(backup_file),
    ]
    rc = runner(cmd)
    if rc != 0:
        raise RuntimeError(
            f"pg_restore failed (exit={rc}) against {sanitize_db_target(target_database_url)}"
        )

    return RestoreDrillResult(
        status="restored_and_verified",
        backup_file=backup_file.name,
        verified_sha256=actual_sha,
        target=sanitize_db_target(target_database_url),
        restored_at_utc=datetime.now(UTC).isoformat(),
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run a verified DispatchIQ restore drill (R02).")
    parser.add_argument("--backup-file", type=Path, required=True)
    parser.add_argument("--allow-non-local", action="store_true")
    args = parser.parse_args(argv)

    target_url = os.environ.get("TARGET_DATABASE_URL", "")
    try:
        result = run_restore_drill(
            backup_file=args.backup_file,
            target_database_url=target_url,
            allow_non_local=args.allow_non_local,
        )
    except Exception as exc:
        print(f"Restore drill failed: {exc}", file=sys.stderr)
        return 2

    print(json.dumps(result.__dict__, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
