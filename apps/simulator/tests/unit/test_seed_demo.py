"""Unit tests for deterministic demo seeding and initial re-plan event helpers."""

from __future__ import annotations

from datetime import UTC, date, datetime
from uuid import uuid4

import pytest
from dispatchiq_core.events import AggregateType, EventType, PlanReplanRequestedPayload
from dispatchiq_core.models import TriggerType
from dispatchiq_persistence.simulation_runs import AcceptedCounts
from dispatchiq_simulator import seed_demo as seed_demo_module
from dispatchiq_simulator.config import load_config
from dispatchiq_simulator.persist import PersistScenarioResult, RejectedRecord
from dispatchiq_simulator.seed_demo import (
    build_initial_replan_event,
    initial_replan_event_key,
    initial_replan_job_key,
    main,
    seed_demo,
)


def test_initial_replan_keys_and_event_are_deterministic_and_valid() -> None:
    run_id = uuid4()
    store_id = uuid4()
    job_id = uuid4()
    occurred_at = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)

    assert initial_replan_job_key(run_id, store_id) == f"sim:{run_id}:initial_replan:{store_id}"
    assert (
        initial_replan_event_key(run_id, store_id)
        == f"sim:{run_id}:plan.replan_requested:{store_id}"
    )

    first = build_initial_replan_event(
        run_id=run_id,
        store_id=store_id,
        job_id=job_id,
        occurred_at=occurred_at,
    )
    second = build_initial_replan_event(
        run_id=run_id,
        store_id=store_id,
        job_id=job_id,
        occurred_at=occurred_at,
    )

    assert first == second
    assert first.event_type == EventType.PLAN_REPLAN_REQUESTED
    assert first.aggregate_type == AggregateType.PLAN
    assert first.aggregate_id == job_id
    payload = first.parse_payload()
    assert isinstance(payload, PlanReplanRequestedPayload)
    assert payload.trigger == TriggerType.SIMULATOR
    assert payload.store_id == store_id
    assert payload.job_id == job_id
    assert payload.expected_plan_version is None


def test_seed_demo_skips_replan_enqueue_when_scenario_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run_id = uuid4()
    enqueue_called = False

    def _fake_persist(*_args: object, **_kwargs: object) -> PersistScenarioResult:
        return PersistScenarioResult(
            run_id=run_id,
            status="rejected",
            accepted=AcceptedCounts(stores=0, riders=0, orders=0, events=0),
            rejected=(
                RejectedRecord(
                    record_type="order",
                    record_id="order-1",
                    code="invalid_promise_window",
                    reason="outside bounds",
                ),
            ),
        )

    def _fail_if_called(*_args: object, **_kwargs: object) -> tuple[object, ...]:
        nonlocal enqueue_called
        enqueue_called = True
        raise AssertionError("enqueue_initial_replans must not be called for rejected runs")

    monkeypatch.setattr(seed_demo_module, "persist_scenario_to_database", _fake_persist)
    monkeypatch.setattr(seed_demo_module, "enqueue_initial_replans", _fail_if_called)

    result = seed_demo(
        load_config(),
        date(2026, 12, 13),
        seed=1234,
        scale="small",
        database_url="postgresql://dispatchiq@127.0.0.1:55432/dispatchiq_test",
    )

    assert result.load.status == "rejected"
    assert result.replan_jobs == ()
    assert enqueue_called is False


def test_seed_demo_cli_requires_database_url(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)

    exit_code = main(["--day", "2026-12-13", "--seed", "1234", "--scale", "small"])

    captured = capsys.readouterr()
    assert exit_code == 2
    assert captured.out == ""
    assert "DATABASE_URL" in captured.err


def test_seed_demo_cli_help_is_available(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc_info:
        main(["--help"])

    assert exc_info.value.code == 0
    assert "--day" in capsys.readouterr().out
