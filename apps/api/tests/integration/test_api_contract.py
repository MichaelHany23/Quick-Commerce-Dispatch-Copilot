"""Integration contract tests for order ingestion and reads against local PostGIS."""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from dispatchiq_api.dependencies import get_current_principal
from dispatchiq_api.main import create_app
from dispatchiq_api.services.orders import ORDERS_CREATE_ENDPOINT
from dispatchiq_api.settings import APISettings
from dispatchiq_core.models import Principal, UserRole
from dispatchiq_persistence.db import create_database_engine, create_session_factory
from dispatchiq_persistence.models import (
    EventRow,
    IdempotencyRecordRow,
    OrderRow,
    StoreRow,
)
from fastapi import FastAPI
from fastapi.testclient import TestClient
from geoalchemy2.elements import WKTElement
from sqlalchemy import Float, delete, func, select, type_coerce
from sqlalchemy.engine import Engine, make_url

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
ALEMBIC_CONFIG = REPOSITORY_ROOT / "infra" / "db" / "alembic.ini"
DEFAULT_TEST_DATABASE_URL = "postgresql+psycopg://dispatchiq@127.0.0.1:55432/dispatchiq_test"
UTC_NOW = datetime(2026, 12, 8, 12, 0, 1, tzinfo=UTC)
BASE_TIME = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
PRINCIPAL_ACTOR = "integration-dispatcher"


class FixedClock:
    def __init__(self, now: datetime) -> None:
        self._now = now

    def now_utc(self) -> datetime:
        return self._now


@pytest.fixture(scope="module")
def test_database_url() -> str:
    database_url = os.environ.get("TEST_DATABASE_URL", DEFAULT_TEST_DATABASE_URL)
    parsed = make_url(database_url)
    if (
        parsed.drivername not in {"postgresql", "postgresql+psycopg"}
        or parsed.host not in {"localhost", "127.0.0.1", "::1"}
        or parsed.database != "dispatchiq_test"
    ):
        pytest.fail(
            "API integration tests require a local PostgreSQL database named "
            "'dispatchiq_test'; refusing to run against any other target."
        )
    return database_url


@pytest.fixture(scope="module")
def migrated_database_url(test_database_url: str) -> Iterator[str]:
    config = Config(str(ALEMBIC_CONFIG))
    config.attributes["database_url"] = test_database_url
    command.upgrade(config, "head")
    yield test_database_url


@pytest.fixture
def database_engine(migrated_database_url: str) -> Iterator[Engine]:
    engine = create_database_engine(migrated_database_url)
    yield engine
    engine.dispose()


def _wire_time(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _principal() -> Principal:
    return Principal(
        actor_id=PRINCIPAL_ACTOR,
        roles=frozenset({UserRole.DISPATCHER}),
        expires_at=datetime(2026, 12, 9, 12, 0, tzinfo=UTC),
    )


def _bind_principal(app: FastAPI, principal: Principal) -> None:
    def _override_principal() -> Principal:
        return principal

    app.dependency_overrides[get_current_principal] = _override_principal


def _payload(
    *,
    store_id: UUID,
    created_at: datetime = BASE_TIME,
    priority: int = 1,
    order_id: UUID | None = None,
) -> dict[str, object]:
    body: dict[str, object] = {
        "store_id": str(store_id),
        "customer_location": {"type": "Point", "coordinates": [31.24, 30.05]},
        "created_at": _wire_time(created_at),
        "ready_at": _wire_time(created_at + timedelta(minutes=5)),
        "promised_by": _wire_time(created_at + timedelta(minutes=35)),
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
    if order_id is not None:
        body["order_id"] = str(order_id)
    return body


def _insert_store(engine: Engine, store_id: UUID) -> None:
    with create_session_factory(engine)() as session:
        session.add(
            StoreRow(
                id=store_id,
                name="Synthetic integration store",
                location=WKTElement("POINT(31.2357 30.0444)", srid=4326),
                opens_at_local=datetime.strptime("08:00", "%H:%M").time(),
                closes_at_local=datetime.strptime("23:00", "%H:%M").time(),
                prep_time_s=300,
                timezone="Africa/Cairo",
            )
        )
        session.commit()


def _setting(database_url: str) -> APISettings:
    return APISettings(app_env="test", database_url=database_url)


def test_order_ingest_replay_conflict_and_order_reads(
    database_engine: Engine,
    migrated_database_url: str,
) -> None:
    store_id = uuid4()
    _insert_store(database_engine, store_id)
    run_token = uuid4().hex
    key_a = f"integration-{run_token}-key-a"
    key_b = f"integration-{run_token}-key-b"
    key_b_dup = f"integration-{run_token}-key-b-dup"
    app = create_app(
        settings=_setting(migrated_database_url),
        clock=FixedClock(UTC_NOW),
    )
    _bind_principal(app, _principal())
    payload_a = _payload(store_id=store_id, created_at=BASE_TIME, priority=2)
    order_b_id = uuid4()
    payload_b = _payload(
        store_id=store_id,
        created_at=BASE_TIME + timedelta(minutes=10),
        priority=1,
        order_id=order_b_id,
    )

    with TestClient(app) as client:
        first = client.post(
            "/api/v1/orders",
            json=payload_a,
            headers={"Idempotency-Key": key_a},
        )
        assert first.status_code == 201
        first_body = first.json()
        order_a_id = UUID(first_body["id"])
        assert first_body["customer_location"]["coordinates"] == [31.24, 30.05]
        assert first_body["status"] == "created"
        assert first_body["priority"] == 2

        replay = client.post(
            "/api/v1/orders",
            json=payload_a,
            headers={"Idempotency-Key": key_a},
        )
        assert replay.status_code == 201
        assert replay.json() == first_body

        conflict = client.post(
            "/api/v1/orders",
            json=_payload(store_id=store_id, created_at=BASE_TIME, priority=3),
            headers={"Idempotency-Key": key_a},
        )
        assert conflict.status_code == 409
        assert conflict.headers["content-type"].startswith("application/problem+json")
        conflict_body = conflict.json()
        assert conflict_body["code"] == "idempotency_conflict"
        assert UUID(conflict_body["request_id"]) == UUID(conflict.headers["X-Request-ID"])

        created_b = client.post(
            "/api/v1/orders",
            json=payload_b,
            headers={"Idempotency-Key": key_b},
        )
        assert created_b.status_code == 201
        assert created_b.json()["id"] == str(order_b_id)

        duplicate_order = client.post(
            "/api/v1/orders",
            json=_payload(
                store_id=store_id,
                created_at=BASE_TIME + timedelta(minutes=15),
                priority=4,
                order_id=order_b_id,
            ),
            headers={"Idempotency-Key": key_b_dup},
        )
        assert duplicate_order.status_code == 409
        assert duplicate_order.json()["code"] == "order_already_exists"

        page_one = client.get(
            "/api/v1/orders",
            params={"store_id": str(store_id), "limit": "1"},
        )
        assert page_one.status_code == 200
        page_one_body = page_one.json()
        assert [item["id"] for item in page_one_body["items"]] == [str(order_b_id)]
        assert isinstance(page_one_body["next_cursor"], str)

        page_two = client.get(
            "/api/v1/orders",
            params={
                "store_id": str(store_id),
                "limit": "1",
                "cursor": page_one_body["next_cursor"],
            },
        )
        assert page_two.status_code == 200
        page_two_body = page_two.json()
        assert [item["id"] for item in page_two_body["items"]] == [str(order_a_id)]
        assert page_two_body["next_cursor"] is None

        detail = client.get(f"/api/v1/orders/{order_a_id}")
        assert detail.status_code == 200
        detail_body = detail.json()
        assert detail_body["order"]["id"] == str(order_a_id)
        assert detail_body["assignment"] is None
        assert detail_body["late_risk_score"] is None

        missing = client.get(f"/api/v1/orders/{uuid4()}")
        assert missing.status_code == 404
        assert missing.headers["content-type"].startswith("application/problem+json")
        assert missing.json()["code"] == "order_not_found"

        bad_cursor = client.get("/api/v1/orders", params={"cursor": "not-a-valid-cursor"})
        assert bad_cursor.status_code == 422
        assert bad_cursor.headers["content-type"].startswith("application/problem+json")
        bad_cursor_body = bad_cursor.json()
        assert bad_cursor_body["code"] == "validation_error"
        assert bad_cursor_body["errors"][0]["field"] == "cursor"
        assert bad_cursor_body["errors"][0]["code"] == "invalid_cursor"

    with create_session_factory(database_engine)() as session:
        for order_id, expected_priority, expected_created in (
            (order_a_id, 2, BASE_TIME),
            (order_b_id, 1, BASE_TIME + timedelta(minutes=10)),
        ):
            order_row = session.get(OrderRow, order_id)
            assert order_row is not None
            assert order_row.store_id == store_id
            assert order_row.priority == expected_priority
            assert order_row.status == "created"
            assert order_row.weight_g == 3000
            assert order_row.created_at == expected_created
            coordinates = session.execute(
                select(
                    type_coerce(func.ST_X(OrderRow.customer_location), Float),
                    type_coerce(func.ST_Y(OrderRow.customer_location), Float),
                ).where(OrderRow.id == order_id)
            ).one()
            assert coordinates[0] == pytest.approx(31.24)
            assert coordinates[1] == pytest.approx(30.05)

            events = (
                session.execute(
                    select(EventRow)
                    .where(EventRow.aggregate_id == order_id)
                    .order_by(EventRow.stream_seq)
                )
                .scalars()
                .all()
            )
            assert len(events) == 1
            event = events[0]
            assert event.event_type == "order.created"
            assert event.aggregate_type == "order"
            assert event.aggregate_version == 1
            assert event.store_id == store_id
            assert event.actor_json == {"type": "user", "id": PRINCIPAL_ACTOR}
            assert event.payload["order_id"] == str(order_id)
            assert event.payload["priority"] == expected_priority
            assert event.occurred_at == expected_created
            assert event.received_at == UTC_NOW

        records = (
            session.execute(
                select(IdempotencyRecordRow).where(
                    IdempotencyRecordRow.principal_id == PRINCIPAL_ACTOR,
                    IdempotencyRecordRow.endpoint == ORDERS_CREATE_ENDPOINT,
                    IdempotencyRecordRow.idempotency_key.in_([key_a, key_b, key_b_dup]),
                )
            )
            .scalars()
            .all()
        )
        assert len(records) == 2
        by_key = {record.idempotency_key: record for record in records}
        assert by_key[key_a].status_code == 201
        assert by_key[key_a].response_json["id"] == str(order_a_id)
        assert len(by_key[key_a].request_hash) == 64

        duplicate_key_count = session.scalar(
            select(func.count())
            .select_from(IdempotencyRecordRow)
            .where(IdempotencyRecordRow.idempotency_key == key_b_dup)
        )
        assert duplicate_key_count == 0

        session.execute(delete(EventRow).where(EventRow.store_id == store_id))
        session.execute(
            delete(IdempotencyRecordRow).where(
                IdempotencyRecordRow.principal_id == PRINCIPAL_ACTOR,
                IdempotencyRecordRow.endpoint == ORDERS_CREATE_ENDPOINT,
                IdempotencyRecordRow.idempotency_key.in_([key_a, key_b, key_b_dup]),
            )
        )
        session.execute(delete(OrderRow).where(OrderRow.store_id == store_id))
        session.execute(delete(StoreRow).where(StoreRow.id == store_id))
        session.commit()


def test_invalid_requests_return_problem_details_and_persist_nothing(
    database_engine: Engine,
    migrated_database_url: str,
) -> None:
    store_id = uuid4()
    _insert_store(database_engine, store_id)
    run_token = uuid4().hex
    app = create_app(
        settings=_setting(migrated_database_url),
        clock=FixedClock(UTC_NOW),
    )
    _bind_principal(app, _principal())

    invalid_bodies: list[dict[str, object]] = []
    body = _payload(store_id=store_id)
    body["customer_location"] = {"type": "Point", "coordinates": [200.0, 30.0]}
    invalid_bodies.append(body)

    body = _payload(store_id=store_id)
    body["created_at"] = "2026-12-08T12:00:00"
    invalid_bodies.append(body)

    body = _payload(store_id=store_id)
    body["weight_g"] = 0
    invalid_bodies.append(body)

    body = _payload(store_id=store_id)
    body["weight_g"] = 2999
    invalid_bodies.append(body)

    body = _payload(store_id=store_id)
    body["promised_by"] = _wire_time(BASE_TIME + timedelta(minutes=10))
    invalid_bodies.append(body)

    invalid_keys = [
        f"integration-{run_token}-invalid-key-{index}" for index in range(len(invalid_bodies))
    ]
    unknown_store_key = f"integration-{run_token}-unknown-store-key"
    keys = [*invalid_keys, unknown_store_key]
    unknown_store_id = uuid4()

    with TestClient(app) as client:
        for key, invalid_body in zip(invalid_keys, invalid_bodies, strict=True):
            response = client.post(
                "/api/v1/orders",
                json=invalid_body,
                headers={"Idempotency-Key": key},
            )
            assert response.status_code == 422
            assert response.headers["content-type"].startswith("application/problem+json")
            problem = response.json()
            assert problem["code"] == "validation_error"
            assert problem["errors"]
            assert UUID(problem["request_id"]) == UUID(response.headers["X-Request-ID"])

        unknown_store = client.post(
            "/api/v1/orders",
            json=_payload(store_id=unknown_store_id),
            headers={"Idempotency-Key": unknown_store_key},
        )
        assert unknown_store.status_code == 422
        assert unknown_store.headers["content-type"].startswith("application/problem+json")
        unknown_problem = unknown_store.json()
        assert unknown_problem["code"] == "unknown_store"
        assert unknown_problem["status"] == 422

    with create_session_factory(database_engine)() as session:
        order_count = session.scalar(
            select(func.count())
            .select_from(OrderRow)
            .where(OrderRow.store_id.in_([store_id, unknown_store_id]))
        )
        event_count = session.scalar(
            select(func.count())
            .select_from(EventRow)
            .where(EventRow.store_id.in_([store_id, unknown_store_id]))
        )
        idempotency_count = session.scalar(
            select(func.count())
            .select_from(IdempotencyRecordRow)
            .where(
                IdempotencyRecordRow.principal_id == PRINCIPAL_ACTOR,
                IdempotencyRecordRow.idempotency_key.in_(keys),
            )
        )
        assert order_count == 0
        assert event_count == 0
        assert idempotency_count == 0
        session.execute(delete(StoreRow).where(StoreRow.id == store_id))
        session.commit()


def test_database_unavailable_returns_503_problem_details() -> None:
    failing_url = "postgresql+psycopg://dispatchiq@127.0.0.1:1/dispatchiq_test?connect_timeout=1"
    app = create_app(
        settings=_setting(failing_url),
        clock=FixedClock(UTC_NOW),
    )
    _bind_principal(app, _principal())

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/orders",
            json=_payload(store_id=uuid4()),
            headers={"Idempotency-Key": "database-failure-key"},
        )
        list_response = client.get("/api/v1/orders")

    assert response.status_code == 503
    assert response.headers["content-type"].startswith("application/problem+json")
    problem = response.json()
    assert problem["status"] == 503
    assert problem["code"] == "database_unavailable"
    assert UUID(problem["request_id"]) == UUID(response.headers["X-Request-ID"])
    lowered = response.text.lower()
    assert "connection refused" not in lowered
    assert "127.0.0.1" not in response.text
    assert "traceback" not in lowered
    assert list_response.status_code == 503
    assert list_response.json()["code"] == "database_unavailable"


__all__: list[str] = []
