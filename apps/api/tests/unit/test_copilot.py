"""Unit tests for C04 copilot dry-run preview, confirmation, idempotency, 60s undo, and audit."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import TracebackType
from typing import Any
from uuid import UUID, uuid4

from dispatchiq_api.dependencies import get_copilot_service, get_current_principal
from dispatchiq_api.main import create_app
from dispatchiq_api.services.copilot import (
    PROPOSAL_TTL_SECONDS,
    UNDO_WINDOW_SECONDS,
    CopilotWorkflowService,
)
from dispatchiq_api.settings import APISettings
from dispatchiq_copilot.actions import (
    ActionProposal,
    CopilotProposalOutcome,
    PrioritizeOrderAction,
    ReplanAction,
    RiskLevel,
    SetRiderUnavailableAction,
)
from dispatchiq_copilot.prompts import BuiltPrompt
from dispatchiq_copilot.providers import FallbackMode, ProviderChainResult
from dispatchiq_core.models import (
    GeoPoint,
    Order,
    OrderItem,
    OrderStatus,
    Plan,
    PlanStatus,
    Principal,
    Rider,
    RiderCapacity,
    RiderStatus,
    TriggerType,
    UserRole,
    VehicleType,
)
from dispatchiq_persistence.repositories.audit import AuditRecord
from fastapi.testclient import TestClient

STORE_ID = UUID("11111111-1111-4111-8111-111111111111")
RIDER_ID = UUID("22222222-2222-4222-8222-111111111111")
ORDER_ID = UUID("33333333-3333-4333-8333-111111111111")


class _ManualClock:
    def __init__(self, start: datetime) -> None:
        self._now = start

    def now_utc(self) -> datetime:
        return self._now

    def advance(self, seconds: int) -> None:
        self._now = self._now + timedelta(seconds=seconds)


class _FakeOrdersRepo:
    def __init__(self, orders: dict[UUID, Order]) -> None:
        self.orders = orders
        self.priority_updates = 0

    def get(self, order_id: UUID) -> Order | None:
        return self.orders.get(order_id)

    def list_orders(
        self, *, store_id: UUID | None = None, limit: int = 50, **_: Any
    ) -> tuple[list[Order], None]:
        items = [o for o in self.orders.values() if store_id is None or o.store_id == store_id]
        return items[:limit], None

    def upsert(self, order: Order) -> Order:
        self.priority_updates += 1
        self.orders[order.id] = order
        return order


class _FakeRidersRepo:
    def __init__(self, riders: dict[UUID, Rider]) -> None:
        self.riders = riders
        self.status_updates = 0

    def get(self, rider_id: UUID) -> Rider | None:
        return self.riders.get(rider_id)

    def list_riders(
        self, *, store_id: UUID | None = None, limit: int = 50, **_: Any
    ) -> tuple[list[Rider], None]:
        items = [r for r in self.riders.values() if store_id is None or r.store_id == store_id]
        return items[:limit], None

    def update_status(self, rider_id: UUID, status: RiderStatus) -> Rider:
        self.status_updates += 1
        current = self.riders[rider_id]
        updated = current.model_copy(update={"status": status})
        self.riders[rider_id] = updated
        return updated

    def update_capacity(self, rider_id: UUID, capacity: RiderCapacity) -> Rider:
        current = self.riders[rider_id]
        updated = current.model_copy(update={"capacity": capacity})
        self.riders[rider_id] = updated
        return updated


class _FakePlansRepo:
    def __init__(self, version: int = 5) -> None:
        self.version = version

    def get_current(self, store_id: UUID) -> Plan:
        return Plan(
            id=UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"),
            store_id=store_id,
            version=self.version,
            created_at=datetime(2026, 12, 25, 10, 0, tzinfo=UTC),
            trigger=TriggerType.SCHEDULED,
            status=PlanStatus.SUCCEEDED,
            solver_name="ortools_vrptw",
            solver_time_ms=120,
            input_event_watermark=10,
            assignments=(),
            unassigned_orders=(),
        )


class _FakeAuditRepo:
    def __init__(self) -> None:
        self.records: list[AuditRecord] = []

    def append(self, record: AuditRecord) -> AuditRecord:
        self.records.append(record)
        return record

    def list_entries(self, **_: Any) -> list[AuditRecord]:
        return list(self.records)


class _FakeEventsRepo:
    def append(self, event: Any) -> Any:
        return event

    def get_by_idempotency_key(self, idempotency_key: str) -> None:
        del idempotency_key
        return None


class _FakeUoW:
    def __init__(
        self,
        orders: _FakeOrdersRepo,
        riders: _FakeRidersRepo,
        plans: _FakePlansRepo,
        audit: _FakeAuditRepo,
    ) -> None:
        self.orders = orders
        self.riders = riders
        self.plans = plans
        self.audit = audit
        self.events = _FakeEventsRepo()
        self.jobs = None

    def __enter__(self) -> _FakeUoW:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        del exc_type, exc_value, traceback


class _StubProposer:
    def __init__(
        self,
        outcome: CopilotProposalOutcome | None,
        fallback_mode: FallbackMode = "none",
    ) -> None:
        self._outcome = outcome
        self._fallback_mode = fallback_mode

    def propose(self, prompt: BuiltPrompt, *, timeout_s: float) -> ProviderChainResult:
        del prompt, timeout_s
        return ProviderChainResult(
            outcome=self._outcome,
            fallback_mode=self._fallback_mode,
            provider_name="ollama" if self._outcome is not None else "structured_form_fallback",
            model_name="qwen2.5:7b-instruct-q4_K_M" if self._outcome is not None else None,
            latency_ms=12,
            error_codes=() if self._outcome is not None else ("ollama:provider_unavailable",),
        )


def _make_harness(
    *,
    outcome: CopilotProposalOutcome | None,
    role: UserRole = UserRole.DISPATCHER,
    fallback_mode: FallbackMode = "none",
) -> tuple[
    TestClient, _ManualClock, _FakeOrdersRepo, _FakeRidersRepo, _FakePlansRepo, _FakeAuditRepo
]:
    now = datetime(2026, 12, 25, 10, 0, tzinfo=UTC)
    clock = _ManualClock(now)
    orders_repo = _FakeOrdersRepo(
        {
            ORDER_ID: Order(
                id=ORDER_ID,
                store_id=STORE_ID,
                customer_location=GeoPoint(longitude=31.33, latitude=30.06),
                created_at=now - timedelta(minutes=10),
                ready_at=now - timedelta(minutes=5),
                promised_by=now + timedelta(minutes=25),
                items=(OrderItem(sku="SKU-1", name="Milk", quantity=1, unit_weight_g=1000),),
                weight_g=1000,
                status=OrderStatus.ACCEPTED,
                priority=2,
            )
        }
    )
    riders_repo = _FakeRidersRepo(
        {
            RIDER_ID: Rider(
                id=RIDER_ID,
                store_id=STORE_ID,
                vehicle_type=VehicleType.SCOOTER,
                capacity=RiderCapacity(max_orders=3, max_weight_g=15000),
                shift_start=now - timedelta(hours=2),
                shift_end=now + timedelta(hours=6),
                status=RiderStatus.AVAILABLE,
                current_location=GeoPoint(longitude=31.32, latitude=30.05),
            )
        }
    )
    plans_repo = _FakePlansRepo(version=5)
    audit_repo = _FakeAuditRepo()

    service = CopilotWorkflowService(
        unit_of_work_factory=lambda: _FakeUoW(orders_repo, riders_repo, plans_repo, audit_repo),  # type: ignore[arg-type, return-value]
        clock=clock,
        proposer=_StubProposer(outcome, fallback_mode=fallback_mode),
    )

    principal = Principal(
        actor_id=f"{role.value}-1",
        roles=frozenset({role}),
        store_ids=frozenset({STORE_ID}),
        expires_at=now + timedelta(hours=2),
    )

    app = create_app(
        settings=APISettings(
            app_env="local",
            database_url="postgresql://dispatchiq@127.0.0.1:55432/dispatchiq_test",
        )
    )
    app.dependency_overrides[get_copilot_service] = lambda: service
    app.dependency_overrides[get_current_principal] = lambda: principal
    return TestClient(app), clock, orders_repo, riders_repo, plans_repo, audit_repo


def test_dry_run_confirm_idempotency_audit_and_60s_undo() -> None:
    proposal = ActionProposal(
        actions=(PrioritizeOrderAction(order_id=ORDER_ID, priority=9),),
        risk_level=RiskLevel.MEDIUM,
    )
    client, clock, orders_repo, _, _, audit_repo = _make_harness(outcome=proposal)

    # 1. Dry-run message NEVER mutates live order priority
    msg = client.post(
        "/api/v1/copilot/message",
        json={
            "text": "Make order 33333333 priority 9",
            "locale": "en",
            "store_id": str(STORE_ID),
            "current_plan_version": 5,
        },
    )
    assert msg.status_code == 200
    msg_body = msg.json()
    assert msg_body["status"] == "proposal"
    assert msg_body["requires_confirmation"] is True
    assert msg_body["preview"]["isolated_from_live_state"] is True
    assert orders_repo.orders[ORDER_ID].priority == 2  # untouched
    assert len(audit_repo.records) == 0

    proposal_id = msg_body["proposal_id"]
    idem_key = f"confirm-{uuid4()}"

    # 2. Explicit confirmation applies once and records before/after audit
    confirm = client.post(
        "/api/v1/copilot/confirm",
        headers={"Idempotency-Key": idem_key},
        json={"proposal_id": proposal_id, "expected_plan_version": 5},
    )
    assert confirm.status_code == 200
    confirm_body = confirm.json()
    assert confirm_body["status"] == "confirmed"
    assert confirm_body["undo_supported"] is True
    assert orders_repo.orders[ORDER_ID].priority == 9
    assert orders_repo.priority_updates == 1
    assert len(audit_repo.records) == 1
    assert audit_repo.records[0].action == "copilot.proposal.confirmed"
    assert audit_repo.records[0].before_ref == {
        "items": [{"order_id": str(ORDER_ID), "priority": 2}]
    }
    assert audit_repo.records[0].after_ref == {
        "items": [{"order_id": str(ORDER_ID), "priority": 9}],
        "applied_actions": ["prioritize_order"],
    }

    # 3. Duplicate confirm with same Idempotency-Key does NOT apply twice
    dup = client.post(
        "/api/v1/copilot/confirm",
        headers={"Idempotency-Key": idem_key},
        json={"proposal_id": proposal_id, "expected_plan_version": 5},
    )
    assert dup.status_code == 200
    assert dup.json() == confirm_body
    assert orders_repo.priority_updates == 1

    # 4. Undo within 60 seconds reverts priority back to 2 and records audit entry
    clock.advance(UNDO_WINDOW_SECONDS - 10)
    undo = client.post(
        "/api/v1/copilot/undo",
        headers={"Idempotency-Key": f"undo-{uuid4()}"},
        json={"proposal_id": proposal_id, "expected_plan_version": 5},
    )
    assert undo.status_code == 200
    assert orders_repo.orders[ORDER_ID].priority == 2
    assert len(audit_repo.records) == 2
    assert audit_repo.records[1].action == "copilot.proposal.undone"


def test_stale_plan_conflict_and_expired_proposal_return_409() -> None:
    proposal = ActionProposal(
        actions=(SetRiderUnavailableAction(rider_id=RIDER_ID, duration_minutes=30),),
        risk_level=RiskLevel.MEDIUM,
    )
    client, clock, _, riders_repo, plans_repo, _ = _make_harness(outcome=proposal)

    msg = client.post(
        "/api/v1/copilot/message",
        json={
            "text": "Mark rider unavailable for 30 min",
            "locale": "en",
            "store_id": str(STORE_ID),
            "current_plan_version": 5,
        },
    )
    proposal_id = msg.json()["proposal_id"]

    # Advance live plan version -> confirm must fail with 409 stale_plan_version
    plans_repo.version = 6
    stale = client.post(
        "/api/v1/copilot/confirm",
        headers={"Idempotency-Key": f"stale-{uuid4()}"},
        json={"proposal_id": proposal_id, "expected_plan_version": 5},
    )
    assert stale.status_code == 409
    assert stale.json()["code"] == "stale_plan_version"
    assert riders_repo.status_updates == 0

    # Expire proposal TTL -> 409 proposal_expired
    plans_repo.version = 5
    clock.advance(PROPOSAL_TTL_SECONDS + 5)
    expired = client.post(
        "/api/v1/copilot/confirm",
        headers={"Idempotency-Key": f"exp-{uuid4()}"},
        json={"proposal_id": proposal_id, "expected_plan_version": 5},
    )
    assert expired.status_code == 409
    assert expired.json()["code"] == "proposal_expired"


def test_replan_reports_undo_not_supported_and_viewer_cannot_confirm() -> None:
    replan_proposal = ActionProposal(
        actions=(ReplanAction(store_id=STORE_ID, reason="congestion"),),
        risk_level=RiskLevel.HIGH,
    )
    client, _, _, _, _, _ = _make_harness(outcome=replan_proposal)
    msg = client.post(
        "/api/v1/copilot/message",
        json={
            "text": "Replan store now",
            "locale": "en",
            "store_id": str(STORE_ID),
            "current_plan_version": 5,
        },
    )
    proposal_id = msg.json()["proposal_id"]
    confirm = client.post(
        "/api/v1/copilot/confirm",
        headers={"Idempotency-Key": f"replan-{uuid4()}"},
        json={"proposal_id": proposal_id, "expected_plan_version": 5},
    )
    assert confirm.status_code == 200
    body = confirm.json()
    assert body["undo_supported"] is False
    assert body["undo_limitation_note"] is not None
    assert body["job_id"] is not None

    # Viewer role is denied confirm (403)
    viewer_client, _, _, _, _, _ = _make_harness(outcome=replan_proposal, role=UserRole.VIEWER)
    denied = viewer_client.post(
        "/api/v1/copilot/confirm",
        headers={"Idempotency-Key": f"viewer-{uuid4()}"},
        json={"proposal_id": str(uuid4()), "expected_plan_version": 5},
    )
    assert denied.status_code == 403


def test_offline_model_returns_structured_form_fallback() -> None:
    client, _, _, _, _, audit_repo = _make_harness(outcome=None, fallback_mode="structured_form")
    resp = client.post(
        "/api/v1/copilot/message",
        json={
            "text": "Mark rider unavailable",
            "locale": "en",
            "store_id": str(STORE_ID),
            "current_plan_version": 5,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "fallback_structured_form"
    assert body["proposal_id"] is None
    assert body["requires_confirmation"] is False
    assert body["fallback_mode"] == "structured_form"
    assert len(audit_repo.records) == 0
