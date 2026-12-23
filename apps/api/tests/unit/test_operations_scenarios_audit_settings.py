"""Contract tests for T10 riders, order priority, scenarios, audit, and admin settings APIs."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import TracebackType
from uuid import UUID, uuid4

from dispatchiq_api.auth import JWTConfig, issue_access_token
from dispatchiq_api.dependencies import get_admin_settings_service, get_operations_service
from dispatchiq_api.main import create_app
from dispatchiq_api.services.operations import AdminSettingsService, OperationsService
from dispatchiq_api.settings import APISettings
from dispatchiq_core.events import EventEnvelope
from dispatchiq_core.models import (
    Assignment,
    AssignmentExplanation,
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

T0 = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)
JWT_SECRET = "t10-test-signing-secret-at-least-32-chars"
STORE_A = UUID("00000000-0000-4000-8000-0000000000a1")
STORE_B = UUID("00000000-0000-4000-8000-0000000000b2")
RIDER_A = UUID("00000000-0000-4000-8000-0000000001a1")
RIDER_B = UUID("00000000-0000-4000-8000-0000000001b2")
ORDER_A = UUID("00000000-0000-4000-8000-0000000002a1")
PICKED_ORDER_A = UUID("00000000-0000-4000-8000-0000000002a2")


class _FixedClock:
    def now_utc(self) -> datetime:
        return T0


class _InMemoryOpsState:
    def __init__(self) -> None:
        self.riders: dict[UUID, Rider] = {
            RIDER_A: Rider(
                id=RIDER_A,
                store_id=STORE_A,
                vehicle_type=VehicleType.SCOOTER,
                capacity=RiderCapacity(max_orders=4, max_weight_g=8000),
                shift_start=T0 - timedelta(hours=1),
                shift_end=T0 + timedelta(hours=4),
                status=RiderStatus.AVAILABLE,
                current_location=GeoPoint(latitude=30.045, longitude=31.236),
            ),
            RIDER_B: Rider(
                id=RIDER_B,
                store_id=STORE_B,
                vehicle_type=VehicleType.SCOOTER,
                capacity=RiderCapacity(max_orders=4, max_weight_g=8000),
                shift_start=T0 - timedelta(hours=1),
                shift_end=T0 + timedelta(hours=4),
                status=RiderStatus.AVAILABLE,
                current_location=GeoPoint(latitude=30.055, longitude=31.246),
            ),
        }
        self.orders: dict[UUID, Order] = {
            ORDER_A: Order(
                id=ORDER_A,
                store_id=STORE_A,
                customer_location=GeoPoint(latitude=30.047, longitude=31.238),
                created_at=T0 - timedelta(minutes=5),
                ready_at=T0,
                promised_by=T0 + timedelta(minutes=30),
                items=(OrderItem(sku="SKU-1", name="Item", quantity=1, unit_weight_g=1000),),
                weight_g=1000,
                status=OrderStatus.CREATED,
                priority=1,
            ),
            PICKED_ORDER_A: Order(
                id=PICKED_ORDER_A,
                store_id=STORE_A,
                customer_location=GeoPoint(latitude=30.048, longitude=31.239),
                created_at=T0 - timedelta(minutes=10),
                ready_at=T0 - timedelta(minutes=5),
                promised_by=T0 + timedelta(minutes=25),
                items=(OrderItem(sku="SKU-2", name="Heavy", quantity=2, unit_weight_g=2000),),
                weight_g=4000,
                status=OrderStatus.PICKED_UP,
                priority=1,
            ),
        }
        plan_id = uuid4()
        self.plans: dict[UUID, Plan] = {
            STORE_A: Plan(
                id=plan_id,
                store_id=STORE_A,
                version=2,
                created_at=T0 - timedelta(minutes=2),
                trigger=TriggerType.SCHEDULED,
                status=PlanStatus.SUCCEEDED,
                solver_name="ortools_vrptw",
                solver_time_ms=10,
                input_event_watermark=1,
                assignments=(
                    Assignment(
                        plan_id=plan_id,
                        plan_version=2,
                        order_id=PICKED_ORDER_A,
                        rider_id=RIDER_A,
                        sequence=1,
                        planned_pickup_at=T0 - timedelta(minutes=1),
                        planned_delivery_at=T0 + timedelta(minutes=10),
                        explanation=AssignmentExplanation(marginal_cost_s=120, slack_s=900),
                    ),
                ),
            )
        }
        self.events: list[EventEnvelope] = []
        self.events_by_key: dict[str, EventEnvelope] = {}
        self.audit: list[AuditRecord] = []


class _FakeOrdersRepo:
    def __init__(self, state: _InMemoryOpsState) -> None:
        self._state = state

    def get(self, order_id: UUID) -> Order | None:
        return self._state.orders.get(order_id)

    def list_orders(
        self,
        *,
        store_id: UUID | None = None,
        status: OrderStatus | None = None,
        limit: int = 50,
        cursor: str | None = None,
    ) -> tuple[list[Order], str | None]:
        del store_id, status, limit, cursor
        return list(self._state.orders.values()), None

    def upsert(self, order: Order) -> None:
        self._state.orders[order.id] = order


class _FakeRidersRepo:
    def __init__(self, state: _InMemoryOpsState) -> None:
        self._state = state

    def get(self, rider_id: UUID) -> Rider | None:
        return self._state.riders.get(rider_id)

    def list_riders(
        self,
        *,
        store_id: UUID | None = None,
        status: RiderStatus | None = None,
        limit: int = 50,
        cursor: str | None = None,
    ) -> tuple[list[Rider], str | None]:
        del limit, cursor
        items = [
            r
            for r in self._state.riders.values()
            if (store_id is None or r.store_id == store_id)
            and (status is None or r.status == status)
        ]
        return items, None

    def update_status(self, rider_id: UUID, status: RiderStatus) -> Rider:
        updated = self._state.riders[rider_id].model_copy(update={"status": status})
        self._state.riders[rider_id] = updated
        return updated

    def update_capacity(self, rider_id: UUID, capacity: RiderCapacity) -> Rider:
        updated = self._state.riders[rider_id].model_copy(update={"capacity": capacity})
        self._state.riders[rider_id] = updated
        return updated


class _FakePlansRepo:
    def __init__(self, state: _InMemoryOpsState) -> None:
        self._state = state

    def get_current(self, store_id: UUID) -> Plan | None:
        return self._state.plans.get(store_id)


class _FakeEventsRepo:
    def __init__(self, state: _InMemoryOpsState) -> None:
        self._state = state

    def append(self, event: EventEnvelope) -> int:
        self._state.events.append(event)
        self._state.events_by_key[event.idempotency_key] = event
        return len(self._state.events)

    def get_by_idempotency_key(self, idempotency_key: str) -> EventEnvelope | None:
        return self._state.events_by_key.get(idempotency_key)


class _FakeAuditRepo:
    def __init__(self, state: _InMemoryOpsState) -> None:
        self._state = state

    def append(self, record: AuditRecord) -> AuditRecord:
        self._state.audit.append(record)
        return record

    def list_entries(
        self,
        *,
        store_id: UUID | None = None,
        actor_id: str | None = None,
        action: str | None = None,
        limit: int = 50,
    ) -> list[AuditRecord]:
        items = [
            e
            for e in reversed(self._state.audit)
            if (store_id is None or e.store_id == store_id)
            and (actor_id is None or e.actor_id == actor_id)
            and (action is None or e.action == action)
        ]
        return items[:limit]


class _FakeUoW:
    def __init__(self, state: _InMemoryOpsState) -> None:
        self.orders = _FakeOrdersRepo(state)
        self.riders = _FakeRidersRepo(state)
        self.plans = _FakePlansRepo(state)
        self.events = _FakeEventsRepo(state)
        self.audit = _FakeAuditRepo(state)

    def __enter__(self) -> _FakeUoW:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        del exc_type, exc_value, traceback


def _token(
    actor_id: str,
    role: UserRole,
    store_ids: frozenset[UUID] | None = None,
) -> str:
    principal = Principal(
        actor_id=actor_id,
        roles=frozenset({role}),
        store_ids=store_ids,
        expires_at=T0 + timedelta(minutes=15),
    )
    return issue_access_token(
        principal,
        config=JWTConfig(secret=JWT_SECRET),
        now=T0,
    )


def _setup_client() -> tuple[TestClient, _InMemoryOpsState]:
    state = _InMemoryOpsState()
    clock = _FixedClock()
    settings = APISettings(
        app_env="test",
        database_url="postgresql+psycopg://dispatchiq@127.0.0.1:55432/dispatchiq_test",
        jwt_secret=JWT_SECRET,
    )
    app = create_app(settings=settings, clock=clock)
    ops_service = OperationsService(
        unit_of_work_factory=lambda: _FakeUoW(state),  # type: ignore[arg-type,return-value]
        clock=clock,
    )
    admin_settings_service = AdminSettingsService(
        clock=clock,
        audit_recorder=lambda rec: state.audit.append(rec),
    )
    app.dependency_overrides[get_operations_service] = lambda: ops_service
    app.dependency_overrides[get_admin_settings_service] = lambda: admin_settings_service
    return TestClient(app), state


def test_rider_availability_capacity_and_order_priority_rbac_idempotency_and_conflicts() -> None:
    client, state = _setup_client()
    viewer_hdr = {"Authorization": f"Bearer {_token('v1', UserRole.VIEWER)}"}
    disp_a_hdr = {
        "Authorization": f"Bearer {_token('d1', UserRole.DISPATCHER, frozenset({STORE_A}))}"
    }

    # Viewer can list riders; store-scoped dispatcher only sees STORE_A rider.
    assert len(client.get("/api/v1/riders", headers=viewer_hdr).json()["items"]) == 2
    disp_riders = client.get("/api/v1/riders", headers=disp_a_hdr).json()["items"]
    assert [r["id"] for r in disp_riders] == [str(RIDER_A)]

    # Viewer denied operational mutations (403).
    assert (
        client.post(
            f"/api/v1/riders/{RIDER_A}/availability",
            json={"expected_plan_version": 2, "status": "unavailable"},
            headers={**viewer_hdr, "Idempotency-Key": "k-viewer"},
        ).status_code
        == 403
    )

    # Rider cannot be manually set to offline (422).
    assert (
        client.post(
            f"/api/v1/riders/{RIDER_A}/availability",
            json={"expected_plan_version": 2, "status": "offline"},
            headers={**disp_a_hdr, "Idempotency-Key": "k-offline"},
        ).status_code
        == 422
    )

    # Stale expected_plan_version -> 409 stale_plan_version.
    stale_resp = client.post(
        f"/api/v1/riders/{RIDER_A}/availability",
        json={"expected_plan_version": 1, "status": "unavailable"},
        headers={**disp_a_hdr, "Idempotency-Key": "k-stale"},
    )
    assert stale_resp.status_code == 409
    assert stale_resp.json()["code"] == "stale_plan_version"

    # Valid rider availability update -> 200 + event + audit.
    ok_resp = client.post(
        f"/api/v1/riders/{RIDER_A}/availability",
        json={"expected_plan_version": 2, "status": "unavailable", "reason": "flat tire"},
        headers={**disp_a_hdr, "Idempotency-Key": "k-avail-1"},
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json()["status"] == "unavailable"
    assert len(state.events) == 1
    assert len(state.audit) == 1

    # Exact idempotent retry -> 200, no duplicate event/audit; conflicting payload -> 409.
    retry_resp = client.post(
        f"/api/v1/riders/{RIDER_A}/availability",
        json={"expected_plan_version": 2, "status": "unavailable"},
        headers={**disp_a_hdr, "Idempotency-Key": "k-avail-1"},
    )
    assert retry_resp.status_code == 200
    assert len(state.events) == 1
    conflict_resp = client.post(
        f"/api/v1/riders/{RIDER_A}/availability",
        json={"expected_plan_version": 2, "status": "available"},
        headers={**disp_a_hdr, "Idempotency-Key": "k-avail-1"},
    )
    assert conflict_resp.status_code == 409
    assert conflict_resp.json()["code"] == "idempotency_conflict"

    # Capacity cannot drop below active picked-up weight (4000g) -> 409 capacity_exceeded.
    cap_fail = client.patch(
        f"/api/v1/riders/{RIDER_A}/capacity",
        json={"expected_plan_version": 2, "capacity": {"max_orders": 2, "max_weight_g": 3000}},
        headers={**disp_a_hdr, "Idempotency-Key": "k-cap-fail"},
    )
    assert cap_fail.status_code == 409
    assert cap_fail.json()["code"] == "capacity_exceeded"

    # Valid capacity update >= 4000g -> 200 + audit.
    cap_ok = client.patch(
        f"/api/v1/riders/{RIDER_A}/capacity",
        json={"expected_plan_version": 2, "capacity": {"max_orders": 3, "max_weight_g": 6000}},
        headers={**disp_a_hdr, "Idempotency-Key": "k-cap-ok"},
    )
    assert cap_ok.status_code == 200
    assert cap_ok.json()["capacity"] == {"max_orders": 3, "max_weight_g": 6000}

    # Valid order priority update -> 200 + audit.
    prio_ok = client.patch(
        f"/api/v1/orders/{ORDER_A}/priority",
        json={"expected_plan_version": 2, "priority": 5},
        headers={**disp_a_hdr, "Idempotency-Key": "k-prio-ok"},
    )
    assert prio_ok.status_code == 200
    assert prio_ok.json()["priority"] == 5
    assert len(state.audit) == 3


def test_scenarios_are_isolated_and_audit_and_admin_settings_enforce_roles() -> None:
    client, state = _setup_client()
    viewer_hdr = {"Authorization": f"Bearer {_token('v1', UserRole.VIEWER)}"}
    disp_a_hdr = {
        "Authorization": f"Bearer {_token('d1', UserRole.DISPATCHER, frozenset({STORE_A}))}"
    }
    admin_hdr = {"Authorization": f"Bearer {_token('a1', UserRole.ADMIN)}"}

    # Snapshot live state before running isolated scenario.
    riders_before = dict(state.riders)
    orders_before = dict(state.orders)
    events_before = list(state.events)

    run_resp = client.post(
        "/api/v1/scenarios/run",
        json={
            "name": "Peak +20% what-if",
            "store_id": str(STORE_A),
            "base_plan_version": 2,
            "demand_multiplier": 1.2,
            "unavailable_rider_ids": [str(RIDER_A)],
        },
        headers=viewer_hdr,
    )
    assert run_resp.status_code == 202
    scenario = run_resp.json()
    assert scenario["comparison"]["isolated_from_live_state"] is True
    # Live state is 100% untouched.
    assert state.riders == riders_before
    assert state.orders == orders_before
    assert state.events == events_before

    # Scenario can be listed and fetched by ID; missing ID returns 404.
    assert len(client.get("/api/v1/scenarios", headers=viewer_hdr).json()["items"]) == 1
    assert (
        client.get(f"/api/v1/scenarios/{scenario['scenario_id']}", headers=viewer_hdr).status_code
        == 200
    )
    assert client.get(f"/api/v1/scenarios/{uuid4()}", headers=viewer_hdr).status_code == 404

    # Audit log: viewer denied (403), dispatcher sees STORE_A only, admin sees all.
    state.audit.append(
        AuditRecord(
            id=uuid4(),
            occurred_at=T0,
            actor_id="d2",
            actor_role="dispatcher",
            store_id=STORE_B,
            action="rider.availability_updated",
            resource_type="rider",
            resource_id=str(RIDER_B),
            correlation_id=str(uuid4()),
        )
    )
    assert client.get("/api/v1/audit", headers=viewer_hdr).status_code == 403
    assert len(client.get("/api/v1/audit", headers=disp_a_hdr).json()["items"]) == 0
    assert len(client.get("/api/v1/audit", headers=admin_hdr).json()["items"]) == 1

    # Admin settings: viewer & dispatcher denied (403), admin updates & audits, invalid rejected.
    assert client.get("/api/v1/admin/settings", headers=viewer_hdr).status_code == 403
    assert client.get("/api/v1/admin/settings", headers=disp_a_hdr).status_code == 403
    assert client.get("/api/v1/admin/settings", headers=admin_hdr).status_code == 200

    bad_patch = client.patch(
        "/api/v1/admin/settings",
        json={"solver_time_limit_ms": 5},
        headers=admin_hdr,
    )
    assert bad_patch.status_code == 422

    ok_patch = client.patch(
        "/api/v1/admin/settings",
        json={"solver_time_limit_ms": 4000, "stability_penalty": 200},
        headers=admin_hdr,
    )
    assert ok_patch.status_code == 200
    body = ok_patch.json()
    assert body["config_version"] == 2
    assert body["solver_time_limit_ms"] == 4000
    assert body["stability_penalty"] == 200
    assert any(a.action == "admin.settings_updated" for a in state.audit)
