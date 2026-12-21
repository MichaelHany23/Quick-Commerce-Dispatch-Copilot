"""Unit and router contract tests for plan, re-plan job, and KPI endpoints."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from dispatchiq_api.dependencies import get_current_principal, get_dispatch_service
from dispatchiq_api.main import create_app
from dispatchiq_api.schemas import (
    JobStatusResponse,
    KPIResponse,
    PlanCurrentResponse,
    ReplanAcceptedResponse,
    ReplanRequest,
)
from dispatchiq_api.services.orders import UnknownStore
from dispatchiq_api.services.plans import (
    REPLAN_ENDPOINT,
    DispatchService,
)
from dispatchiq_api.settings import APISettings
from dispatchiq_core.errors import (
    AuthorizationError,
    DomainValidationError,
    IdempotencyConflict,
    StaleVersion,
    UnknownEntity,
)
from dispatchiq_core.events import (
    AggregateType,
    EventEnvelope,
    EventType,
    PlanReplanRequestedPayload,
)
from dispatchiq_core.models import (
    ActorRef,
    ActorType,
    Assignment,
    AssignmentExplanation,
    DegradedReason,
    GeoPoint,
    ObjectiveBreakdown,
    OrderStatus,
    Plan,
    PlanStatus,
    Principal,
    Rider,
    RiderCapacity,
    RiderStatus,
    Store,
    TriggerType,
    UserRole,
)
from dispatchiq_core.ports import JobRecord
from dispatchiq_persistence.repositories.kpis import KPIOrderRecord, KPIWindowData
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

STORE_ID = UUID("00000000-0000-4000-8000-000000000011")
PLAN_ID = UUID("00000000-0000-4000-8000-000000000012")
RIDER_ID = UUID("00000000-0000-4000-8000-000000000013")
ORDER_ID = UUID("00000000-0000-4000-8000-000000000014")
UTC_NOW = datetime(2026, 12, 8, 12, 0, 1, tzinfo=UTC)
BASE_TIME = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
TEST_DATABASE_URL = "postgresql+psycopg://dispatchiq@127.0.0.1:55432/dispatchiq_test"


class FixedClock:
    def __init__(self, now: datetime = UTC_NOW) -> None:
        self._now = now

    def now_utc(self) -> datetime:
        return self._now


@dataclass
class FakeIdempotencyRecord:
    request_hash: str
    status_code: int
    response_json: dict[str, Any]


class FakeIdempotencyRepository:
    def __init__(self) -> None:
        self.records: dict[tuple[str, str, str], FakeIdempotencyRecord] = {}
        self.add_calls: list[dict[str, Any]] = []

    def get(
        self,
        *,
        principal_id: str,
        endpoint: str,
        idempotency_key: str,
    ) -> FakeIdempotencyRecord | None:
        return self.records.get((principal_id, endpoint, idempotency_key))

    def add(
        self,
        *,
        principal_id: str,
        endpoint: str,
        idempotency_key: str,
        request_hash: str,
        status_code: int,
        response_json: dict[str, Any],
        created_at: datetime,
    ) -> None:
        self.add_calls.append(
            {
                "principal_id": principal_id,
                "endpoint": endpoint,
                "idempotency_key": idempotency_key,
                "request_hash": request_hash,
                "status_code": status_code,
                "response_json": dict(response_json),
                "created_at": created_at,
            }
        )
        self.records[(principal_id, endpoint, idempotency_key)] = FakeIdempotencyRecord(
            request_hash=request_hash,
            status_code=status_code,
            response_json=dict(response_json),
        )


class FailingIdempotencyRepository(FakeIdempotencyRepository):
    def get(
        self,
        *,
        principal_id: str,
        endpoint: str,
        idempotency_key: str,
    ) -> FakeIdempotencyRecord | None:
        del principal_id, endpoint, idempotency_key
        raise OperationalError("SELECT 1", {}, RuntimeError("connection refused"))


class FakeRiderRepository:
    def __init__(self, stores: dict[UUID, Store] | None = None) -> None:
        self.stores = dict(stores) if stores is not None else {STORE_ID: _store()}

    def get_store(self, store_id: UUID) -> Store | None:
        return self.stores.get(store_id)

    def get(self, rider_id: UUID) -> Rider | None:
        del rider_id
        return None

    def list_riders(
        self,
        *,
        store_id: UUID | None = None,
        status: RiderStatus | None = None,
        limit: int = 50,
        cursor: str | None = None,
    ) -> tuple[list[Rider], str | None]:
        del store_id, status, limit, cursor
        return [], None

    def update_status(self, rider_id: UUID, status: RiderStatus) -> Rider:
        raise NotImplementedError

    def update_capacity(self, rider_id: UUID, capacity: RiderCapacity) -> Rider:
        raise NotImplementedError


class FakePlanRepository:
    def __init__(self) -> None:
        self.plan: Plan | None = None
        self.get_current_calls: list[UUID | None] = []

    def get_current(self, store_id: UUID | None = None) -> Plan | None:
        self.get_current_calls.append(store_id)
        if self.plan is None:
            return None
        if store_id is not None and self.plan.store_id != store_id:
            return None
        return self.plan

    def get_by_version(self, store_id: UUID, version: int) -> Plan | None:
        if (
            self.plan is not None
            and self.plan.store_id == store_id
            and self.plan.version == version
        ):
            return self.plan
        return None

    def publish_next(self, plan: Plan, *, expected_version: int) -> Plan:
        del expected_version
        self.plan = plan
        return plan


class FakeJobRepository:
    def __init__(self, clock: FixedClock) -> None:
        self._clock = clock
        self.jobs: dict[UUID, JobRecord] = {}
        self.by_key: dict[str, JobRecord] = {}
        self.enqueue_calls: list[dict[str, Any]] = []

    def enqueue_replan(
        self,
        *,
        store_id: UUID,
        trigger: TriggerType,
        idempotency_key: str,
        expected_plan_version: int | None,
    ) -> tuple[JobRecord, bool]:
        self.enqueue_calls.append(
            {
                "store_id": store_id,
                "trigger": trigger,
                "idempotency_key": idempotency_key,
                "expected_plan_version": expected_plan_version,
            }
        )
        existing = self.by_key.get(idempotency_key)
        if existing is not None:
            if (
                existing.store_id != store_id
                or existing.expected_plan_version != expected_plan_version
            ):
                raise IdempotencyConflict("Conflicting job parameters")
            return existing, False
        now = self._clock.now_utc()
        job = JobRecord(
            id=uuid4(),
            job_type="replan",
            store_id=store_id,
            status=PlanStatus.QUEUED,
            idempotency_key=idempotency_key,
            expected_plan_version=expected_plan_version,
            created_at=now,
            updated_at=now,
        )
        self.jobs[job.id] = job
        self.by_key[idempotency_key] = job
        return job, True

    def get(self, job_id: UUID) -> JobRecord | None:
        return self.jobs.get(job_id)

    def claim_next(self, *, worker_id: str, lease_seconds: int) -> JobRecord | None:
        raise NotImplementedError

    def heartbeat(self, *, job_id: UUID, worker_id: str, lease_seconds: int) -> bool:
        raise NotImplementedError

    def complete(
        self,
        *,
        job_id: UUID,
        worker_id: str,
        status: PlanStatus,
        result_plan_id: UUID | None = None,
        error_code: str | None = None,
        error_detail: str | None = None,
    ) -> JobRecord:
        raise NotImplementedError


class FakeEventRepository:
    def __init__(self) -> None:
        self.events: list[EventEnvelope] = []

    def append(self, event: EventEnvelope) -> tuple[int, bool]:
        self.events.append(event)
        return len(self.events), True

    def replay_since(
        self,
        *,
        after_seq: int,
        store_id: UUID | None = None,
        limit: int = 500,
    ) -> list[tuple[int, EventEnvelope]]:
        del after_seq, store_id, limit
        return []

    def latest_seq(self, *, store_id: UUID | None = None) -> int:
        del store_id
        return len(self.events)


class FakeKPIRepository:
    def __init__(self, window: KPIWindowData | None = None) -> None:
        self.window = window if window is not None else _empty_window()
        self.calls: list[dict[str, Any]] = []

    def load_window(
        self,
        *,
        from_utc: datetime,
        to_utc: datetime,
        store_id: UUID | None,
        plan_version: int | None,
    ) -> KPIWindowData:
        self.calls.append(
            {
                "from_utc": from_utc,
                "to_utc": to_utc,
                "store_id": store_id,
                "plan_version": plan_version,
            }
        )
        return self.window


class FakeDispatchUnitOfWork:
    def __init__(
        self,
        *,
        clock: FixedClock,
        stores: dict[UUID, Store] | None = None,
        plans: FakePlanRepository | None = None,
        jobs: FakeJobRepository | None = None,
        events: FakeEventRepository | None = None,
        idempotency: FakeIdempotencyRepository | None = None,
        kpis: FakeKPIRepository | None = None,
    ) -> None:
        self._riders = FakeRiderRepository(stores)
        self._plans = plans if plans is not None else FakePlanRepository()
        self._jobs = jobs if jobs is not None else FakeJobRepository(clock)
        self._events = events if events is not None else FakeEventRepository()
        self._idempotency = idempotency if idempotency is not None else FakeIdempotencyRepository()
        self._kpis = kpis if kpis is not None else FakeKPIRepository()
        self.enter_count = 0
        self.commit_count = 0
        self.rollback_count = 0

    @property
    def riders(self) -> FakeRiderRepository:
        return self._riders

    @property
    def plans(self) -> FakePlanRepository:
        return self._plans

    @property
    def jobs(self) -> FakeJobRepository:
        return self._jobs

    @property
    def events(self) -> FakeEventRepository:
        return self._events

    @property
    def idempotency(self) -> FakeIdempotencyRepository:
        return self._idempotency

    @property
    def kpis(self) -> FakeKPIRepository:
        return self._kpis

    def __enter__(self) -> FakeDispatchUnitOfWork:
        self.enter_count += 1
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: object,
        traceback: object,
    ) -> None:
        del exc_value, traceback
        if exc_type is None:
            self.commit_count += 1
        else:
            self.rollback_count += 1

    def commit(self) -> None:
        self.commit_count += 1

    def rollback(self) -> None:
        self.rollback_count += 1


def _store() -> Store:
    return Store(
        id=STORE_ID,
        name="Synthetic Dispatch Store",
        location=GeoPoint(latitude=30.0444, longitude=31.2357),
        opens_at=time(8),
        closes_at=time(23),
        prep_time_s=300,
        timezone="Africa/Cairo",
    )


def _principal(*roles: UserRole, actor_id: str = "dispatcher-1") -> Principal:
    return Principal(
        actor_id=actor_id,
        roles=frozenset(roles if roles else (UserRole.DISPATCHER,)),
        expires_at=datetime(2026, 12, 9, 12, 0, tzinfo=UTC),
    )


def _plan(
    *,
    version: int = 1,
    status: PlanStatus = PlanStatus.SUCCEEDED,
    degraded_reason: DegradedReason | None = None,
    created_at: datetime = BASE_TIME,
) -> Plan:
    resolved_reason = degraded_reason
    if status == PlanStatus.DEGRADED and resolved_reason is None:
        resolved_reason = DegradedReason.HEURISTIC_FALLBACK
    assignment = Assignment(
        plan_id=PLAN_ID,
        plan_version=version,
        order_id=ORDER_ID,
        rider_id=RIDER_ID,
        sequence=1,
        planned_pickup_at=created_at + timedelta(minutes=2),
        planned_delivery_at=created_at + timedelta(minutes=10),
        explanation=AssignmentExplanation(
            marginal_cost_s=120,
            next_best_rider_id=None,
            slack_s=300,
            binding_constraints=("shift_end",),
        ),
    )
    return Plan(
        id=PLAN_ID,
        store_id=STORE_ID,
        version=version,
        created_at=created_at,
        trigger=TriggerType.MANUAL_REPLAN,
        status=status,
        solver_name="nearest_available_rider",
        solver_time_ms=37,
        objective=ObjectiveBreakdown(
            lateness_s=0,
            travel_time_s=240,
            unassigned_count=0,
            workload_imbalance_s=0,
            total_cost=240,
        ),
        degraded_reason=resolved_reason,
        input_event_watermark=4,
        assignments=(assignment,),
        unassigned_orders=(),
    )


def _empty_window(plan_version: int | None = None) -> KPIWindowData:
    return KPIWindowData(
        orders=(),
        assigned_rider_count=0,
        total_rider_count=0,
        current_plan_version=plan_version,
    )


def _replan_model(*, expected: int | None = None) -> ReplanRequest:
    return ReplanRequest(
        store_id=STORE_ID,
        trigger=TriggerType.MANUAL_REPLAN,
        expected_plan_version=expected,
    )


def _new_service(
    *,
    clock: FixedClock | None = None,
    plans: FakePlanRepository | None = None,
    stores: dict[UUID, Store] | None = None,
    idempotency: FakeIdempotencyRepository | None = None,
    kpis: FakeKPIRepository | None = None,
) -> tuple[DispatchService, FakeDispatchUnitOfWork]:
    resolved_clock = clock if clock is not None else FixedClock()
    uow = FakeDispatchUnitOfWork(
        clock=resolved_clock,
        stores=stores,
        plans=plans,
        idempotency=idempotency,
        kpis=kpis,
    )
    service = DispatchService(
        unit_of_work_factory=lambda: uow,
        clock=resolved_clock,
    )
    return service, uow


def _build_app(
    *,
    principal: Principal | None = None,
    service: DispatchService | None = None,
    clock: FixedClock | None = None,
) -> FastAPI:
    app = create_app(
        settings=APISettings(app_env="test", database_url=TEST_DATABASE_URL),
        clock=clock if clock is not None else FixedClock(),
    )
    if principal is not None:

        def _override_principal() -> Principal:
            return principal

        app.dependency_overrides[get_current_principal] = _override_principal
    if service is not None:

        def _override_service() -> DispatchService:
            return service

        app.dependency_overrides[get_dispatch_service] = _override_service
    return app


def test_current_plan_no_plan_and_published_plan_mapping() -> None:
    service, uow = _new_service()
    response = service.get_current_plan(STORE_ID)
    assert response.status == "no_plan"
    assert response.plan is None
    assert response.server_time == UTC_NOW
    assert uow.plans.get_current_calls == [STORE_ID]

    uow.plans.plan = _plan(status=PlanStatus.DEGRADED)
    response = service.get_current_plan()
    assert response.status == "degraded"
    assert response.plan is not None
    assert response.plan.degraded is True
    assert response.plan.degraded_reason == DegradedReason.HEURISTIC_FALLBACK
    assert response.plan.version == 1
    assert response.plan.trigger == TriggerType.MANUAL_REPLAN
    assert response.plan.solver_name == "nearest_available_rider"
    assert response.plan.solver_time_ms == 37
    assert response.plan.assignments[0].plan_id == PLAN_ID


def test_enqueue_replan_persists_job_event_idempotency_and_replays() -> None:
    service, uow = _new_service()
    request = _replan_model()

    first = service.enqueue_replan(
        request=request,
        principal=_principal(),
        idempotency_key="unit-key-1",
    )
    assert first.status_code == 202
    assert first.replayed is False
    assert first.response.status == PlanStatus.QUEUED
    assert first.response.store_id == STORE_ID
    assert first.response.expected_plan_version is None

    job = next(iter(uow.jobs.jobs.values()))
    assert job.id == first.response.job_id
    assert uow.jobs.enqueue_calls[0]["idempotency_key"] != "unit-key-1"
    assert uow.jobs.enqueue_calls[0]["trigger"] == TriggerType.MANUAL_REPLAN

    assert len(uow.events.events) == 1
    event = uow.events.events[0]
    assert event.event_type == EventType.PLAN_REPLAN_REQUESTED
    assert event.aggregate_type == AggregateType.PLAN
    assert event.aggregate_id == job.id
    assert event.aggregate_version == 1
    assert event.actor == ActorRef(type=ActorType.USER, id="dispatcher-1")
    payload = PlanReplanRequestedPayload.model_validate(event.payload)
    assert payload.job_id == job.id
    assert payload.store_id == STORE_ID
    assert payload.trigger == TriggerType.MANUAL_REPLAN
    assert payload.expected_plan_version is None

    assert len(uow.idempotency.add_calls) == 1
    add_call = uow.idempotency.add_calls[0]
    assert add_call["endpoint"] == REPLAN_ENDPOINT
    assert add_call["status_code"] == 202
    assert add_call["response_json"]["job_id"] == str(job.id)
    canonical = json.dumps(
        request.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    assert add_call["request_hash"] == hashlib.sha256(canonical).hexdigest()

    replay = service.enqueue_replan(
        request=request,
        principal=_principal(),
        idempotency_key="unit-key-1",
    )
    assert replay.replayed is True
    assert replay.status_code == 202
    assert replay.response.job_id == first.response.job_id
    assert len(uow.jobs.jobs) == 1
    assert len(uow.events.events) == 1
    assert len(uow.jobs.enqueue_calls) == 1

    with pytest.raises(IdempotencyConflict) as conflict:
        service.enqueue_replan(
            request=_replan_model(expected=0),
            principal=_principal(),
            idempotency_key="unit-key-1",
        )
    assert conflict.value.code == "idempotency_conflict"


def test_enqueue_replan_authorization_and_idempotency_key_validation() -> None:
    service, uow = _new_service()
    with pytest.raises(AuthorizationError):
        service.enqueue_replan(
            request=_replan_model(),
            principal=_principal(UserRole.VIEWER),
            idempotency_key="key",
        )
    assert uow.jobs.enqueue_calls == []

    with pytest.raises(DomainValidationError) as missing:
        service.enqueue_replan(
            request=_replan_model(),
            principal=_principal(UserRole.ADMIN),
            idempotency_key=None,
        )
    assert missing.value.code == "validation_error"

    for bad_key in ("", "x" * 257):
        with pytest.raises(DomainValidationError):
            service.enqueue_replan(
                request=_replan_model(),
                principal=_principal(),
                idempotency_key=bad_key,
            )
    assert uow.jobs.enqueue_calls == []
    assert uow.events.events == []


def test_enqueue_replan_version_rules_and_unknown_store() -> None:
    service, uow = _new_service()
    with pytest.raises(UnknownStore) as unknown:
        service.enqueue_replan(
            request=ReplanRequest(store_id=uuid4(), expected_plan_version=None),
            principal=_principal(),
            idempotency_key="unknown-store",
        )
    assert unknown.value.code == "unknown_store"

    # No current plan: version 0 or null is allowed; any positive version is stale.
    with pytest.raises(StaleVersion) as stale_empty:
        service.enqueue_replan(
            request=_replan_model(expected=2),
            principal=_principal(),
            idempotency_key="stale-empty",
        )
    assert stale_empty.value.code == "stale_plan_version"

    accepted = service.enqueue_replan(
        request=_replan_model(expected=0),
        principal=_principal(),
        idempotency_key="empty-zero",
    )
    assert accepted.response.expected_plan_version == 0

    uow.plans.plan = _plan(version=3)
    with pytest.raises(DomainValidationError) as required:
        service.enqueue_replan(
            request=_replan_model(expected=None),
            principal=_principal(),
            idempotency_key="missing-version",
        )
    assert required.value.code == "validation_error"

    with pytest.raises(StaleVersion) as stale:
        service.enqueue_replan(
            request=_replan_model(expected=2),
            principal=_principal(),
            idempotency_key="stale-version",
        )
    assert stale.value.code == "stale_plan_version"

    matched = service.enqueue_replan(
        request=_replan_model(expected=3),
        principal=_principal(),
        idempotency_key="matching-version",
    )
    assert matched.response.expected_plan_version == 3


def test_job_status_found_and_missing() -> None:
    service, uow = _new_service()
    accepted = service.enqueue_replan(
        request=_replan_model(expected=0),
        principal=_principal(),
        idempotency_key="job-status-key",
    )
    response = service.get_job(accepted.response.job_id)
    assert isinstance(response, JobStatusResponse)
    assert response.job_id == accepted.response.job_id
    assert response.job_type == "replan"
    assert response.status == PlanStatus.QUEUED
    assert response.attempts == 0

    job = uow.jobs.jobs[response.job_id]
    uow.jobs.jobs[response.job_id] = job.model_copy(
        update={
            "status": PlanStatus.FAILED,
            "error_code": "plan_generation_failed",
            "error_detail": "The re-plan could not be completed.",
            "attempts": 2,
        }
    )
    failed = service.get_job(response.job_id)
    assert failed.status == PlanStatus.FAILED
    assert failed.error_code == "plan_generation_failed"
    assert failed.error_detail == "The re-plan could not be completed."
    assert failed.attempts == 2

    with pytest.raises(UnknownEntity) as missing:
        service.get_job(uuid4())
    assert missing.value.code == "job_not_found"


def test_kpi_no_data_and_computed_rate_metrics() -> None:
    service, uow = _new_service()
    response = service.get_kpis(
        from_utc=BASE_TIME,
        to_utc=BASE_TIME + timedelta(hours=1),
        store_id=STORE_ID,
        plan_version=None,
    )
    assert isinstance(response, KPIResponse)
    assert response.status == "no_data"
    assert response.total_orders == 0
    assert response.delivered_orders == 0
    assert response.late_orders == 0
    assert response.on_time_rate is None
    assert response.avg_lateness_s is None
    assert response.total_distance_m is None
    assert response.distance_per_order_m is None
    assert response.rider_utilization is None
    assert response.freshness_status.value == "missing"
    assert response.generated_at == UTC_NOW

    uow.kpis.window = KPIWindowData(
        orders=(
            KPIOrderRecord(
                order_id=uuid4(),
                store_id=STORE_ID,
                status=OrderStatus.DELIVERED,
                promised_by=BASE_TIME + timedelta(minutes=5),
                updated_at=BASE_TIME + timedelta(minutes=10),
                delivered_at=BASE_TIME + timedelta(minutes=10),
            ),
            KPIOrderRecord(
                order_id=uuid4(),
                store_id=STORE_ID,
                status=OrderStatus.DELIVERED,
                promised_by=BASE_TIME + timedelta(minutes=20),
                updated_at=BASE_TIME + timedelta(minutes=18),
                delivered_at=BASE_TIME + timedelta(minutes=18),
            ),
            KPIOrderRecord(
                order_id=uuid4(),
                store_id=STORE_ID,
                status=OrderStatus.CREATED,
                promised_by=BASE_TIME + timedelta(minutes=30),
                updated_at=BASE_TIME + timedelta(minutes=1),
                delivered_at=None,
            ),
        ),
        assigned_rider_count=1,
        total_rider_count=2,
        current_plan_version=4,
    )
    response = service.get_kpis(
        from_utc=BASE_TIME,
        to_utc=BASE_TIME + timedelta(hours=1),
        store_id=STORE_ID,
        plan_version=None,
    )
    assert response.status == "ok"
    assert response.plan_version == 4
    assert response.total_orders == 3
    assert response.delivered_orders == 2
    assert response.late_orders == 1
    assert response.on_time_rate == pytest.approx(0.5)
    assert response.avg_lateness_s == pytest.approx(150.0)
    assert response.rider_utilization == pytest.approx(0.5)
    assert response.freshness_status.value == "fresh"
    assert uow.kpis.calls[-1]["from_utc"] == BASE_TIME
    assert uow.kpis.calls[-1]["to_utc"] == BASE_TIME + timedelta(hours=1)


def test_kpi_validation_rejects_invalid_ranges_and_versions() -> None:
    service, _ = _new_service()
    with pytest.raises(DomainValidationError):
        service.get_kpis(
            from_utc=BASE_TIME,
            to_utc=BASE_TIME,
            store_id=None,
            plan_version=None,
        )
    with pytest.raises(DomainValidationError):
        service.get_kpis(
            from_utc=BASE_TIME.replace(tzinfo=None),
            to_utc=BASE_TIME + timedelta(hours=1),
            store_id=None,
            plan_version=None,
        )
    with pytest.raises(DomainValidationError):
        service.get_kpis(
            from_utc=BASE_TIME,
            to_utc=BASE_TIME + timedelta(hours=1),
            store_id=None,
            plan_version=0,
        )


def test_dispatch_routes_require_auth_by_default() -> None:
    service, _ = _new_service()
    app = _build_app(service=service)
    with TestClient(app) as client:
        response = client.get("/api/v1/plan/current", params={"store_id": str(STORE_ID)})
        assert response.status_code == 401
        assert response.headers["content-type"].startswith("application/problem+json")
        assert response.json()["code"] == "unauthenticated"

        post = client.post(
            "/api/v1/plan/replan",
            json={"store_id": str(STORE_ID), "trigger": "manual_replan"},
            headers={"Idempotency-Key": "no-auth"},
        )
        assert post.status_code == 401


def test_dispatch_router_current_plan_and_replan_flow() -> None:
    service, uow = _new_service()
    app = _build_app(principal=_principal(), service=service)
    with TestClient(app) as client:
        empty = client.get("/api/v1/plan/current", params={"store_id": str(STORE_ID)})
        assert empty.status_code == 200
        empty_body = empty.json()
        assert empty_body["status"] == "no_plan"
        assert empty_body["plan"] is None
        assert empty_body["server_time"].endswith("Z")

        uow.plans.plan = _plan(status=PlanStatus.DEGRADED)
        current = client.get("/api/v1/plan/current", params={"store_id": str(STORE_ID)})
        assert current.status_code == 200
        body = current.json()
        assert body["status"] == "degraded"
        assert body["plan"]["id"] == str(PLAN_ID)
        assert body["plan"]["version"] == 1
        assert body["plan"]["degraded"] is True
        assert body["plan"]["trigger"] == "manual_replan"
        assert body["plan"]["solver_time_ms"] == 37
        assert body["plan"]["assignments"][0]["order_id"] == str(ORDER_ID)

        missing_key = client.post(
            "/api/v1/plan/replan",
            json={
                "store_id": str(STORE_ID),
                "trigger": "manual_replan",
                "expected_plan_version": 1,
            },
        )
        assert missing_key.status_code == 422
        assert missing_key.headers["content-type"].startswith("application/problem+json")
        missing_problem = missing_key.json()
        assert missing_problem["code"] == "validation_error"
        assert missing_problem["errors"][0]["field"] == "Idempotency-Key"

        stale = client.post(
            "/api/v1/plan/replan",
            json={
                "store_id": str(STORE_ID),
                "trigger": "manual_replan",
                "expected_plan_version": 0,
            },
            headers={"Idempotency-Key": "router-stale"},
        )
        assert stale.status_code == 409
        assert stale.json()["code"] == "stale_plan_version"

        accepted = client.post(
            "/api/v1/plan/replan",
            json={
                "store_id": str(STORE_ID),
                "trigger": "manual_replan",
                "expected_plan_version": 1,
            },
            headers={"Idempotency-Key": "router-key-1"},
        )
        assert accepted.status_code == 202
        accepted_body = accepted.json()
        assert accepted_body["status"] == "queued"
        assert accepted_body["store_id"] == str(STORE_ID)
        assert accepted_body["expected_plan_version"] == 1

        replay = client.post(
            "/api/v1/plan/replan",
            json={
                "store_id": str(STORE_ID),
                "trigger": "manual_replan",
                "expected_plan_version": 1,
            },
            headers={"Idempotency-Key": "router-key-1"},
        )
        assert replay.status_code == 202
        assert replay.json() == accepted_body

        conflict = client.post(
            "/api/v1/plan/replan",
            json={
                "store_id": str(STORE_ID),
                "trigger": "manual_replan",
                "expected_plan_version": 0,
            },
            headers={"Idempotency-Key": "router-key-1"},
        )
        assert conflict.status_code == 409
        assert conflict.json()["code"] == "idempotency_conflict"

        job = client.get(f"/api/v1/jobs/{accepted_body['job_id']}")
        assert job.status_code == 200
        assert job.json()["job_id"] == accepted_body["job_id"]
        assert job.json()["status"] == "queued"

        missing_job = client.get(f"/api/v1/jobs/{uuid4()}")
        assert missing_job.status_code == 404
        assert missing_job.headers["content-type"].startswith("application/problem+json")
        assert missing_job.json()["code"] == "job_not_found"


def test_dispatch_router_maps_roles_and_domain_errors() -> None:
    service, _ = _new_service()
    viewer_app = _build_app(principal=_principal(UserRole.VIEWER), service=service)
    with TestClient(viewer_app) as client:
        forbidden = client.post(
            "/api/v1/plan/replan",
            json={"store_id": str(STORE_ID), "trigger": "manual_replan"},
            headers={"Idempotency-Key": "viewer-key"},
        )
        assert forbidden.status_code == 403
        assert forbidden.headers["content-type"].startswith("application/problem+json")
        assert forbidden.json()["code"] == "forbidden"

        unknown_store = client.post(
            "/api/v1/plan/replan",
            json={"store_id": str(uuid4()), "trigger": "manual_replan"},
            headers={"Idempotency-Key": "unknown-store-key"},
        )
        assert unknown_store.status_code == 403

    dispatcher_app = _build_app(principal=_principal(), service=service)
    with TestClient(dispatcher_app) as client:
        unknown_store = client.post(
            "/api/v1/plan/replan",
            json={"store_id": str(uuid4()), "trigger": "manual_replan"},
            headers={"Idempotency-Key": "unknown-store-key"},
        )
        assert unknown_store.status_code == 422
        assert unknown_store.json()["code"] == "unknown_store"


def test_dispatch_router_kpis_valid_no_data_and_invalid() -> None:
    service, uow = _new_service()
    app = _build_app(principal=_principal(UserRole.VIEWER), service=service)
    params = {
        "from_utc": "2026-12-08T12:00:00Z",
        "to_utc": "2026-12-08T13:00:00Z",
        "store_id": str(STORE_ID),
    }
    with TestClient(app) as client:
        empty = client.get("/api/v1/kpis", params=params)
        assert empty.status_code == 200
        empty_body = empty.json()
        assert empty_body["status"] == "no_data"
        assert empty_body["on_time_rate"] is None
        assert empty_body["avg_lateness_s"] is None
        assert empty_body["freshness_status"] == "missing"
        assert empty_body["total_orders"] == 0

        uow.kpis.window = KPIWindowData(
            orders=(
                KPIOrderRecord(
                    order_id=uuid4(),
                    store_id=STORE_ID,
                    status=OrderStatus.DELIVERED,
                    promised_by=BASE_TIME + timedelta(minutes=20),
                    updated_at=BASE_TIME + timedelta(minutes=15),
                    delivered_at=BASE_TIME + timedelta(minutes=15),
                ),
            ),
            assigned_rider_count=2,
            total_rider_count=4,
            current_plan_version=2,
        )
        ok = client.get("/api/v1/kpis", params=params)
        assert ok.status_code == 200
        ok_body = ok.json()
        assert ok_body["status"] == "ok"
        assert ok_body["plan_version"] == 2
        assert ok_body["delivered_orders"] == 1
        assert ok_body["late_orders"] == 0
        assert ok_body["on_time_rate"] == pytest.approx(1.0)
        assert ok_body["avg_lateness_s"] == pytest.approx(0.0)
        assert ok_body["rider_utilization"] == pytest.approx(0.5)
        assert ok_body["freshness_status"] == "fresh"

        bad_range = client.get(
            "/api/v1/kpis",
            params={**params, "to_utc": "2026-12-08T12:00:00Z"},
        )
        assert bad_range.status_code == 422
        assert bad_range.headers["content-type"].startswith("application/problem+json")
        assert bad_range.json()["code"] == "validation_error"
        assert bad_range.json()["errors"][0]["field"] == "to_utc"

        naive = client.get(
            "/api/v1/kpis",
            params={
                **params,
                "from_utc": "2026-12-08T12:00:00",
            },
        )
        assert naive.status_code == 422
        assert naive.json()["errors"][0]["field"] == "from_utc"

        bad_version = client.get(
            "/api/v1/kpis",
            params={**params, "plan_version": "0"},
        )
        assert bad_version.status_code == 422


def test_dispatch_database_failure_returns_problem_503() -> None:
    clock = FixedClock()
    uow = FakeDispatchUnitOfWork(clock=clock, idempotency=FailingIdempotencyRepository())
    service = DispatchService(unit_of_work_factory=lambda: uow, clock=clock)
    app = _build_app(principal=_principal(), service=service)
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/plan/replan",
            json={"store_id": str(STORE_ID), "trigger": "manual_replan"},
            headers={"Idempotency-Key": "db-failure"},
        )
        assert response.status_code == 503
        assert response.headers["content-type"].startswith("application/problem+json")
        assert response.json()["code"] == "database_unavailable"


def test_replan_response_model_round_trip() -> None:
    response = ReplanAcceptedResponse(
        job_id=uuid4(),
        status=PlanStatus.QUEUED,
        store_id=STORE_ID,
        expected_plan_version=1,
    )
    assert ReplanAcceptedResponse.model_validate(response.model_dump(mode="json")) == response
    no_plan = PlanCurrentResponse(
        status="no_plan",
        server_time=UTC_NOW,
        plan=None,
    )
    assert PlanCurrentResponse.model_validate(no_plan.model_dump(mode="json")) == no_plan
