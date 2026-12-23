"""Validated worker process settings limited to database/job execution config."""

from __future__ import annotations

import os
import socket
from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import urlsplit


def _database_url(environ: Mapping[str, str]) -> str:
    value = environ.get("DATABASE_URL", "").strip()
    parsed = urlsplit(value)
    if (
        parsed.scheme not in {"postgresql", "postgresql+psycopg"}
        or not parsed.hostname
        or not parsed.path.strip("/")
    ):
        raise ValueError("DATABASE_URL must be a PostgreSQL URL with a host and database name")
    return value


def _positive_int(environ: Mapping[str, str], name: str, default: int) -> int:
    raw_value = environ.get(name, str(default))
    try:
        value = int(raw_value)
    except ValueError as exc:
        raise ValueError(f"{name} must be a positive integer") from exc
    if value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


_VALID_SOLVER_MODES = frozenset({"greedy_only", "ortools_with_fallback", "ortools_only"})


def _bool_env(environ: Mapping[str, str], name: str, default: bool) -> bool:
    raw_value = environ.get(name)
    if raw_value is None:
        return default
    normalized = raw_value.strip().lower()
    if normalized in {"true", "1"}:
        return True
    if normalized in {"false", "0"}:
        return False
    raise ValueError(f"{name} must be a boolean ('true'/'false'/'1'/'0')")


def _solver_mode(environ: Mapping[str, str]) -> str:
    raw = environ.get("DISPATCH_SOLVER_MODE", "greedy_only").strip().lower()
    if raw not in _VALID_SOLVER_MODES:
        allowed = ", ".join(sorted(_VALID_SOLVER_MODES))
        raise ValueError(f"DISPATCH_SOLVER_MODE must be one of: {allowed}")
    return raw


@dataclass(frozen=True, repr=False)
class WorkerSettings:
    """Validated job polling and solver bounds; database credentials are redacted."""

    database_url: str = field(repr=False)
    worker_id: str
    poll_interval_s: int
    lease_duration_s: int
    solver_timeout_ms: int
    max_concurrent_jobs: int
    solver_mode: str = "greedy_only"
    enable_heuristic_fallback: bool = True
    retain_prior_plan_on_failure: bool = True

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> WorkerSettings:
        """Load settings from an environment mapping or the process environment."""
        values = os.environ if environ is None else environ
        worker_id = values.get("WORKER_ID", socket.gethostname()).strip()
        if not worker_id:
            raise ValueError("WORKER_ID cannot be empty")

        poll_interval_s = _positive_int(values, "WORKER_POLL_INTERVAL_S", 1)
        lease_duration_s = _positive_int(values, "WORKER_LEASE_DURATION_S", 30)
        if lease_duration_s <= poll_interval_s:
            raise ValueError("WORKER_LEASE_DURATION_S must exceed WORKER_POLL_INTERVAL_S")

        return cls(
            database_url=_database_url(values),
            worker_id=worker_id,
            poll_interval_s=poll_interval_s,
            lease_duration_s=lease_duration_s,
            solver_timeout_ms=_positive_int(values, "SOLVER_TIMEOUT_MS", 6000),
            max_concurrent_jobs=_positive_int(values, "WORKER_MAX_CONCURRENT_JOBS", 1),
            solver_mode=_solver_mode(values),
            enable_heuristic_fallback=_bool_env(values, "DISPATCH_ENABLE_HEURISTIC_FALLBACK", True),
            retain_prior_plan_on_failure=_bool_env(
                values,
                "DISPATCH_RETAIN_PRIOR_PLAN_ON_FAILURE",
                True,
            ),
        )

    def __repr__(self) -> str:
        return (
            f"WorkerSettings(worker_id={self.worker_id!r}, "
            f"poll_interval_s={self.poll_interval_s}, "
            f"lease_duration_s={self.lease_duration_s}, "
            f"solver_timeout_ms={self.solver_timeout_ms}, "
            f"max_concurrent_jobs={self.max_concurrent_jobs}, "
            f"solver_mode={self.solver_mode!r}, "
            f"enable_heuristic_fallback={self.enable_heuristic_fallback!r}, "
            f"retain_prior_plan_on_failure={self.retain_prior_plan_on_failure!r}, "
            "database_url='[REDACTED]')"
        )
