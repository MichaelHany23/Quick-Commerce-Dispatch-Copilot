"""Worker process entry point.

The worker requires an explicit geographic ``Bounds`` configuration so routing
never falls back to an undocumented Cairo bounding box. Configure:

- ``DISPATCH_BOUNDS_MIN_LATITUDE``, ``DISPATCH_BOUNDS_MIN_LONGITUDE``,
  ``DISPATCH_BOUNDS_MAX_LATITUDE``, ``DISPATCH_BOUNDS_MAX_LONGITUDE`` (required)
- ``OSRM_BASE_URL`` (optional; when absent the deterministic in-memory provider
  is used for tests and local wiring)
- ``OSRM_TIMEOUT_S``, ``OSRM_SOURCE_VERSION``, ``IN_MEMORY_SPEED_MPS`` (optional)

Validated database/lease/poll/solver settings come from ``WorkerSettings``.
"""

from __future__ import annotations

import logging
import os
import signal
import threading
from collections.abc import Mapping
from datetime import UTC, datetime
from types import FrameType

from dispatchiq_core.geo import Bounds
from dispatchiq_core.ports import Clock, TravelTimeProvider
from dispatchiq_optimizer.fallback import FallbackLadderConfig, FallbackMode
from dispatchiq_persistence.db import create_database_engine, create_session_factory
from dispatchiq_persistence.repositories.plans import SqlAlchemyDispatchUnitOfWork
from sqlalchemy import Engine

from dispatchiq_worker.handlers import RoutingJobHandler
from dispatchiq_worker.plan_handler import PlanHandler
from dispatchiq_worker.runner import WorkerRunner
from dispatchiq_worker.settings import WorkerSettings
from dispatchiq_worker.travel_time import (
    InMemoryTravelTimeProvider,
    OsrmTableConfig,
    OsrmTableTravelTimeProvider,
)

logger = logging.getLogger(__name__)

REPLAN_JOB_TYPE = "replan"
_BOUND_KEYS = (
    "DISPATCH_BOUNDS_MIN_LATITUDE",
    "DISPATCH_BOUNDS_MIN_LONGITUDE",
    "DISPATCH_BOUNDS_MAX_LATITUDE",
    "DISPATCH_BOUNDS_MAX_LONGITUDE",
)


class SystemClock:
    """UTC wall clock for the worker process."""

    def now_utc(self) -> datetime:
        return datetime.now(UTC)


def _bounds_from_env(environ: Mapping[str, str]) -> Bounds:
    missing = [name for name in _BOUND_KEYS if not environ.get(name, "").strip()]
    if missing:
        raise ValueError(f"Missing required geographic bounds configuration: {', '.join(missing)}")
    try:
        values = [float(environ[name]) for name in _BOUND_KEYS]
    except ValueError as exc:
        raise ValueError("Geographic bounds values must be finite numbers") from exc
    return Bounds(
        min_latitude=values[0],
        min_longitude=values[1],
        max_latitude=values[2],
        max_longitude=values[3],
    )


def _positive_int_env(environ: Mapping[str, str], name: str, default: int) -> int:
    raw = environ.get(name, str(default)).strip()
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a positive integer") from exc
    if value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


def build_travel_time_provider(
    environ: Mapping[str, str],
    *,
    bounds: Bounds | None = None,
) -> TravelTimeProvider:
    """Build the configured travel-time provider from explicit environment values."""
    resolved_bounds = bounds if bounds is not None else _bounds_from_env(environ)
    base_url = environ.get("OSRM_BASE_URL", "").strip()
    if base_url:
        return OsrmTableTravelTimeProvider(
            OsrmTableConfig(
                base_url=base_url,
                bounds=resolved_bounds,
                timeout_s=_positive_int_env(environ, "OSRM_TIMEOUT_S", 5),
                source_version=environ.get("OSRM_SOURCE_VERSION", "1").strip() or "1",
            )
        )
    return InMemoryTravelTimeProvider(
        bounds=resolved_bounds,
        speed_mps=_positive_int_env(environ, "IN_MEMORY_SPEED_MPS", 10),
    )


def build_runner(
    *,
    settings: WorkerSettings,
    environ: Mapping[str, str] | None = None,
    clock: Clock | None = None,
    travel_time_provider: TravelTimeProvider | None = None,
) -> tuple[WorkerRunner, Engine]:
    """Assemble the worker runtime; returns the runner and database engine."""
    values = os.environ if environ is None else environ
    resolved_clock: Clock = clock if clock is not None else SystemClock()
    provider = (
        travel_time_provider
        if travel_time_provider is not None
        else build_travel_time_provider(values)
    )
    engine = create_database_engine(settings.database_url)
    session_factory = create_session_factory(engine)

    def uow_factory() -> SqlAlchemyDispatchUnitOfWork:
        return SqlAlchemyDispatchUnitOfWork(session_factory, clock=resolved_clock)

    plan_handler = PlanHandler(
        unit_of_work_factory=uow_factory,
        clock=resolved_clock,
        travel_time_provider=provider,
        solver_timeout_ms=settings.solver_timeout_ms,
        fallback_config=FallbackLadderConfig(
            mode=FallbackMode(settings.solver_mode),
            enable_heuristic_fallback=settings.enable_heuristic_fallback,
            retain_prior_plan_on_failure=settings.retain_prior_plan_on_failure,
        ),
    )
    handler = RoutingJobHandler({REPLAN_JOB_TYPE: plan_handler})
    runner = WorkerRunner(
        unit_of_work_factory=uow_factory,
        handler=handler,
        worker_id=settings.worker_id,
        lease_seconds=settings.lease_duration_s,
        poll_interval_s=settings.poll_interval_s,
        max_concurrent_jobs=settings.max_concurrent_jobs,
    )
    return runner, engine


def main(environ: Mapping[str, str] | None = None) -> None:
    """Run the worker polling loop until interrupted."""
    logging.basicConfig(level=logging.INFO)
    values = os.environ if environ is None else environ
    settings = WorkerSettings.from_env(values)
    runner, engine = build_runner(settings=settings, environ=values)
    stop_event = threading.Event()

    def _handle_stop(signum: int, frame: FrameType | None) -> None:
        del signum, frame
        stop_event.set()

    signal.signal(signal.SIGINT, _handle_stop)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_stop)
    try:
        logger.info("worker starting worker_id=%s", settings.worker_id)
        runner.run_forever(stop_event)
    finally:
        engine.dispose()
        logger.info("worker stopped worker_id=%s", settings.worker_id)


if __name__ == "__main__":
    main()


__all__ = [
    "REPLAN_JOB_TYPE",
    "SystemClock",
    "build_runner",
    "build_travel_time_provider",
    "main",
]
