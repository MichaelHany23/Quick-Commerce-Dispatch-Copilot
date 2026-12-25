"""Database backup, checksum manifest, and retention pruning automation (R02).

Never logs database credentials and always exits nonzero if ``pg_dump`` fails.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse

CommandRunner = Callable[[Sequence[str]], int]


@dataclass(frozen=True)
class BackupResult:
    """Traceable backup artifact summary without credentials."""

    backup_file: Path
    manifest_file: Path
    sha256: str
    size_bytes: int
    created_at_utc: str
    pruned_files: tuple[str, ...]


def sanitize_db_target(database_url: str) -> str:
    """Return a credential-free host/database summary for safe logging."""
    parsed = urlparse(database_url)
    host = parsed.hostname or "unknown-host"
    port = f":{parsed.port}" if parsed.port else ""
    db_name = parsed.path.lstrip("/") or "unknown-db"
    return f"{host}{port}/{db_name}"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def prune_expired_backups(
    backup_dir: Path,
    *,
    retain_days: int,
    now_utc: datetime | None = None,
) -> tuple[str, ...]:
    """Delete ``*.dump`` and matching ``*.manifest.json`` files older than ``retain_days``."""
    if retain_days < 1:
        raise ValueError("retain_days must be >= 1")
    reference = now_utc if now_utc is not None else datetime.now(UTC)
    cutoff = reference - timedelta(days=retain_days)
    pruned: list[str] = []

    if not backup_dir.exists():
        return ()

    for dump_file in sorted(backup_dir.glob("dispatchiq_*.dump")):
        mtime = datetime.fromtimestamp(dump_file.stat().st_mtime, tz=UTC)
        if mtime < cutoff:
            dump_file.unlink()
            pruned.append(dump_file.name)
            manifest = dump_file.with_suffix(".manifest.json")
            if manifest.exists():
                manifest.unlink()
                pruned.append(manifest.name)
    return tuple(pruned)


def _default_runner(cmd: Sequence[str]) -> int:
    completed = subprocess.run(list(cmd), check=False)
    return completed.returncode


def run_backup(
    *,
    database_url: str,
    backup_dir: Path,
    retain_days: int = 14,
    now_utc: datetime | None = None,
    runner: CommandRunner = _default_runner,
) -> BackupResult:
    """Create a PostgreSQL custom-format backup with SHA-256 manifest and prune old dumps."""
    if not database_url.strip():
        raise ValueError("DATABASE_URL is required for backup.")

    now = now_utc if now_utc is not None else datetime.now(UTC)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    backup_dir.mkdir(parents=True, exist_ok=True)
    dump_path = backup_dir / f"dispatchiq_{stamp}.dump"
    manifest_path = dump_path.with_suffix(".manifest.json")

    cmd = ["pg_dump", "--format=custom", "--no-owner", "--file", str(dump_path), database_url]
    rc = runner(cmd)
    if rc != 0 or not dump_path.exists() or dump_path.stat().st_size == 0:
        if dump_path.exists():
            dump_path.unlink()
        raise RuntimeError(
            f"pg_dump failed (exit={rc}) for target {sanitize_db_target(database_url)}"
        )

    checksum = sha256_file(dump_path)
    size_bytes = dump_path.stat().st_size
    pruned = prune_expired_backups(backup_dir, retain_days=retain_days, now_utc=now)

    manifest = {
        "backup_file": dump_path.name,
        "sha256": checksum,
        "size_bytes": size_bytes,
        "target": sanitize_db_target(database_url),
        "created_at_utc": now.isoformat(),
        "retain_days": retain_days,
        "pruned_files": list(pruned),
    }
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )

    return BackupResult(
        backup_file=dump_path,
        manifest_file=manifest_path,
        sha256=checksum,
        size_bytes=size_bytes,
        created_at_utc=now.isoformat(),
        pruned_files=pruned,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create a checksummed DispatchIQ DB backup (R02).")
    parser.add_argument("--backup-dir", type=Path, default=Path("backups"))
    parser.add_argument("--retain-days", type=int, default=14)
    args = parser.parse_args(argv)

    database_url = os.environ.get("DATABASE_URL", "")
    try:
        result = run_backup(
            database_url=database_url,
            backup_dir=args.backup_dir,
            retain_days=args.retain_days,
        )
    except Exception as exc:
        print(f"Backup failed: {exc}", file=sys.stderr)
        return 2

    print(
        json.dumps(
            {
                "status": "ok",
                "backup_file": str(result.backup_file),
                "sha256": result.sha256,
                "size_bytes": result.size_bytes,
                "pruned_count": len(result.pruned_files),
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
