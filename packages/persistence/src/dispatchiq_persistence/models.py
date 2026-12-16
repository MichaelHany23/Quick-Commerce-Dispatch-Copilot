"""SQLAlchemy mappings for the canonical DispatchIQ persistence schema."""

from __future__ import annotations

from datetime import date, datetime, time
from enum import StrEnum
from typing import Any
from uuid import UUID

from dispatchiq_core.events import AggregateType, EventType
from dispatchiq_core.models import (
    OrderStatus,
    PlanStatus,
    RiderStatus,
    TriggerType,
    VehicleType,
)
from geoalchemy2 import Geometry
from geoalchemy2.elements import WKBElement, WKTElement
from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    MetaData,
    SmallInteger,
    String,
    Time,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

JsonDocument = JSON().with_variant(JSONB(), "postgresql")


def _enum_values(enum_type: type[StrEnum]) -> str:
    return ", ".join(f"'{member.value}'" for member in enum_type)


class Base(DeclarativeBase):
    """Declarative base with database naming conventions for stable migrations."""

    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_name)s",
            "uq": "uq_%(table_name)s_%(column_0_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        }
    )


class SimulationRunRow(Base):
    __tablename__ = "simulation_runs"
    __table_args__ = (
        CheckConstraint("config_version > 0", name="config_version_positive"),
        CheckConstraint("config_hash ~ '^[0-9a-f]{64}$'", name="config_hash_valid"),
        CheckConstraint("content_hash ~ '^[0-9a-f]{64}$'", name="content_hash_valid"),
        CheckConstraint("seed >= 0", name="seed_nonnegative"),
        CheckConstraint("scale IN ('small', 'medium', 'large')", name="scale_valid"),
        CheckConstraint(
            "geography_fixture_sha256 IS NULL OR geography_fixture_sha256 ~ '^[0-9a-f]{64}$'",
            name="geography_fixture_sha256_valid",
        ),
        CheckConstraint("store_count >= 0", name="store_count_nonnegative"),
        CheckConstraint("rider_count >= 0", name="rider_count_nonnegative"),
        CheckConstraint("order_count >= 0", name="order_count_nonnegative"),
        CheckConstraint("event_count >= 0", name="event_count_nonnegative"),
    )

    run_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    config_version: Mapped[int] = mapped_column(Integer, nullable=False)
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    simulation_day: Mapped[date] = mapped_column(Date, nullable=False)
    seed: Mapped[int] = mapped_column(BigInteger, nullable=False)
    scale: Mapped[str] = mapped_column(String(16), nullable=False)
    geography_fixture_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    store_count: Mapped[int] = mapped_column(Integer, nullable=False)
    rider_count: Mapped[int] = mapped_column(Integer, nullable=False)
    order_count: Mapped[int] = mapped_column(Integer, nullable=False)
    event_count: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class StoreRow(Base):
    __tablename__ = "stores"
    __table_args__ = (
        CheckConstraint("prep_time_s >= 0", name="prep_time_nonnegative"),
        Index("ix_stores_location_gist", "location", postgresql_using="gist"),
        Index("ix_stores_simulation_run_id", "simulation_run_id"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    simulation_run_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("simulation_runs.run_id", ondelete="RESTRICT"),
        nullable=True,
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    location: Mapped[WKBElement | WKTElement] = mapped_column(
        Geometry(geometry_type="POINT", srid=4326, spatial_index=False), nullable=False
    )
    opens_at_local: Mapped[time] = mapped_column(Time(timezone=False), nullable=False)
    closes_at_local: Mapped[time] = mapped_column(Time(timezone=False), nullable=False)
    prep_time_s: Mapped[int] = mapped_column(Integer, nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, server_default="Africa/Cairo")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class PlanRow(Base):
    __tablename__ = "plans"
    __table_args__ = (
        UniqueConstraint("store_id", "version", name="uq_plans_store_version"),
        UniqueConstraint("id", "version", name="uq_plans_id_version"),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("solver_time_ms >= 0", name="solver_time_nonnegative"),
        CheckConstraint("input_event_watermark >= 0", name="watermark_nonnegative"),
        CheckConstraint(f"status IN ({_enum_values(PlanStatus)})", name="status_valid"),
        CheckConstraint(f"trigger IN ({_enum_values(TriggerType)})", name="trigger_valid"),
        Index(
            "uq_plans_current_store",
            "store_id",
            unique=True,
            postgresql_where=text("is_current IS TRUE"),
        ),
        Index("ix_plans_store_created", "store_id", text("created_at DESC")),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    store_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("stores.id", ondelete="RESTRICT"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    trigger: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    solver_name: Mapped[str] = mapped_column(String(64), nullable=False)
    solver_time_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    objective_json: Mapped[dict[str, Any] | None] = mapped_column(JsonDocument)
    degraded_reason: Mapped[str | None] = mapped_column(String(64))
    input_event_watermark: Mapped[int] = mapped_column(BigInteger, nullable=False)
    unassigned_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JsonDocument, nullable=False, server_default=text("'[]'::jsonb")
    )
    is_current: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))


class RiderRow(Base):
    __tablename__ = "riders"
    __table_args__ = (
        CheckConstraint("max_orders > 0 AND max_weight_g > 0", name="capacity_positive"),
        CheckConstraint("shift_end > shift_start", name="shift_valid"),
        CheckConstraint(f"status IN ({_enum_values(RiderStatus)})", name="status_valid"),
        CheckConstraint(
            f"vehicle_type IN ({_enum_values(VehicleType)})", name="vehicle_type_valid"
        ),
        Index("ix_riders_store_status", "store_id", "status"),
        Index("ix_riders_current_location_gist", "current_location", postgresql_using="gist"),
        Index("ix_riders_simulation_run_id", "simulation_run_id"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    simulation_run_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("simulation_runs.run_id", ondelete="RESTRICT"),
        nullable=True,
    )
    store_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("stores.id", ondelete="RESTRICT"), nullable=False
    )
    vehicle_type: Mapped[str] = mapped_column(String(24), nullable=False)
    max_orders: Mapped[int] = mapped_column(Integer, nullable=False)
    max_weight_g: Mapped[int] = mapped_column(Integer, nullable=False)
    shift_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    shift_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    current_location: Mapped[WKBElement | WKTElement] = mapped_column(
        Geometry(geometry_type="POINT", srid=4326, spatial_index=False), nullable=False
    )
    active_plan_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("plans.id", ondelete="SET NULL", name="fk_riders_active_plan_id_plans"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class OrderRow(Base):
    __tablename__ = "orders"
    __table_args__ = (
        CheckConstraint("weight_g > 0", name="weight_positive"),
        CheckConstraint("priority > 0", name="priority_positive"),
        CheckConstraint("ready_at >= created_at", name="ready_not_before_created"),
        CheckConstraint("promised_by > created_at", name="promise_after_created"),
        CheckConstraint(f"status IN ({_enum_values(OrderStatus)})", name="status_valid"),
        Index("ix_orders_store_status_created", "store_id", "status", text("created_at DESC")),
        Index(
            "ix_orders_customer_location_gist",
            "customer_location",
            postgresql_using="gist",
        ),
        Index("ix_orders_simulation_run_id", "simulation_run_id"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    simulation_run_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("simulation_runs.run_id", ondelete="RESTRICT"),
        nullable=True,
    )
    store_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("stores.id", ondelete="RESTRICT"), nullable=False
    )
    customer_location: Mapped[WKBElement | WKTElement] = mapped_column(
        Geometry(geometry_type="POINT", srid=4326, spatial_index=False), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ready_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    promised_by: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    items: Mapped[list[dict[str, Any]]] = mapped_column(JsonDocument, nullable=False)
    weight_g: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=OrderStatus.CREATED.value
    )
    priority: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class AssignmentRow(Base):
    __tablename__ = "assignments"
    __table_args__ = (
        ForeignKeyConstraint(
            ["plan_id", "plan_version"],
            ["plans.id", "plans.version"],
            ondelete="CASCADE",
            name="fk_assignments_plan_version",
        ),
        UniqueConstraint("plan_id", "order_id", name="uq_assignments_plan_order"),
        UniqueConstraint(
            "plan_id", "rider_id", "sequence", name="uq_assignments_plan_rider_sequence"
        ),
        CheckConstraint("plan_version >= 1", name="plan_version_positive"),
        CheckConstraint("sequence > 0", name="sequence_positive"),
        CheckConstraint("planned_delivery_at >= planned_pickup_at", name="planned_times_valid"),
        Index("ix_assignments_plan_rider", "plan_id", "rider_id"),
        Index("ix_assignments_order", "order_id"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    plan_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    plan_version: Mapped[int] = mapped_column(Integer, nullable=False)
    order_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("orders.id", ondelete="RESTRICT"), nullable=False
    )
    rider_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("riders.id", ondelete="RESTRICT"), nullable=False
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    planned_pickup_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    planned_delivery_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    explanation_json: Mapped[dict[str, Any]] = mapped_column(JsonDocument, nullable=False)


class EventRow(Base):
    __tablename__ = "events"
    __table_args__ = (
        UniqueConstraint("idempotency_key", "event_type", name="uq_events_idempotency_type"),
        UniqueConstraint(
            "aggregate_type",
            "aggregate_id",
            "aggregate_version",
            name="uq_events_aggregate_version",
        ),
        CheckConstraint(f"event_type IN ({_enum_values(EventType)})", name="event_type_valid"),
        CheckConstraint(
            f"aggregate_type IN ({_enum_values(AggregateType)})", name="aggregate_type_valid"
        ),
        CheckConstraint("schema_version > 0", name="schema_version_positive"),
        CheckConstraint("aggregate_version > 0", name="aggregate_version_positive"),
        Index("ix_events_store_stream", "store_id", "stream_seq"),
        Index("ix_events_occurred_at", "occurred_at"),
        Index("ix_events_simulation_run_id", "simulation_run_id"),
        {
            "comment": "Hot retention: 90 days per ADR-002; "
            "R02 prunes only after archive/snapshot checks."
        },
    )

    stream_seq: Mapped[int] = mapped_column(BigInteger, Identity(), nullable=False, unique=True)
    event_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    simulation_run_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("simulation_runs.run_id", ondelete="RESTRICT"),
        nullable=True,
    )
    schema_version: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    aggregate_type: Mapped[str] = mapped_column(String(24), nullable=False)
    aggregate_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    aggregate_version: Mapped[int] = mapped_column(Integer, nullable=False)
    store_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("stores.id", ondelete="RESTRICT"), nullable=False
    )
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    idempotency_key: Mapped[str] = mapped_column(String(256), nullable=False)
    actor_json: Mapped[dict[str, Any]] = mapped_column(JsonDocument, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JsonDocument, nullable=False)


class JobRow(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        UniqueConstraint("job_type", "idempotency_key", name="uq_jobs_type_idempotency"),
        CheckConstraint(f"status IN ({_enum_values(PlanStatus)})", name="status_valid"),
        CheckConstraint("attempts >= 0", name="attempts_nonnegative"),
        CheckConstraint(
            "expected_plan_version IS NULL OR expected_plan_version >= 0",
            name="expected_plan_version_nonnegative",
        ),
        Index("ix_jobs_status_created", "status", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    job_type: Mapped[str] = mapped_column(String(32), nullable=False)
    store_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("stores.id", ondelete="RESTRICT"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(256), nullable=False)
    expected_plan_version: Mapped[int | None] = mapped_column(Integer)
    result_plan_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("plans.id", ondelete="SET NULL")
    )
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_detail: Mapped[str | None] = mapped_column(String(512))
    lease_owner: Mapped[str | None] = mapped_column(String(128))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class IdempotencyRecordRow(Base):
    __tablename__ = "idempotency_records"
    __table_args__ = (
        UniqueConstraint(
            "principal_id",
            "endpoint",
            "idempotency_key",
            name="uq_idempotency_principal_endpoint_key",
        ),
        Index("ix_idempotency_records_created_at", "created_at"),
        {"comment": "Retention: 7 days; prune expired request deduplication records."},
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    principal_id: Mapped[str] = mapped_column(String(128), nullable=False)
    endpoint: Mapped[str] = mapped_column(String(256), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(256), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    status_code: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    response_json: Mapped[dict[str, Any]] = mapped_column(JsonDocument, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ForecastRow(Base):
    __tablename__ = "forecasts"
    __table_args__ = (
        UniqueConstraint(
            "zone_id",
            "bucket_start",
            "horizon_minutes",
            "model_version",
            name="uq_forecasts_zone_bucket_horizon_model",
        ),
        CheckConstraint("h3_resolution > 0 AND h3_resolution <= 15", name="h3_resolution_valid"),
        CheckConstraint("horizon_minutes > 0", name="horizon_positive"),
        CheckConstraint("yhat >= 0", name="yhat_nonnegative"),
        CheckConstraint("yhat_lower IS NULL OR yhat_lower >= 0", name="yhat_lower_nonnegative"),
        CheckConstraint("yhat_upper IS NULL OR yhat_upper >= 0", name="yhat_upper_nonnegative"),
        CheckConstraint(
            "yhat_lower IS NULL OR yhat_lower <= yhat_upper OR yhat_upper IS NULL",
            name="interval_order_valid",
        ),
        CheckConstraint("yhat_lower IS NULL OR yhat >= yhat_lower", name="yhat_above_lower"),
        CheckConstraint("yhat_upper IS NULL OR yhat <= yhat_upper", name="yhat_below_upper"),
        Index("ix_forecasts_zone_bucket", "zone_id", "bucket_start"),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    store_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("stores.id", ondelete="SET NULL")
    )
    zone_id: Mapped[str] = mapped_column(String(32), nullable=False)
    h3_resolution: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    bucket_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    horizon_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    yhat: Mapped[float] = mapped_column(Float, nullable=False)
    yhat_lower: Mapped[float | None] = mapped_column(Float)
    yhat_upper: Mapped[float | None] = mapped_column(Float)
    model_version: Mapped[str] = mapped_column(String(128), nullable=False)
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ScenarioRow(Base):
    __tablename__ = "scenarios"
    __table_args__ = (
        ForeignKeyConstraint(
            ["base_plan_id", "base_plan_version"],
            ["plans.id", "plans.version"],
            ondelete="RESTRICT",
            name="fk_scenarios_base_plan_version",
        ),
        CheckConstraint("base_plan_version > 0", name="base_plan_version_positive"),
        Index("ix_scenarios_store_created", "store_id", text("created_at DESC")),
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    store_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("stores.id", ondelete="RESTRICT"), nullable=False
    )
    base_plan_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)
    base_plan_version: Mapped[int] = mapped_column(Integer, nullable=False)
    created_by: Mapped[str] = mapped_column(String(128), nullable=False)
    parameters_json: Mapped[dict[str, Any]] = mapped_column(JsonDocument, nullable=False)
    result_json: Mapped[dict[str, Any] | None] = mapped_column(JsonDocument)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class AuditLogRow(Base):
    __tablename__ = "audit_log"
    __table_args__ = (
        Index("ix_audit_log_occurred_at", text("occurred_at DESC")),
        Index("ix_audit_log_store_occurred", "store_id", text("occurred_at DESC")),
        {
            "comment": (
                "Append-only audit records; grant the application role INSERT and SELECT only."
            )
        },
    )

    id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    actor_id: Mapped[str] = mapped_column(String(128), nullable=False)
    actor_role: Mapped[str] = mapped_column(String(24), nullable=False)
    store_id: Mapped[UUID | None] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("stores.id", ondelete="SET NULL")
    )
    action: Mapped[str] = mapped_column(String(128), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_id: Mapped[str] = mapped_column(String(128), nullable=False)
    before_ref: Mapped[dict[str, Any] | None] = mapped_column(JsonDocument)
    after_ref: Mapped[dict[str, Any] | None] = mapped_column(JsonDocument)
    correlation_id: Mapped[str] = mapped_column(String(128), nullable=False)


__all__ = [
    "AssignmentRow",
    "AuditLogRow",
    "Base",
    "EventRow",
    "ForecastRow",
    "IdempotencyRecordRow",
    "JobRow",
    "OrderRow",
    "PlanRow",
    "RiderRow",
    "ScenarioRow",
    "SimulationRunRow",
    "StoreRow",
]
