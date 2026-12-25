"""Deterministic unit tests for R02 backup, retention pruning, and restore verification."""

from __future__ import annotations

import os
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from infra.ci.backup import run_backup
from infra.ci.restore import run_restore_drill


def test_backup_creates_manifest_prunes_expired_and_restore_verifies_checksum(
    tmp_path: Path,
) -> None:
    now = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)
    old_dump = tmp_path / "dispatchiq_20261201T000000Z.dump"
    old_dump.write_bytes(b"old-dump-data")
    old_ts = (now - timedelta(days=20)).timestamp()
    os.utime(old_dump, (old_ts, old_ts))

    def _fake_dump(cmd: Sequence[str]) -> int:
        out_path = Path(cmd[cmd.index("--file") + 1])
        out_path.write_bytes(b"PGDMP-synthetic-backup-bytes")
        return 0

    result = run_backup(
        database_url="postgresql://user:supersecret@127.0.0.1:55432/dispatchiq",
        backup_dir=tmp_path,
        retain_days=14,
        now_utc=now,
        runner=_fake_dump,
    )

    assert result.backup_file.exists()
    assert result.manifest_file.exists()
    assert "supersecret" not in result.manifest_file.read_text(encoding="utf-8")
    assert old_dump.name in result.pruned_files
    assert not old_dump.exists()

    # Restore into non-local host is blocked by default
    with pytest.raises(PermissionError, match="non-local"):
        run_restore_drill(
            backup_file=result.backup_file,
            target_database_url="postgresql://prod.example.com:5432/dispatchiq",
            runner=lambda _: 0,
        )

    # Restore into local test DB succeeds
    drill = run_restore_drill(
        backup_file=result.backup_file,
        target_database_url="postgresql://dispatchiq@127.0.0.1:55432/dispatchiq_restore_test",
        runner=lambda _: 0,
    )
    assert drill.status == "restored_and_verified"
    assert drill.verified_sha256 == result.sha256

    # Corrupted dump fails checksum verification
    result.backup_file.write_bytes(b"corrupted-bytes")
    with pytest.raises(ValueError, match="checksum mismatch"):
        run_restore_drill(
            backup_file=result.backup_file,
            target_database_url="postgresql://dispatchiq@127.0.0.1:55432/dispatchiq_restore_test",
            runner=lambda _: 0,
        )
