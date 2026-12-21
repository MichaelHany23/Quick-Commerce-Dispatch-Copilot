"""Integration tests for GET /api/v1/stream Server-Sent Events endpoint.

Follows the conventions of test_worker_handoff.py: guarded local PostGIS test DB,
module-scoped Alembic migration, unique store ids per test, FK-safe cleanup, and
overridden get_current_principal for authenticated tests.
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from dispatchiq_api.dependencies import get_current_principal
from dispatchiq_api.main import create_app
from dispatchiq_api.routers import stream as stream_module
from dispatchiq_api.settings import APISettings
from dispatchiq_core.events import (
    AggregateType,
    EventEnvelope,
    EventType,
    OrderCreatedPayload,
    PlanApplyConfirmedPayload,
    PlanPublishedPayload,
    PlanReplanRequestedPayload,
    RiderStatusChangedPayload,
    ScenarioCompletedPayload,
)
from dispatchiq_core.models import (
    ActorRef,
    ActorType,
    GeoPoint,
    OrderItem,
    PlanStatus,
    Principal,
    RiderStatus,
    TriggerType,
    UserRole,
)
from dispatchiq_persistence.db import create_database_engine
from dispatchiq_persistence.models import EventRow, StoreRow
from dispatchiq_persistence.repositories.events import SqlAlchemyEventRepository
from fastapi import FastAPI
from fastapi.testclient import TestClient
from geoalchemy2.elements import WKTElement
from sqlalchemy import delete
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
ALEMBIC_CONFIG = REPOSITORY_ROOT / "infra" / "db" / "alembic.ini"
DEFAULT_TEST_DATABASE_URL = "postgresql+psycopg://dispatchiq@127.0.0.1:55432/dispatchiq_test"
UTC_NOW = datetime(2026, 12, 8, 12, 0, 1, tzinfo=UTC)
PRINCIPAL_ACTOR = "integration-sse-dispatcher"


class FixedClock:
    def __init__(self, now: datetime = UTC_NOW) -> None:
        self.now = now

    def now_utc(self) -> datetime:
        return self.now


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
            "SSE integration tests require a local PostgreSQL database "
            "named 'dispatchiq_test'; refusing to run against any other target."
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


def _principal(store_ids: frozenset[UUID] | None = None) -> Principal:
    return Principal(
        actor_id=PRINCIPAL_ACTOR,
        roles=frozenset({UserRole.DISPATCHER}),
        store_ids=store_ids,
        expires_at=datetime(2026, 12, 9, 12, 0, tzinfo=UTC),
    )


def _bind_principal(app: FastAPI, principal: Principal) -> None:
    def _override() -> Principal:
        return principal

    app.dependency_overrides[get_current_principal] = _override


def _insert_store(engine: Engine, store_id: UUID) -> None:
    with Session(engine) as session, session.begin():
        session.add(
            StoreRow(
                id=store_id,
                name="SSE test store",
                location=WKTElement("POINT(31.2357 30.0444)", srid=4326),
                opens_at_local=datetime.strptime("08:00", "%H:%M").time(),
                closes_at_local=datetime.strptime("23:00", "%H:%M").time(),
                prep_time_s=300,
                timezone="Africa/Cairo",
            )
        )


def _aggregate_type_for(event_type: EventType) -> AggregateType:
    if event_type.value.startswith("order."):
        return AggregateType.ORDER
    if event_type.value.startswith("rider."):
        return AggregateType.RIDER
    if event_type == EventType.SCENARIO_COMPLETED:
        return AggregateType.SCENARIO
    return AggregateType.PLAN


def _append_event(
    engine: Engine,
    store_id: UUID,
    event_type: EventType,
    payload: dict[str, Any],
    *,
    received_at: datetime | None = None,
    idempotency_key: str | None = None,
    aggregate_id: UUID | None = None,
    aggregate_version: int = 1,
) -> int:
    now = received_at or datetime.now(UTC)
    envelope = EventEnvelope(
        event_id=uuid4(),
        event_type=event_type,
        aggregate_type=_aggregate_type_for(event_type),
        aggregate_id=aggregate_id or uuid4(),
        aggregate_version=aggregate_version,
        occurred_at=now,
        received_at=now,
        idempotency_key=idempotency_key or f"sse-test-{uuid4().hex}",
        actor=ActorRef(type=ActorType.SYSTEM, id="sse-test"),
        payload=payload,
    )
    session = Session(engine)
    try:
        repo = SqlAlchemyEventRepository(session)
        seq, _inserted = repo.append(envelope)
        session.commit()
        return seq
    finally:
        session.close()


def _cleanup(engine: Engine, store_id: UUID) -> None:
    with Session(engine) as session, session.begin():
        session.execute(delete(EventRow).where(EventRow.store_id == store_id))
        session.execute(delete(StoreRow).where(StoreRow.id == store_id))


def _order_created_payload(order_id: UUID, store_id: UUID, at: datetime) -> dict[str, Any]:
    return OrderCreatedPayload(
        order_id=order_id,
        store_id=store_id,
        customer_location=GeoPoint(latitude=30.05, longitude=31.24),
        created_at=at,
        ready_at=at + timedelta(minutes=5),
        promised_by=at + timedelta(minutes=35),
        items=(OrderItem(sku="SKU-1", name="Synthetic water", quantity=1, unit_weight_g=1500),),
        weight_g=3000,
        priority=1,
    ).model_dump(mode="json")


def _replan_payload(job_id: UUID, store_id: UUID, at: datetime) -> dict[str, Any]:
    return PlanReplanRequestedPayload(
        job_id=job_id,
        store_id=store_id,
        trigger=TriggerType.MANUAL_REPLAN,
        expected_plan_version=1,
    ).model_dump(mode="json")


def _published_payload(plan_id: UUID, store_id: UUID, version: int, at: datetime) -> dict[str, Any]:
    return PlanPublishedPayload(
        plan_id=plan_id,
        store_id=store_id,
        version=version,
        status=PlanStatus.SUCCEEDED,
        solver_name="nearest_available_rider",
        solver_time_ms=100,
    ).model_dump(mode="json")


def _rider_status_payload(rider_id: UUID, store_id: UUID) -> dict[str, Any]:
    return RiderStatusChangedPayload(
        rider_id=rider_id,
        store_id=store_id,
        previous_status=RiderStatus.AVAILABLE,
        new_status=RiderStatus.UNAVAILABLE,
        expected_plan_version=1,
        reason="Synthetic break",
    ).model_dump(mode="json")


def _apply_confirmed_payload(
    job_id: UUID, store_id: UUID, expected_plan_version: int = 2
) -> dict[str, Any]:
    return PlanApplyConfirmedPayload(
        proposal_id=uuid4(),
        job_id=job_id,
        store_id=store_id,
        expected_plan_version=expected_plan_version,
        audit_id=uuid4(),
    ).model_dump(mode="json")


def _scenario_completed_payload(scenario_id: UUID, store_id: UUID) -> dict[str, Any]:
    return ScenarioCompletedPayload(
        scenario_id=scenario_id,
        store_id=store_id,
        base_plan_version=1,
        status=PlanStatus.SUCCEEDED,
    ).model_dump(mode="json")


def _collect_frames(
    client: TestClient,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    headers: dict[str, Any] | None = None,
    max_frames: int,
    max_lines: int = 2000,
) -> list[dict[str, Any]]:
    frames: list[dict[str, Any]] = []
    with client.stream("GET", path, params=params, headers=headers) as response:
        assert response.status_code == 200, response.status_code
        current: dict[str, Any] = {}
        lines_read = 0
        for line in response.iter_lines():
            lines_read += 1
            if lines_read > max_lines:
                break
            if line == "":
                if current:
                    frames.append(current)
                    current = {}
                    if len(frames) >= max_frames:
                        break
                continue
            if line.startswith("id: "):
                current["id"] = line[4:]
            elif line.startswith("event: "):
                current["event"] = line[7:]
            elif line.startswith("data: "):
                current["data"] = json.loads(line[6:])
    return frames


def test_unauthenticated_returns_401(migrated_database_url: str, database_engine: Engine) -> None:
    store_id = uuid4()
    _insert_store(database_engine, store_id)
    try:
        app = create_app(
            settings=APISettings(app_env="test", database_url=migrated_database_url),
            clock=FixedClock(),
        )
        with TestClient(app) as client:
            response = client.get("/api/v1/stream", params={"store_id": str(store_id)})
        assert response.status_code == 401
        assert response.headers["content-type"].startswith("application/problem+json")
        body = response.json()
        assert body["code"] == "unauthenticated"
        assert body["request_id"] == response.headers["X-Request-ID"]
    finally:
        _cleanup(database_engine, store_id)


@pytest.mark.parametrize(
    "cursor",
    ["abc", "0", "-1", "", " 5", "5.0", "+5", "1a"],
)
def test_invalid_cursor_formats_return_410(
    migrated_database_url: str,
    database_engine: Engine,
    cursor: str,
) -> None:
    store_id = uuid4()
    _insert_store(database_engine, store_id)
    try:
        app = create_app(
            settings=APISettings(app_env="test", database_url=migrated_database_url),
            clock=FixedClock(),
        )
        _bind_principal(app, _principal())
        with TestClient(app) as client:
            headers: dict[str, str] = {"Last-Event-ID": cursor}
            response = client.get(
                "/api/v1/stream",
                params={"store_id": str(store_id)},
                headers=headers,
            )
        assert response.status_code == 410, response.text
        assert response.headers["content-type"].startswith("application/problem+json")
        body = response.json()
        assert body["code"] == "sse_cursor_expired"
        assert body["title"] == "Gone"
        assert body["request_id"] == response.headers["X-Request-ID"]
    finally:
        _cleanup(database_engine, store_id)


@pytest.mark.parametrize(
    "cursor",
    [
        pytest.param("9223372036854775807", id="int64-max"),
        pytest.param("9223372036854775808", id="int64-max-plus-one"),
        pytest.param("9223372036854775809", id="int64-overflow-after-seq"),
        pytest.param("99999999999999999999", id="twenty-digits"),
        pytest.param("9" * 4300, id="4300-digits"),
        pytest.param("9" * 4301, id="4301-digits"),
    ],
)
def test_numeric_out_of_range_cursor_returns_410(
    migrated_database_url: str,
    database_engine: Engine,
    cursor: str,
) -> None:
    store_id = uuid4()
    _insert_store(database_engine, store_id)
    try:
        app = create_app(
            settings=APISettings(app_env="test", database_url=migrated_database_url),
            clock=FixedClock(),
        )
        _bind_principal(app, _principal())
        with TestClient(app) as client:
            response = client.get(
                "/api/v1/stream",
                params={"store_id": str(store_id)},
                headers={"Last-Event-ID": cursor},
            )
        assert response.status_code == 410, response.text
        assert response.headers["content-type"].startswith("application/problem+json")
        body = response.json()
        assert body["code"] == "sse_cursor_expired"
        assert body["title"] == "Gone"
        assert body["request_id"] == response.headers["X-Request-ID"]
    finally:
        _cleanup(database_engine, store_id)


def test_unknown_and_out_of_range_cursor_return_410(
    migrated_database_url: str, database_engine: Engine
) -> None:
    store_id = uuid4()
    _insert_store(database_engine, store_id)
    try:
        app = create_app(
            settings=APISettings(app_env="test", database_url=migrated_database_url),
            clock=FixedClock(),
        )
        _bind_principal(app, _principal())
        with TestClient(app) as client:
            unknown = client.get(
                "/api/v1/stream",
                params={"store_id": str(store_id)},
                headers={"Last-Event-ID": "999999"},
            )
            assert unknown.status_code == 410
            assert unknown.json()["code"] == "sse_cursor_expired"

            _append_event(
                database_engine,
                store_id,
                EventType.ORDER_CREATED,
                _order_created_payload(uuid4(), store_id, UTC_NOW),
            )
            latest = client.get(
                "/api/v1/stream",
                params={"store_id": str(store_id)},
                headers={"Last-Event-ID": "999999"},
            )
            assert latest.status_code == 410
            assert latest.json()["code"] == "sse_cursor_expired"
            assert latest.json()["request_id"] == latest.headers["X-Request-ID"]
    finally:
        _cleanup(database_engine, store_id)


def test_expired_cursor_returns_410(migrated_database_url: str, database_engine: Engine) -> None:
    store_id = uuid4()
    _insert_store(database_engine, store_id)
    try:
        clock = FixedClock(UTC_NOW)
        app = create_app(
            settings=APISettings(app_env="test", database_url=migrated_database_url),
            clock=clock,
        )
        _bind_principal(app, _principal())
        with TestClient(app) as client:
            old_received = UTC_NOW - timedelta(hours=25)
            seq = _append_event(
                database_engine,
                store_id,
                EventType.ORDER_CREATED,
                _order_created_payload(uuid4(), store_id, old_received),
                received_at=old_received,
            )

            response = client.get(
                "/api/v1/stream",
                params={"store_id": str(store_id)},
                headers={"Last-Event-ID": str(seq)},
            )
            assert response.status_code == 410, response.text
            assert response.json()["code"] == "sse_cursor_expired"
            assert response.json()["request_id"] == response.headers["X-Request-ID"]
    finally:
        _cleanup(database_engine, store_id)


def test_scoped_store_410_and_restricted_403(
    migrated_database_url: str, database_engine: Engine
) -> None:
    store_a = uuid4()
    store_b = uuid4()
    _insert_store(database_engine, store_a)
    _insert_store(database_engine, store_b)
    try:
        app = create_app(
            settings=APISettings(app_env="test", database_url=migrated_database_url),
            clock=FixedClock(),
        )
        _bind_principal(app, _principal())  # workspace-wide, store_ids=None
        with TestClient(app) as client:
            seq_a = _append_event(
                database_engine,
                store_a,
                EventType.ORDER_CREATED,
                _order_created_payload(uuid4(), store_a, UTC_NOW),
            )
            cross_store = client.get(
                "/api/v1/stream",
                params={"store_id": str(store_b)},
                headers={"Last-Event-ID": str(seq_a)},
            )
            assert cross_store.status_code == 410
            assert cross_store.json()["code"] == "sse_cursor_expired"

        # Restricted principal (only store A) requesting store B -> 403 forbidden.
        restricted_app = create_app(
            settings=APISettings(app_env="test", database_url=migrated_database_url),
            clock=FixedClock(),
        )
        _bind_principal(restricted_app, _principal(store_ids=frozenset({store_a})))
        with TestClient(restricted_app) as restricted_client:
            forbidden = restricted_client.get(
                "/api/v1/stream",
                params={"store_id": str(store_b)},
            )
            assert forbidden.status_code == 403
            assert forbidden.json()["code"] == "forbidden"

        # Restricted principal with no store_id and multiple allowed stores -> 403.
        multi_app = create_app(
            settings=APISettings(app_env="test", database_url=migrated_database_url),
            clock=FixedClock(),
        )
        _bind_principal(multi_app, _principal(store_ids=frozenset({store_a, store_b})))
        with TestClient(multi_app) as multi_client:
            no_scope = multi_client.get("/api/v1/stream")
            assert no_scope.status_code == 403
            assert no_scope.json()["code"] == "forbidden"
    finally:
        _cleanup(database_engine, store_a)
        _cleanup(database_engine, store_b)


def test_stream_response_headers(migrated_database_url: str, database_engine: Engine) -> None:
    store_id = uuid4()
    _insert_store(database_engine, store_id)
    try:
        app = create_app(
            settings=APISettings(app_env="test", database_url=migrated_database_url),
            clock=FixedClock(),
        )
        _bind_principal(app, _principal())
        with TestClient(app) as client:
            seq = _append_event(
                database_engine,
                store_id,
                EventType.ORDER_CREATED,
                _order_created_payload(uuid4(), store_id, UTC_NOW),
                received_at=UTC_NOW,
            )
            with client.stream(
                "GET",
                "/api/v1/stream",
                params={"store_id": str(store_id)},
                headers={"Last-Event-ID": str(seq)},
            ) as response:
                assert response.status_code == 200
                assert response.headers["content-type"].startswith("text/event-stream")
                assert response.headers["cache-control"] == "no-cache"
                assert response.headers["connection"] == "keep-alive"
                assert response.headers["x-accel-buffering"] == "no"
    finally:
        _cleanup(database_engine, store_id)


def test_restricted_single_store_auto_scope_filters_events(
    migrated_database_url: str, database_engine: Engine
) -> None:
    store_a = uuid4()
    store_b = uuid4()
    _insert_store(database_engine, store_a)
    _insert_store(database_engine, store_b)
    try:
        app = create_app(
            settings=APISettings(app_env="test", database_url=migrated_database_url),
            clock=FixedClock(),
        )
        _bind_principal(app, _principal(store_ids=frozenset({store_a})))
        with TestClient(app) as client:
            anchor_seq = _append_event(
                database_engine,
                store_a,
                EventType.ORDER_CREATED,
                _order_created_payload(uuid4(), store_a, UTC_NOW),
                received_at=UTC_NOW,
            )
            other_store_seq = _append_event(
                database_engine,
                store_b,
                EventType.ORDER_CREATED,
                _order_created_payload(uuid4(), store_b, UTC_NOW),
                received_at=UTC_NOW,
            )
            plan_id = uuid4()
            allowed_seq = _append_event(
                database_engine,
                store_a,
                EventType.PLAN_PUBLISHED,
                _published_payload(plan_id, store_a, 2, UTC_NOW),
                received_at=UTC_NOW,
            )

            # No explicit store_id: the principal's single allowed store is used.
            frames = _collect_frames(
                client,
                "/api/v1/stream",
                headers={"Last-Event-ID": str(anchor_seq)},
                max_frames=1,
            )

        assert len(frames) == 1
        assert int(frames[0]["id"]) == allowed_seq
        assert frames[0]["event"] == "plan.published"
        assert frames[0]["data"]["resource_id"] == str(plan_id)
        assert frames[0]["data"]["store_id"] == str(store_a)
        assert int(frames[0]["id"]) != other_store_seq

        zero_store_app = create_app(
            settings=APISettings(app_env="test", database_url=migrated_database_url),
            clock=FixedClock(),
        )
        _bind_principal(zero_store_app, _principal(store_ids=frozenset()))
        with TestClient(zero_store_app) as zero_client:
            forbidden = zero_client.get("/api/v1/stream")
            assert forbidden.status_code == 403
            assert forbidden.json()["code"] == "forbidden"
    finally:
        _cleanup(database_engine, store_a)
        _cleanup(database_engine, store_b)


def test_replay_returns_subsequent_events_in_order(
    migrated_database_url: str, database_engine: Engine
) -> None:
    store_id = uuid4()
    _insert_store(database_engine, store_id)
    try:
        app = create_app(
            settings=APISettings(app_env="test", database_url=migrated_database_url),
            clock=FixedClock(),
        )
        _bind_principal(app, _principal())
        with TestClient(app) as client:
            order_id = uuid4()
            job_id = uuid4()
            plan_id = uuid4()
            base = UTC_NOW
            seq_order = _append_event(
                database_engine,
                store_id,
                EventType.ORDER_CREATED,
                _order_created_payload(order_id, store_id, base),
            )
            seq_replan = _append_event(
                database_engine,
                store_id,
                EventType.PLAN_REPLAN_REQUESTED,
                _replan_payload(job_id, store_id, base + timedelta(seconds=1)),
            )
            seq_published = _append_event(
                database_engine,
                store_id,
                EventType.PLAN_PUBLISHED,
                _published_payload(plan_id, store_id, 1, base + timedelta(seconds=2)),
            )

            frames = _collect_frames(
                client,
                "/api/v1/stream",
                params={"store_id": str(store_id)},
                headers={"Last-Event-ID": str(seq_order)},
                max_frames=2,
            )
        assert len(frames) == 2
        assert [int(f["id"]) for f in frames] == [seq_replan, seq_published]
        assert all(int(f["id"]) != seq_order for f in frames)

        first = frames[0]
        assert first["event"] == "job.updated"
        assert first["data"]["event_type"] == "plan.replan_requested"
        assert first["data"]["resource_id"] == str(job_id)
        assert first["data"]["store_id"] == str(store_id)
        assert first["data"]["job_id"] == str(job_id)

        second = frames[1]
        assert second["event"] == "plan.published"
        assert second["data"]["event_type"] == "plan.published"
        assert second["data"]["resource_id"] == str(plan_id)
        assert second["data"]["store_id"] == str(store_id)
        assert second["data"]["plan_version"] == 1
        assert second["data"]["job_id"] is None
        assert second["data"]["schema_version"] == 1
        assert second["data"]["occurred_at"].endswith("Z")
    finally:
        _cleanup(database_engine, store_id)


def test_replay_maps_rider_confirm_and_skips_scenario(
    migrated_database_url: str, database_engine: Engine
) -> None:
    store_id = uuid4()
    _insert_store(database_engine, store_id)
    try:
        app = create_app(
            settings=APISettings(app_env="test", database_url=migrated_database_url),
            clock=FixedClock(),
        )
        _bind_principal(app, _principal())
        with TestClient(app) as client:
            anchor_seq = _append_event(
                database_engine,
                store_id,
                EventType.ORDER_CREATED,
                _order_created_payload(uuid4(), store_id, UTC_NOW),
                received_at=UTC_NOW,
            )
            scenario_seq = _append_event(
                database_engine,
                store_id,
                EventType.SCENARIO_COMPLETED,
                _scenario_completed_payload(uuid4(), store_id),
                received_at=UTC_NOW,
            )
            rider_id = uuid4()
            rider_seq = _append_event(
                database_engine,
                store_id,
                EventType.RIDER_STATUS_CHANGED,
                _rider_status_payload(rider_id, store_id),
                received_at=UTC_NOW,
            )
            job_id = uuid4()
            confirm_seq = _append_event(
                database_engine,
                store_id,
                EventType.PLAN_APPLY_CONFIRMED,
                _apply_confirmed_payload(job_id, store_id, expected_plan_version=2),
                received_at=UTC_NOW,
            )

            frames = _collect_frames(
                client,
                "/api/v1/stream",
                params={"store_id": str(store_id)},
                headers={"Last-Event-ID": str(anchor_seq)},
                max_frames=2,
            )

        assert len(frames) == 2
        assert [int(f["id"]) for f in frames] == [rider_seq, confirm_seq]
        assert all(int(f["id"]) != scenario_seq for f in frames)

        rider_frame = frames[0]
        assert rider_frame["event"] == "rider.updated"
        assert rider_frame["data"]["event_type"] == "rider.status_changed"
        assert rider_frame["data"]["resource_id"] == str(rider_id)
        assert rider_frame["data"]["store_id"] == str(store_id)
        assert rider_frame["data"]["plan_version"] is None
        assert rider_frame["data"]["job_id"] is None

        confirm_frame = frames[1]
        assert confirm_frame["event"] == "job.updated"
        assert confirm_frame["data"]["event_type"] == "plan.apply_confirmed"
        assert confirm_frame["data"]["resource_id"] == str(job_id)
        assert confirm_frame["data"]["job_id"] == str(job_id)
        assert confirm_frame["data"]["store_id"] == str(store_id)
        assert confirm_frame["data"]["plan_version"] == 2
    finally:
        _cleanup(database_engine, store_id)


def test_reconnect_resumes_without_duplicates(
    migrated_database_url: str, database_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(stream_module, "POLL_INTERVAL_S", 0.05)
    monkeypatch.setattr(stream_module, "HEARTBEAT_INTERVAL_S", 1.0)

    store_id = uuid4()
    _insert_store(database_engine, store_id)
    try:
        app = create_app(
            settings=APISettings(app_env="test", database_url=migrated_database_url),
            clock=FixedClock(),
        )
        _bind_principal(app, _principal())
        with TestClient(app) as client:
            order_id = uuid4()
            seq_one = _append_event(
                database_engine,
                store_id,
                EventType.ORDER_CREATED,
                _order_created_payload(uuid4(), store_id, UTC_NOW),
            )
            seq_two = _append_event(
                database_engine,
                store_id,
                EventType.ORDER_CREATED,
                _order_created_payload(order_id, store_id, UTC_NOW + timedelta(seconds=1)),
            )

            frames = _collect_frames(
                client,
                "/api/v1/stream",
                params={"store_id": str(store_id)},
                headers={"Last-Event-ID": str(seq_one)},
                max_frames=1,
            )
            assert len(frames) == 1
            assert int(frames[0]["id"]) == seq_two
            assert frames[0]["event"] == "order.updated"
            assert frames[0]["data"]["event_type"] == "order.created"
            assert frames[0]["data"]["resource_id"] == str(order_id)
            assert frames[0]["data"]["store_id"] == str(store_id)

            quiet = _collect_frames(
                client,
                "/api/v1/stream",
                params={"store_id": str(store_id)},
                headers={"Last-Event-ID": str(seq_two)},
                max_frames=1,
                max_lines=50,
            )
            # Heartbeats may be emitted (no id line), but no data event is replayed.
            assert all("id" not in f for f in quiet)

            seq_three = _append_event(
                database_engine,
                store_id,
                EventType.PLAN_PUBLISHED,
                _published_payload(uuid4(), store_id, 2, UTC_NOW + timedelta(seconds=2)),
            )
            frames = _collect_frames(
                client,
                "/api/v1/stream",
                params={"store_id": str(store_id)},
                headers={"Last-Event-ID": str(seq_two)},
                max_frames=1,
            )
        assert len(frames) == 1
        assert int(frames[0]["id"]) == seq_three
        assert seq_three > seq_two
        assert frames[0]["event"] == "plan.published"
    finally:
        _cleanup(database_engine, store_id)


def test_live_event_after_plan_change(
    migrated_database_url: str, database_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(stream_module, "POLL_INTERVAL_S", 0.05)
    monkeypatch.setattr(stream_module, "HEARTBEAT_INTERVAL_S", 5.0)

    store_id = uuid4()
    _insert_store(database_engine, store_id)
    thread: threading.Thread | None = None
    thread_errors: list[BaseException] = []
    try:
        app = create_app(
            settings=APISettings(app_env="test", database_url=migrated_database_url),
            clock=FixedClock(),
        )
        _bind_principal(app, _principal())
        plan_id = uuid4()
        anchor_seq = _append_event(
            database_engine,
            store_id,
            EventType.ORDER_CREATED,
            _order_created_payload(uuid4(), store_id, UTC_NOW),
            received_at=UTC_NOW,
        )

        def _publish_later() -> None:
            try:
                time.sleep(0.2)
                _append_event(
                    database_engine,
                    store_id,
                    EventType.PLAN_PUBLISHED,
                    _published_payload(plan_id, store_id, 3, UTC_NOW),
                    received_at=UTC_NOW,
                )
            except BaseException as exc:  # pragma: no cover - surfaced by assertion
                thread_errors.append(exc)

        thread = threading.Thread(target=_publish_later, daemon=True)
        thread.start()

        with TestClient(app) as client:
            frames = _collect_frames(
                client,
                "/api/v1/stream",
                params={"store_id": str(store_id)},
                headers={"Last-Event-ID": str(anchor_seq)},
                max_frames=1,
            )
        thread.join(timeout=10)
        assert not thread.is_alive()
        assert not thread_errors

        assert len(frames) == 1
        assert frames[0]["event"] == "plan.published"
        assert frames[0]["data"]["event_type"] == "plan.published"
        assert int(frames[0]["id"]) > anchor_seq
        assert frames[0]["data"]["plan_version"] == 3
        assert frames[0]["data"]["resource_id"] == str(plan_id)
        assert frames[0]["data"]["store_id"] == str(store_id)
        assert frames[0]["data"]["occurred_at"].endswith("Z")
    finally:
        if thread is not None:
            thread.join(timeout=10)
        _cleanup(database_engine, store_id)


def test_heartbeat_frame_has_no_id(
    migrated_database_url: str, database_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(stream_module, "POLL_INTERVAL_S", 0.05)
    monkeypatch.setattr(stream_module, "HEARTBEAT_INTERVAL_S", 0.2)

    store_id = uuid4()
    _insert_store(database_engine, store_id)
    try:
        app = create_app(
            settings=APISettings(app_env="test", database_url=migrated_database_url),
            clock=FixedClock(),
        )
        _bind_principal(app, _principal())
        with TestClient(app) as client:
            frames = _collect_frames(
                client,
                "/api/v1/stream",
                params={"store_id": str(store_id)},
                max_frames=1,
            )
        assert len(frames) == 1
        assert frames[0]["event"] == "heartbeat"
        assert "id" not in frames[0]
        data = frames[0]["data"]
        assert data["schema_version"] == 1
        assert data["event_type"] == "heartbeat"
        assert data["occurred_at"].endswith("Z")
    finally:
        _cleanup(database_engine, store_id)


def test_stream_does_not_block_other_requests(
    migrated_database_url: str, database_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(stream_module, "POLL_INTERVAL_S", 0.05)
    monkeypatch.setattr(stream_module, "HEARTBEAT_INTERVAL_S", 0.2)

    store_id = uuid4()
    _insert_store(database_engine, store_id)
    try:
        app = create_app(
            settings=APISettings(app_env="test", database_url=migrated_database_url),
            clock=FixedClock(),
        )
        _bind_principal(app, _principal())

        stream_status: dict[str, Any] = {}

        with TestClient(app) as stream_client:
            api_client = TestClient(app)
            with stream_client.stream(
                "GET", "/api/v1/stream", params={"store_id": str(store_id)}
            ) as stream_response:
                assert stream_response.status_code == 200
                stream_status["status"] = stream_response.status_code

                # Confirm the stream is actively emitting before testing concurrency.
                lines = stream_response.iter_lines()
                first_line = next(lines)
                while first_line == "":
                    first_line = next(lines)
                assert first_line == "event: heartbeat"

                # While the SSE stream is open, another API request returns promptly.
                started = time.monotonic()
                api_response = api_client.get(
                    "/api/v1/plan/current", params={"store_id": str(store_id)}
                )
                elapsed = time.monotonic() - started
                assert api_response.status_code == 200
                assert elapsed < 2.0

            # After the stream is closed, API requests still succeed.
            again = api_client.get("/api/v1/plan/current", params={"store_id": str(store_id)})
            assert again.status_code == 200

    finally:
        _cleanup(database_engine, store_id)

    assert stream_status.get("status") == 200
