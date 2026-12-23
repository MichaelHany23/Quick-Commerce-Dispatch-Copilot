"""Unit and router contract tests for order ingestion and read endpoints."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime, time
from typing import Any
from uuid import UUID, uuid4

import pytest
from dispatchiq_api.dependencies import (
    get_current_principal,
    get_order_service,
)
from dispatchiq_api.main import create_app
from dispatchiq_api.schemas import (
    OrderCreateRequest,
    OrderResponse,
    build_openapi_spec,
)
from dispatchiq_api.services.orders import (
    ORDERS_CREATE_ENDPOINT,
    OrderAlreadyExists,
    OrderService,
    UnknownStore,
)
from dispatchiq_api.settings import APISettings
from dispatchiq_core.errors import (
    AuthorizationError,
    DomainValidationError,
    IdempotencyConflict,
    UnknownEntity,
)
from dispatchiq_core.events import EventEnvelope, EventType, OrderCreatedPayload
from dispatchiq_core.models import (
    GeoPoint,
    Order,
    OrderStatus,
    Principal,
    Store,
    UserRole,
)
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

STORE_ID = UUID("00000000-0000-4000-8000-000000000001")
UTC_NOW = datetime(2026, 12, 8, 12, 0, 1, tzinfo=UTC)
TEST_DATABASE_URL = "postgresql+psycopg://dispatchiq@127.0.0.1:55432/dispatchiq_test"


class FixedClock:
    def __init__(self, now: datetime) -> None:
        self._now = now

    def now_utc(self) -> datetime:
        return self._now


@dataclass
class FakeIdempotencyRecord:
    request_hash: str
    status_code: int
    response_json: dict[str, Any]


class FakeOrderRepository:
    def __init__(self) -> None:
        self.orders: dict[UUID, Order] = {}
        self.list_requests: list[dict[str, object]] = []
        self.list_result: tuple[list[Order], str | None] = ([], None)

    def get(self, order_id: UUID) -> Order | None:
        return self.orders.get(order_id)

    def list_orders(
        self,
        *,
        store_id: UUID | None = None,
        status: OrderStatus | None = None,
        limit: int = 50,
        cursor: str | None = None,
    ) -> tuple[list[Order], str | None]:
        self.list_requests.append(
            {
                "store_id": store_id,
                "status": status,
                "limit": limit,
                "cursor": cursor,
            }
        )
        return self.list_result

    def upsert(self, order: Order) -> None:
        self.orders[order.id] = order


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


class FakeStoreLookup:
    def __init__(self, stores: dict[UUID, Store]) -> None:
        self._stores = dict(stores)

    def get_store(self, store_id: UUID) -> Store | None:
        return self._stores.get(store_id)


class FakeOrderUnitOfWork:
    def __init__(
        self,
        *,
        stores: dict[UUID, Store] | None = None,
        orders: FakeOrderRepository | None = None,
        events: FakeEventRepository | None = None,
        idempotency: FakeIdempotencyRepository | None = None,
    ) -> None:
        self._orders = orders if orders is not None else FakeOrderRepository()
        self._events = events if events is not None else FakeEventRepository()
        self._idempotency = idempotency if idempotency is not None else FakeIdempotencyRepository()
        self._stores = stores if stores is not None else {}
        self.enter_count = 0
        self.commit_count = 0
        self.rollback_count = 0

    @property
    def orders(self) -> FakeOrderRepository:
        return self._orders

    @property
    def events(self) -> FakeEventRepository:
        return self._events

    @property
    def idempotency(self) -> FakeIdempotencyRepository:
        return self._idempotency

    @property
    def stores(self) -> FakeStoreLookup:
        return FakeStoreLookup(self._stores)

    def __enter__(self) -> FakeOrderUnitOfWork:
        self.enter_count += 1
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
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


def _store(store_id: UUID = STORE_ID) -> Store:
    return Store(
        id=store_id,
        name="Synthetic Test Store",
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


def _payload(*, store_id: UUID = STORE_ID, priority: int = 1) -> dict[str, object]:
    return {
        "store_id": str(store_id),
        "customer_location": {"type": "Point", "coordinates": [31.24, 30.05]},
        "created_at": "2026-12-08T12:00:00Z",
        "ready_at": "2026-12-08T12:05:00Z",
        "promised_by": "2026-12-08T12:35:00Z",
        "items": [
            {
                "sku": "SKU-1",
                "name": "Synthetic water",
                "quantity": 2,
                "unit_weight_g": 1500,
            }
        ],
        "weight_g": 3000,
        "priority": priority,
    }


def _request_model(*, priority: int = 1) -> OrderCreateRequest:
    return OrderCreateRequest.model_validate(_payload(priority=priority))


def _new_service(
    *,
    stores: dict[UUID, Store] | None = None,
    clock_now: datetime = UTC_NOW,
    idempotency: FakeIdempotencyRepository | None = None,
) -> tuple[OrderService, FakeOrderUnitOfWork]:
    uow = FakeOrderUnitOfWork(
        stores={STORE_ID: _store()} if stores is None else stores,
        idempotency=idempotency,
    )
    service = OrderService(
        unit_of_work_factory=lambda: uow,
        clock=FixedClock(clock_now),
    )
    return service, uow


def _build_app(
    *,
    principal: Principal | None = None,
    service: OrderService | None = None,
) -> FastAPI:
    app = create_app(
        settings=APISettings(app_env="test", database_url=TEST_DATABASE_URL),
        clock=FixedClock(UTC_NOW),
    )
    if principal is not None:

        def _override_principal() -> Principal:
            return principal

        app.dependency_overrides[get_current_principal] = _override_principal
    if service is not None:

        def _override_service() -> OrderService:
            return service

        app.dependency_overrides[get_order_service] = _override_service
    return app


def test_ingest_persists_order_event_and_idempotency_record() -> None:
    service, uow = _new_service()
    request = _request_model(priority=2)

    result = service.ingest_order(
        request=request,
        principal=_principal(),
        idempotency_key="key-123",
    )

    assert result.status_code == 201
    assert result.replayed is False
    assert result.order.store_id == STORE_ID
    assert result.order.customer_location.coordinates == (31.24, 30.05)
    assert result.order.priority == 2
    assert result.order.status == OrderStatus.CREATED

    assert len(uow.orders.orders) == 1
    stored_order = uow.orders.orders[result.order.id]
    assert stored_order.id == result.order.id
    assert stored_order.created_at == request.created_at
    assert stored_order.items == tuple(item.to_domain() for item in request.items)

    assert len(uow.events.events) == 1
    event = uow.events.events[0]
    assert event.event_type == EventType.ORDER_CREATED
    assert event.aggregate_id == result.order.id
    assert event.aggregate_version == 1
    assert event.occurred_at == stored_order.created_at
    assert event.received_at == UTC_NOW
    assert event.actor.type.value == "user"
    assert event.actor.id == "dispatcher-1"
    assert event.idempotency_key == ("api:orders.create:dispatcher-1:key-123:order.created")
    payload = OrderCreatedPayload.model_validate(event.payload)
    assert payload.order_id == result.order.id
    assert payload.store_id == STORE_ID
    assert payload.weight_g == 3000
    assert payload.priority == 2

    record = uow.idempotency.records[("dispatcher-1", ORDERS_CREATE_ENDPOINT, "key-123")]
    assert record.status_code == 201
    assert (
        record.request_hash
        == hashlib.sha256(
            json.dumps(
                request.model_dump(mode="json"),
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
            ).encode("utf-8")
        ).hexdigest()
    )
    assert record.response_json == result.order.model_dump(mode="json")
    assert uow.idempotency.add_calls[0]["created_at"] == UTC_NOW
    assert uow.commit_count == 1
    assert uow.rollback_count == 0


def test_replay_same_key_same_body_returns_original_without_new_writes() -> None:
    service, uow = _new_service()
    principal = _principal()
    request = _request_model(priority=2)

    first = service.ingest_order(
        request=request,
        principal=principal,
        idempotency_key="replay-key",
    )
    second = service.ingest_order(
        request=request,
        principal=principal,
        idempotency_key="replay-key",
    )

    assert first.replayed is False
    assert second.replayed is True
    assert second.status_code == 201
    assert second.order == first.order
    assert len(uow.orders.orders) == 1
    assert len(uow.events.events) == 1
    assert len(uow.idempotency.records) == 1
    assert len(uow.idempotency.add_calls) == 1
    assert uow.commit_count == 2
    assert uow.rollback_count == 0


def test_same_key_different_body_raises_idempotency_conflict() -> None:
    service, uow = _new_service()
    principal = _principal()
    service.ingest_order(
        request=_request_model(priority=1),
        principal=principal,
        idempotency_key="conflict-key",
    )

    with pytest.raises(IdempotencyConflict) as exc_info:
        service.ingest_order(
            request=_request_model(priority=2),
            principal=principal,
            idempotency_key="conflict-key",
        )

    assert exc_info.value.code == "idempotency_conflict"
    assert len(uow.orders.orders) == 1
    assert len(uow.events.events) == 1
    assert len(uow.idempotency.records) == 1
    assert len(uow.idempotency.add_calls) == 1
    assert uow.commit_count == 1
    assert uow.rollback_count == 1


def test_new_key_with_duplicate_order_id_raises_order_already_exists() -> None:
    service, uow = _new_service()
    principal = _principal()
    order_id = uuid4()
    first_body = _payload()
    first_body["order_id"] = str(order_id)
    second_body = _payload(priority=2)
    second_body["order_id"] = str(order_id)

    first = service.ingest_order(
        request=OrderCreateRequest.model_validate(first_body),
        principal=principal,
        idempotency_key="first-key",
    )
    assert first.order.id == order_id

    with pytest.raises(OrderAlreadyExists) as exc_info:
        service.ingest_order(
            request=OrderCreateRequest.model_validate(second_body),
            principal=principal,
            idempotency_key="second-key",
        )

    assert exc_info.value.code == "order_already_exists"
    assert len(uow.orders.orders) == 1
    assert len(uow.events.events) == 1
    assert len(uow.idempotency.records) == 1


@pytest.mark.parametrize(
    "overrides",
    [
        {"ready_at": "2026-12-08T11:55:00Z"},
        {"promised_by": "2026-12-08T12:40:00Z", "ready_at": "2026-12-08T12:45:00Z"},
        {"promised_by": "2026-12-08T12:10:00Z", "ready_at": "2026-12-08T12:05:00Z"},
        {"promised_by": "2026-12-08T14:00:00Z"},
        {"weight_g": 2999},
    ],
)
def test_domain_invariant_failures_return_validation_error_without_transaction(
    overrides: dict[str, object],
) -> None:
    service, uow = _new_service()
    body = _payload()
    body.update(overrides)

    with pytest.raises(DomainValidationError) as exc_info:
        service.ingest_order(
            request=OrderCreateRequest.model_validate(body),
            principal=_principal(),
            idempotency_key="invalid-domain-key",
        )

    assert exc_info.value.code == "validation_error"
    errors = exc_info.value.details.get("errors")
    assert isinstance(errors, list)
    assert errors
    assert uow.enter_count == 0
    assert uow.orders.orders == {}
    assert uow.events.events == []


@pytest.mark.parametrize("idempotency_key", [None, "", "x" * 257])
def test_missing_or_invalid_idempotency_key_is_rejected(
    idempotency_key: str | None,
) -> None:
    service, uow = _new_service()

    with pytest.raises(DomainValidationError) as exc_info:
        service.ingest_order(
            request=_request_model(),
            principal=_principal(),
            idempotency_key=idempotency_key,
        )

    assert exc_info.value.code == "validation_error"
    errors = exc_info.value.details.get("errors")
    assert isinstance(errors, list)
    assert errors[0]["field"] == "Idempotency-Key"
    assert uow.enter_count == 0


def test_viewer_forbidden_before_transaction_and_admin_allowed() -> None:
    service, uow = _new_service()

    with pytest.raises(AuthorizationError) as exc_info:
        service.ingest_order(
            request=_request_model(),
            principal=_principal(UserRole.VIEWER),
            idempotency_key="viewer-key",
        )
    assert exc_info.value.code == "forbidden"
    assert uow.enter_count == 0

    admin_result = service.ingest_order(
        request=_request_model(),
        principal=_principal(UserRole.ADMIN),
        idempotency_key="admin-key",
    )
    assert admin_result.status_code == 201
    assert admin_result.replayed is False


def test_unknown_store_raises_unknown_store_without_writes() -> None:
    service, uow = _new_service(stores={})

    with pytest.raises(UnknownStore) as exc_info:
        service.ingest_order(
            request=_request_model(),
            principal=_principal(),
            idempotency_key="unknown-store-key",
        )

    assert exc_info.value.code == "unknown_store"
    assert uow.orders.orders == {}
    assert uow.events.events == []
    assert uow.idempotency.records == {}
    assert uow.rollback_count == 1


def test_long_principal_and_key_produce_bounded_event_idempotency_key() -> None:
    service, uow = _new_service()

    result = service.ingest_order(
        request=_request_model(),
        principal=_principal(actor_id="a" * 128),
        idempotency_key="k" * 256,
    )

    assert result.status_code == 201
    event = uow.events.events[0]
    assert len(event.idempotency_key) <= 256
    assert event.idempotency_key.startswith("api:orders.create:")
    assert event.idempotency_key.endswith(":order.created")


def test_naive_clock_is_rejected_without_transaction() -> None:
    service, uow = _new_service(clock_now=datetime(2026, 12, 8, 12, 0))

    with pytest.raises(ValueError, match="timezone-aware"):
        service.ingest_order(
            request=_request_model(),
            principal=_principal(),
            idempotency_key="naive-clock-key",
        )

    assert uow.enter_count == 0


def test_list_orders_forwards_filters_and_maps_projection() -> None:
    service, uow = _new_service()
    result = service.ingest_order(
        request=_request_model(),
        principal=_principal(),
        idempotency_key="list-key",
    )
    stored_order = uow.orders.orders[result.order.id]
    uow.orders.list_result = ([stored_order], "next-cursor-token")

    response = service.list_orders(
        store_id=STORE_ID,
        status=OrderStatus.CREATED,
        cursor="previous-cursor",
        limit=10,
    )

    assert [item.id for item in response.items] == [stored_order.id]
    assert response.next_cursor == "next-cursor-token"
    assert uow.orders.list_requests == [
        {
            "store_id": STORE_ID,
            "status": OrderStatus.CREATED,
            "limit": 10,
            "cursor": "previous-cursor",
        }
    ]
    with pytest.raises(DomainValidationError):
        service.list_orders(limit=0)
    with pytest.raises(DomainValidationError):
        service.list_orders(limit=201)


def test_get_order_detail_returns_explicit_nulls_and_missing_error() -> None:
    service, uow = _new_service()
    result = service.ingest_order(
        request=_request_model(),
        principal=_principal(),
        idempotency_key="detail-key",
    )

    detail = service.get_order(result.order.id)
    assert detail.order == result.order
    assert detail.assignment is None
    assert detail.late_risk_score is None

    missing_id = uuid4()
    with pytest.raises(UnknownEntity) as exc_info:
        service.get_order(missing_id)
    assert exc_info.value.code == "order_not_found"


def test_router_post_list_detail_and_openapi_contract() -> None:
    service, uow = _new_service()
    app = _build_app(principal=_principal(), service=service)

    with TestClient(app) as client:
        created = client.post(
            "/api/v1/orders",
            json=_payload(priority=2),
            headers={"Idempotency-Key": "router-key"},
        )
        assert created.status_code == 201
        assert created.headers["content-type"].startswith("application/json")
        assert UUID(created.headers["X-Request-ID"])
        body = created.json()
        order_id = UUID(body["id"])
        assert body["store_id"] == str(STORE_ID)
        assert body["customer_location"] == {"type": "Point", "coordinates": [31.24, 30.05]}
        assert body["status"] == "created"
        assert body["priority"] == 2

        stored_order = uow.orders.orders[order_id]
        uow.orders.list_result = ([stored_order], "next-cursor-token")
        listed = client.get(
            "/api/v1/orders",
            params={
                "store_id": str(STORE_ID),
                "status": "created",
                "cursor": "cursor-token",
                "limit": "10",
            },
        )
        assert listed.status_code == 200
        listed_body = listed.json()
        assert [item["id"] for item in listed_body["items"]] == [str(order_id)]
        assert listed_body["next_cursor"] == "next-cursor-token"
        assert uow.orders.list_requests[-1] == {
            "store_id": STORE_ID,
            "status": OrderStatus.CREATED,
            "limit": 10,
            "cursor": "cursor-token",
        }

        detail = client.get(f"/api/v1/orders/{order_id}")
        assert detail.status_code == 200
        detail_body = detail.json()
        assert detail_body["order"]["id"] == str(order_id)
        assert detail_body["assignment"] is None
        assert detail_body["late_risk_score"] is None

        missing = client.get(f"/api/v1/orders/{uuid4()}")
        assert missing.status_code == 404
        assert missing.headers["content-type"].startswith("application/problem+json")
        missing_body = missing.json()
        assert missing_body["code"] == "order_not_found"
        assert UUID(missing_body["request_id"]) == UUID(missing.headers["X-Request-ID"])

        bad_limit = client.get("/api/v1/orders", params={"limit": "0"})
        assert bad_limit.status_code == 422
        assert bad_limit.json()["code"] == "validation_error"
        bad_status = client.get("/api/v1/orders", params={"status": "unknown-status"})
        assert bad_status.status_code == 422
        assert bad_status.json()["code"] == "validation_error"

        openapi_response = client.get("/openapi.json")
        assert openapi_response.status_code == 200
        assert openapi_response.json() == build_openapi_spec()

    api_routes: list[APIRoute] = []
    for route in app.routes:
        candidates: list[object] = [route]
        included_router = getattr(route, "original_router", None)
        if included_router is not None:
            candidates = list(included_router.routes)
        for candidate in candidates:
            if isinstance(candidate, APIRoute) and candidate.path.startswith("/api/v1/orders"):
                api_routes.append(candidate)
    implemented = {
        (route.path, method)
        for route in api_routes
        for method in (route.methods or set())
        if method not in {"HEAD", "OPTIONS"}
    }
    assert implemented == {
        ("/api/v1/orders", "POST"),
        ("/api/v1/orders", "GET"),
        ("/api/v1/orders/{order_id}", "GET"),
        ("/api/v1/orders/{order_id}/priority", "PATCH"),
    }
    spec = build_openapi_spec()
    for route in api_routes:
        for method in route.methods or set():
            if method in {"HEAD", "OPTIONS"}:
                continue
            operation = spec["paths"][route.path][method.lower()]
            assert operation["operationId"] == route.operation_id
            assert route.response_model is not None
            status_key = "201" if method == "POST" else "200"
            schema_ref = operation["responses"][status_key]["content"]["application/json"][
                "schema"
            ]["$ref"]
            assert schema_ref == f"#/components/schemas/{route.response_model.__name__}"


def test_router_replay_and_conflicting_payload_problem_details() -> None:
    service, uow = _new_service()
    app = _build_app(principal=_principal(), service=service)
    payload = _payload(priority=2)

    with TestClient(app) as client:
        first = client.post(
            "/api/v1/orders",
            json=payload,
            headers={"Idempotency-Key": "router-replay-key"},
        )
        replay = client.post(
            "/api/v1/orders",
            json=payload,
            headers={"Idempotency-Key": "router-replay-key"},
        )
        assert first.status_code == 201
        assert replay.status_code == 201
        assert replay.json() == first.json()

        conflict = client.post(
            "/api/v1/orders",
            json=_payload(priority=3),
            headers={"Idempotency-Key": "router-replay-key"},
        )
        assert conflict.status_code == 409
        assert conflict.headers["content-type"].startswith("application/problem+json")
        conflict_body = conflict.json()
        assert conflict_body["status"] == 409
        assert conflict_body["code"] == "idempotency_conflict"
        assert isinstance(conflict_body["request_id"], str)
        assert UUID(conflict_body["request_id"]) == UUID(conflict.headers["X-Request-ID"])
        assert "Traceback" not in conflict.text

    assert len(uow.orders.orders) == 1
    assert len(uow.events.events) == 1
    assert len(uow.idempotency.records) == 1


@pytest.mark.parametrize(
    "overrides",
    [
        {"customer_location": {"type": "Point", "coordinates": [200.0, 30.0]}},
        {"created_at": "2026-12-08T12:00:00"},
        {"weight_g": 0},
        {"weight_g": 2999},
        {"promised_by": "2026-12-08T12:10:00Z"},
    ],
)
def test_router_validation_errors_for_geometry_time_weight_and_promise(
    overrides: dict[str, object],
) -> None:
    service, uow = _new_service()
    app = _build_app(principal=_principal(), service=service)
    body = _payload()
    body.update(overrides)

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/orders",
            json=body,
            headers={"Idempotency-Key": "invalid-router-key"},
        )

    assert response.status_code == 422
    assert response.headers["content-type"].startswith("application/problem+json")
    problem = response.json()
    assert problem["status"] == 422
    assert problem["code"] == "validation_error"
    assert problem["errors"]
    assert UUID(problem["request_id"]) == UUID(response.headers["X-Request-ID"])
    assert uow.orders.orders == {}
    assert uow.events.events == []
    assert uow.idempotency.records == {}


def test_router_malformed_json_missing_key_unauthenticated_and_viewer() -> None:
    service, uow = _new_service()
    app = _build_app(principal=_principal(), service=service)

    with TestClient(app) as client:
        malformed = client.post(
            "/api/v1/orders",
            content='{"store_id": ',
            headers={
                "Content-Type": "application/json",
                "Idempotency-Key": "malformed-key",
            },
        )
        assert malformed.status_code == 400
        assert malformed.headers["content-type"].startswith("application/problem+json")
        assert malformed.json()["code"] == "malformed_request"

        missing_key = client.post("/api/v1/orders", json=_payload())
        assert missing_key.status_code == 422
        assert missing_key.headers["content-type"].startswith("application/problem+json")
        missing_body = missing_key.json()
        assert missing_body["code"] == "validation_error"
        assert missing_body["errors"][0]["field"] == "Idempotency-Key"
        assert missing_body["errors"][0]["code"] == "missing"

        too_long_key = client.post(
            "/api/v1/orders",
            json=_payload(),
            headers={"Idempotency-Key": "x" * 257},
        )
        assert too_long_key.status_code == 422
        assert too_long_key.json()["errors"][0]["field"] == "Idempotency-Key"

    assert uow.enter_count == 0

    viewer_app = _build_app(principal=_principal(UserRole.VIEWER), service=service)
    with TestClient(viewer_app) as client:
        forbidden = client.post(
            "/api/v1/orders",
            json=_payload(),
            headers={"Idempotency-Key": "forbidden-key"},
        )
    assert forbidden.status_code == 403
    assert forbidden.headers["content-type"].startswith("application/problem+json")
    assert forbidden.json()["code"] == "forbidden"
    assert uow.enter_count == 0

    unauthenticated_app = _build_app(service=service)
    with TestClient(unauthenticated_app) as client:
        unauthenticated = client.post(
            "/api/v1/orders",
            json=_payload(),
            headers={"Idempotency-Key": "unauthenticated-key"},
        )
    assert unauthenticated.status_code == 401
    assert unauthenticated.headers["content-type"].startswith("application/problem+json")
    assert unauthenticated.json()["code"] == "unauthenticated"


def test_router_unknown_store_returns_unknown_store_problem() -> None:
    service, uow = _new_service(stores={})
    app = _build_app(principal=_principal(), service=service)

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/orders",
            json=_payload(),
            headers={"Idempotency-Key": "missing-store-key"},
        )

    assert response.status_code == 422
    assert response.headers["content-type"].startswith("application/problem+json")
    problem = response.json()
    assert problem["code"] == "unknown_store"
    assert problem["status"] == 422
    assert uow.orders.orders == {}
    assert uow.events.events == []


def test_router_database_failure_returns_503_without_leaking_details() -> None:
    uow = FakeOrderUnitOfWork(
        stores={STORE_ID: _store()},
        idempotency=FailingIdempotencyRepository(),
    )
    service = OrderService(
        unit_of_work_factory=lambda: uow,
        clock=FixedClock(UTC_NOW),
    )
    app = _build_app(principal=_principal(), service=service)

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/orders",
            json=_payload(),
            headers={"Idempotency-Key": "database-failure-key"},
        )

    assert response.status_code == 503
    assert response.headers["content-type"].startswith("application/problem+json")
    problem = response.json()
    assert problem["status"] == 503
    assert problem["code"] == "database_unavailable"
    assert UUID(problem["request_id"]) == UUID(response.headers["X-Request-ID"])
    assert "connection refused" not in response.text.lower()
    assert "OperationalError" not in response.text
    assert "SELECT" not in response.text
    assert uow.rollback_count == 1
    assert uow.orders.orders == {}
    assert uow.events.events == []


def test_router_validates_order_response_round_trip() -> None:
    service, _ = _new_service()
    app = _build_app(principal=_principal(), service=service)
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/orders",
            json=_payload(),
            headers={"Idempotency-Key": "round-trip-key"},
        )
    assert response.status_code == 201
    parsed = OrderResponse.model_validate(response.json())
    assert parsed.customer_location.coordinates == (31.24, 30.05)
    assert parsed.status == OrderStatus.CREATED


__all__ = []
