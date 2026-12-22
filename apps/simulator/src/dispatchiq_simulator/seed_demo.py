"""Deterministic local demo seeding and idempotent initial re-plan job enqueueing."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid5

from dispatchiq_core.events import (
    AggregateType,
    EventEnvelope,
    EventType,
    PlanReplanRequestedPayload,
)
from dispatchiq_core.models import ActorRef, ActorType, TriggerType
from dispatchiq_core.ports import Clock
from dispatchiq_persistence.db import create_database_engine, create_session_factory
from dispatchiq_persistence.repositories.plans import SqlAlchemyDispatchUnitOfWork
from dispatchiq_persistence.simulation_runs import SimulationRunConflictError
from sqlalchemy.exc import SQLAlchemyError

from dispatchiq_simulator.config import SimulatorConfig, SimulatorConfigError, load_config
from dispatchiq_simulator.generate import SimulatorGenerationError, generate_scenario
from dispatchiq_simulator.persist import (
    PersistScenarioResult,
    SimulatorPersistenceConfigError,
    database_url_from_env,
    persist_scenario_to_database,
)

DEFAULT_DEMO_DAY = date(2026, 12, 13)
DEFAULT_DEMO_SEED = 1234
DEFAULT_DEMO_SCALE = "small"


class _SystemClock:
    def now_utc(self) -> datetime:
        return datetime.now(UTC)


@dataclass(frozen=True)
class InitialReplanJobSummary:
    """Result of idempotently enqueueing one store's baseline re-plan job."""

    store_id: UUID
    job_id: UUID
    created: bool
    status: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "store_id": str(self.store_id),
            "job_id": str(self.job_id),
            "created": self.created,
            "status": self.status,
        }


@dataclass(frozen=True)
class SeedDemoResult:
    """Machine-readable result of seeding one deterministic demo day."""

    load: PersistScenarioResult
    replan_jobs: tuple[InitialReplanJobSummary, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            **self.load.to_dict(),
            "replan_jobs": [job.to_dict() for job in self.replan_jobs],
        }


def initial_replan_job_key(run_id: UUID, store_id: UUID) -> str:
    """Return the deterministic job idempotency key for a seeded store."""
    return f"sim:{run_id}:initial_replan:{store_id}"


def initial_replan_event_key(run_id: UUID, store_id: UUID) -> str:
    """Return the deterministic event idempotency key for a seeded store re-plan request."""
    return f"sim:{run_id}:plan.replan_requested:{store_id}"


def build_initial_replan_event(
    *,
    run_id: UUID,
    store_id: UUID,
    job_id: UUID,
    occurred_at: datetime,
) -> EventEnvelope:
    """Construct the canonical plan.replan_requested event required by PlanHandler."""
    payload = PlanReplanRequestedPayload(
        job_id=job_id,
        store_id=store_id,
        trigger=TriggerType.SIMULATOR,
        expected_plan_version=None,
    ).model_dump(mode="json")
    return EventEnvelope(
        event_id=uuid5(run_id, f"event:plan.replan_requested:{store_id}"),
        schema_version=1,
        event_type=EventType.PLAN_REPLAN_REQUESTED,
        aggregate_type=AggregateType.PLAN,
        aggregate_id=job_id,
        aggregate_version=1,
        occurred_at=occurred_at.astimezone(UTC),
        received_at=occurred_at.astimezone(UTC),
        idempotency_key=initial_replan_event_key(run_id, store_id),
        actor=ActorRef(type=ActorType.SIMULATOR, id="dispatchiq-simulator"),
        payload=payload,
    )


def enqueue_initial_replans(
    *,
    run_id: UUID,
    store_ids: Sequence[UUID],
    database_url: str,
    clock: Clock | None = None,
) -> tuple[InitialReplanJobSummary, ...]:
    """Idempotently enqueue baseline replan jobs and request events for each seeded store."""
    resolved_clock: Clock = clock if clock is not None else _SystemClock()
    engine = create_database_engine(database_url)
    try:
        session_factory = create_session_factory(engine)
        summaries: list[InitialReplanJobSummary] = []
        for store_id in store_ids:
            with SqlAlchemyDispatchUnitOfWork(session_factory, clock=resolved_clock) as uow:
                job, created = uow.jobs.enqueue_replan(
                    store_id=store_id,
                    trigger=TriggerType.SIMULATOR,
                    idempotency_key=initial_replan_job_key(run_id, store_id),
                    expected_plan_version=None,
                )
                if created:
                    uow.events.append(
                        build_initial_replan_event(
                            run_id=run_id,
                            store_id=store_id,
                            job_id=job.id,
                            occurred_at=job.created_at,
                        )
                    )
                summaries.append(
                    InitialReplanJobSummary(
                        store_id=store_id,
                        job_id=job.id,
                        created=created,
                        status=job.status.value,
                    )
                )
        return tuple(summaries)
    finally:
        engine.dispose()


def seed_demo(
    config: SimulatorConfig,
    day: date,
    *,
    seed: int,
    scale: str,
    database_url: str,
    clock: Clock | None = None,
) -> SeedDemoResult:
    """Persist one deterministic simulated day and enqueue initial baseline replan jobs."""
    scenario = generate_scenario(config, day, seed=seed, scale=scale)
    load_result = persist_scenario_to_database(scenario, config, database_url=database_url)
    if load_result.status == "rejected":
        return SeedDemoResult(load=load_result, replan_jobs=())
    replan_jobs = enqueue_initial_replans(
        run_id=scenario.run_id,
        store_ids=[store.id for store in scenario.stores],
        database_url=database_url,
        clock=clock,
    )
    return SeedDemoResult(load=load_result, replan_jobs=replan_jobs)


def _day_argument(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("day must use YYYY-MM-DD format") from exc


def _seed_argument(value: str) -> int:
    try:
        seed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("seed must be a non-negative integer") from exc
    if seed < 0:
        raise argparse.ArgumentTypeError("seed must be a non-negative integer")
    return seed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dispatchiq-seed-demo",
        description=(
            "Idempotently load one deterministic demo day and queue initial baseline plans."
        ),
    )
    parser.add_argument("--config", type=Path, help="YAML config path")
    parser.add_argument(
        "--day",
        type=_day_argument,
        default=DEFAULT_DEMO_DAY,
        help=f"simulation day (YYYY-MM-DD, default {DEFAULT_DEMO_DAY.isoformat()})",
    )
    parser.add_argument(
        "--seed",
        type=_seed_argument,
        default=DEFAULT_DEMO_SEED,
        help=f"simulation seed (default {DEFAULT_DEMO_SEED})",
    )
    parser.add_argument(
        "--scale",
        default=DEFAULT_DEMO_SCALE,
        help=f"configured scenario scale (default {DEFAULT_DEMO_SCALE})",
    )
    parser.add_argument("--output", type=Path, help="write JSON summary to this file")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        database_url = database_url_from_env()
        config = load_config(args.config)
        result = seed_demo(
            config,
            args.day,
            seed=args.seed,
            scale=args.scale,
            database_url=database_url,
        )
        rendered = json.dumps(
            result.to_dict(),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        if args.output is None:
            print(rendered)
        else:
            args.output.write_text(rendered + "\n", encoding="utf-8")
        return 1 if result.load.status == "rejected" else 0
    except (
        SimulatorConfigError,
        SimulatorGenerationError,
        SimulatorPersistenceConfigError,
        SimulationRunConflictError,
        SQLAlchemyError,
        OSError,
    ) as exc:
        print(f"dispatchiq-seed-demo: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "DEFAULT_DEMO_DAY",
    "DEFAULT_DEMO_SCALE",
    "DEFAULT_DEMO_SEED",
    "InitialReplanJobSummary",
    "SeedDemoResult",
    "build_initial_replan_event",
    "build_parser",
    "enqueue_initial_replans",
    "initial_replan_event_key",
    "initial_replan_job_key",
    "main",
    "seed_demo",
]
