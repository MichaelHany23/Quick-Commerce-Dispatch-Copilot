"""Create the initial DispatchIQ Postgres/PostGIS schema.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-09
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from geoalchemy2 import Geometry
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS postgis")

    op.create_table(
        "stores",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column(
            "location",
            Geometry(geometry_type="POINT", srid=4326, spatial_index=False),
            nullable=False,
        ),
        sa.Column("opens_at_local", sa.Time(timezone=False), nullable=False),
        sa.Column("closes_at_local", sa.Time(timezone=False), nullable=False),
        sa.Column("prep_time_s", sa.Integer(), nullable=False),
        sa.Column(
            "timezone",
            sa.String(length=64),
            server_default="Africa/Cairo",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint("prep_time_s >= 0", name="ck_stores_prep_time_nonnegative"),
        sa.PrimaryKeyConstraint("id", name="pk_stores"),
    )
    op.create_index(
        "ix_stores_location_gist", "stores", ["location"], unique=False, postgresql_using="gist"
    )

    op.create_table(
        "plans",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "store_id",
            postgresql.UUID(as_uuid=True),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("trigger", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("solver_name", sa.String(length=64), nullable=False),
        sa.Column("solver_time_ms", sa.Integer(), nullable=False),
        sa.Column("objective_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("degraded_reason", sa.String(length=64), nullable=True),
        sa.Column("input_event_watermark", sa.BigInteger(), nullable=False),
        sa.Column(
            "unassigned_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("is_current", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.CheckConstraint("version >= 1", name="ck_plans_version_positive"),
        sa.CheckConstraint("solver_time_ms >= 0", name="ck_plans_solver_time_nonnegative"),
        sa.CheckConstraint("input_event_watermark >= 0", name="ck_plans_watermark_nonnegative"),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'degraded', 'failed')",
            name="ck_plans_status_valid",
        ),
        sa.CheckConstraint(
            "trigger IN ('scheduled', 'order_ingested', 'rider_unavailable', "
            "'order_cancelled', 'manual_replan', 'copilot_confirmed', 'simulator')",
            name="ck_plans_trigger_valid",
        ),
        sa.ForeignKeyConstraint(
            ["store_id"], ["stores.id"], name="fk_plans_store_id_stores", ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_plans"),
        sa.UniqueConstraint("id", "version", name="uq_plans_id_version"),
        sa.UniqueConstraint("store_id", "version", name="uq_plans_store_version"),
    )
    op.create_index(
        "uq_plans_current_store",
        "plans",
        ["store_id"],
        unique=True,
        postgresql_where=sa.text("is_current IS TRUE"),
    )
    op.create_index("ix_plans_store_created", "plans", ["store_id", sa.text("created_at DESC")])

    op.create_table(
        "riders",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("store_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("vehicle_type", sa.String(length=24), nullable=False),
        sa.Column("max_orders", sa.Integer(), nullable=False),
        sa.Column("max_weight_g", sa.Integer(), nullable=False),
        sa.Column("shift_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("shift_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column(
            "current_location",
            Geometry(geometry_type="POINT", srid=4326, spatial_index=False),
            nullable=False,
        ),
        sa.Column("active_plan_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "max_orders > 0 AND max_weight_g > 0", name="ck_riders_capacity_positive"
        ),
        sa.CheckConstraint("shift_end > shift_start", name="ck_riders_shift_valid"),
        sa.CheckConstraint(
            "status IN ('available', 'unavailable', 'offline')",
            name="ck_riders_status_valid",
        ),
        sa.CheckConstraint(
            "vehicle_type IN ('scooter', 'motorbike', 'bicycle', 'car')",
            name="ck_riders_vehicle_type_valid",
        ),
        sa.ForeignKeyConstraint(
            ["store_id"], ["stores.id"], name="fk_riders_store_id_stores", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["active_plan_id"],
            ["plans.id"],
            name="fk_riders_active_plan_id_plans",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_riders"),
    )
    op.create_index("ix_riders_store_status", "riders", ["store_id", "status"], unique=False)
    op.create_index(
        "ix_riders_current_location_gist",
        "riders",
        ["current_location"],
        unique=False,
        postgresql_using="gist",
    )

    op.create_table(
        "orders",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("store_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "customer_location",
            Geometry(geometry_type="POINT", srid=4326, spatial_index=False),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ready_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("promised_by", sa.DateTime(timezone=True), nullable=False),
        sa.Column("items", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("weight_g", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=16),
            server_default="created",
            nullable=False,
        ),
        sa.Column("priority", sa.Integer(), server_default="1", nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint("weight_g > 0", name="ck_orders_weight_positive"),
        sa.CheckConstraint("priority > 0", name="ck_orders_priority_positive"),
        sa.CheckConstraint("ready_at >= created_at", name="ck_orders_ready_not_before_created"),
        sa.CheckConstraint("promised_by > created_at", name="ck_orders_promise_after_created"),
        sa.CheckConstraint(
            "status IN ('created', 'accepted', 'picked_up', 'delivered', 'cancelled')",
            name="ck_orders_status_valid",
        ),
        sa.ForeignKeyConstraint(
            ["store_id"], ["stores.id"], name="fk_orders_store_id_stores", ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_orders"),
    )
    op.create_index(
        "ix_orders_store_status_created",
        "orders",
        ["store_id", "status", sa.text("created_at DESC")],
    )
    op.create_index(
        "ix_orders_customer_location_gist",
        "orders",
        ["customer_location"],
        unique=False,
        postgresql_using="gist",
    )

    op.create_table(
        "assignments",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("plan_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("plan_version", sa.Integer(), nullable=False),
        sa.Column("order_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("rider_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("planned_pickup_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("planned_delivery_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("explanation_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.CheckConstraint("plan_version >= 1", name="ck_assignments_plan_version_positive"),
        sa.CheckConstraint("sequence > 0", name="ck_assignments_sequence_positive"),
        sa.CheckConstraint(
            "planned_delivery_at >= planned_pickup_at",
            name="ck_assignments_planned_times_valid",
        ),
        sa.ForeignKeyConstraint(
            ["plan_id", "plan_version"],
            ["plans.id", "plans.version"],
            name="fk_assignments_plan_version",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["order_id"], ["orders.id"], name="fk_assignments_order_id_orders", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["rider_id"], ["riders.id"], name="fk_assignments_rider_id_riders", ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_assignments"),
        sa.UniqueConstraint("plan_id", "order_id", name="uq_assignments_plan_order"),
        sa.UniqueConstraint(
            "plan_id", "rider_id", "sequence", name="uq_assignments_plan_rider_sequence"
        ),
    )
    op.create_index("ix_assignments_plan_rider", "assignments", ["plan_id", "rider_id"])
    op.create_index("ix_assignments_order", "assignments", ["order_id"])

    op.create_table(
        "events",
        sa.Column("stream_seq", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("event_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("schema_version", sa.SmallInteger(), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("aggregate_type", sa.String(length=24), nullable=False),
        sa.Column("aggregate_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("aggregate_version", sa.Integer(), nullable=False),
        sa.Column("store_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("idempotency_key", sa.String(length=256), nullable=False),
        sa.Column("actor_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.CheckConstraint("schema_version > 0", name="ck_events_schema_version_positive"),
        sa.CheckConstraint("aggregate_version > 0", name="ck_events_aggregate_version_positive"),
        sa.CheckConstraint(
            "event_type IN ('order.created', 'order.accepted', 'order.picked_up', "
            "'order.delivered', 'order.cancelled', 'order.priority_changed', "
            "'rider.status_changed', 'rider.capacity_changed', 'plan.replan_requested', "
            "'plan.published', 'plan.apply_confirmed', 'scenario.completed')",
            name="ck_events_event_type_valid",
        ),
        sa.CheckConstraint(
            "aggregate_type IN ('order', 'rider', 'plan', 'scenario')",
            name="ck_events_aggregate_type_valid",
        ),
        sa.ForeignKeyConstraint(
            ["store_id"], ["stores.id"], name="fk_events_store_id_stores", ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("event_id", name="pk_events"),
        sa.UniqueConstraint("stream_seq", name="uq_events_stream_seq"),
        sa.UniqueConstraint("idempotency_key", "event_type", name="uq_events_idempotency_type"),
        sa.UniqueConstraint(
            "aggregate_type",
            "aggregate_id",
            "aggregate_version",
            name="uq_events_aggregate_version",
        ),
    )
    op.create_index("ix_events_store_stream", "events", ["store_id", "stream_seq"])
    op.create_index("ix_events_occurred_at", "events", ["occurred_at"])

    op.create_table(
        "jobs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("job_type", sa.String(length=32), nullable=False),
        sa.Column("store_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("idempotency_key", sa.String(length=256), nullable=False),
        sa.Column("expected_plan_version", sa.Integer(), nullable=True),
        sa.Column("result_plan_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_detail", sa.String(length=512), nullable=True),
        sa.Column("lease_owner", sa.String(length=128), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'degraded', 'failed')",
            name="ck_jobs_status_valid",
        ),
        sa.CheckConstraint("attempts >= 0", name="ck_jobs_attempts_nonnegative"),
        sa.CheckConstraint(
            "expected_plan_version IS NULL OR expected_plan_version >= 0",
            name="ck_jobs_expected_plan_version_nonnegative",
        ),
        sa.ForeignKeyConstraint(
            ["store_id"], ["stores.id"], name="fk_jobs_store_id_stores", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["result_plan_id"],
            ["plans.id"],
            name="fk_jobs_result_plan_id_plans",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_jobs"),
        sa.UniqueConstraint("job_type", "idempotency_key", name="uq_jobs_type_idempotency"),
    )
    op.create_index("ix_jobs_status_created", "jobs", ["status", "created_at"])

    op.create_table(
        "idempotency_records",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("principal_id", sa.String(length=128), nullable=False),
        sa.Column("endpoint", sa.String(length=256), nullable=False),
        sa.Column("idempotency_key", sa.String(length=256), nullable=False),
        sa.Column("request_hash", sa.String(length=128), nullable=False),
        sa.Column("status_code", sa.SmallInteger(), nullable=False),
        sa.Column("response_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_idempotency_records"),
        sa.UniqueConstraint(
            "principal_id",
            "endpoint",
            "idempotency_key",
            name="uq_idempotency_principal_endpoint_key",
        ),
    )
    op.create_index("ix_idempotency_records_created_at", "idempotency_records", ["created_at"])

    op.create_table(
        "forecasts",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("store_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("zone_id", sa.String(length=32), nullable=False),
        sa.Column("h3_resolution", sa.SmallInteger(), nullable=False),
        sa.Column("bucket_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("horizon_minutes", sa.Integer(), nullable=False),
        sa.Column("yhat", sa.Float(), nullable=False),
        sa.Column("yhat_lower", sa.Float(), nullable=True),
        sa.Column("yhat_upper", sa.Float(), nullable=True),
        sa.Column("model_version", sa.String(length=128), nullable=False),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "h3_resolution > 0 AND h3_resolution <= 15",
            name="ck_forecasts_h3_resolution_valid",
        ),
        sa.CheckConstraint("horizon_minutes > 0", name="ck_forecasts_horizon_positive"),
        sa.CheckConstraint("yhat >= 0", name="ck_forecasts_yhat_nonnegative"),
        sa.CheckConstraint(
            "yhat_lower IS NULL OR yhat_lower >= 0",
            name="ck_forecasts_yhat_lower_nonnegative",
        ),
        sa.CheckConstraint(
            "yhat_upper IS NULL OR yhat_upper >= 0",
            name="ck_forecasts_yhat_upper_nonnegative",
        ),
        sa.CheckConstraint(
            "yhat_lower IS NULL OR yhat_lower <= yhat_upper OR yhat_upper IS NULL",
            name="ck_forecasts_interval_order_valid",
        ),
        sa.CheckConstraint(
            "yhat_lower IS NULL OR yhat >= yhat_lower",
            name="ck_forecasts_yhat_above_lower",
        ),
        sa.CheckConstraint(
            "yhat_upper IS NULL OR yhat <= yhat_upper",
            name="ck_forecasts_yhat_below_upper",
        ),
        sa.ForeignKeyConstraint(
            ["store_id"], ["stores.id"], name="fk_forecasts_store_id_stores", ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_forecasts"),
        sa.UniqueConstraint(
            "zone_id",
            "bucket_start",
            "horizon_minutes",
            "model_version",
            name="uq_forecasts_zone_bucket_horizon_model",
        ),
    )
    op.create_index("ix_forecasts_zone_bucket", "forecasts", ["zone_id", "bucket_start"])

    op.create_table(
        "scenarios",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("store_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("base_plan_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("base_plan_version", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.String(length=128), nullable=False),
        sa.Column("parameters_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("result_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint("base_plan_version > 0", name="ck_scenarios_base_plan_version_positive"),
        sa.ForeignKeyConstraint(
            ["store_id"], ["stores.id"], name="fk_scenarios_store_id_stores", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["base_plan_id", "base_plan_version"],
            ["plans.id", "plans.version"],
            name="fk_scenarios_base_plan_version",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_scenarios"),
    )
    op.create_index(
        "ix_scenarios_store_created",
        "scenarios",
        ["store_id", sa.text("created_at DESC")],
    )

    op.create_table(
        "audit_log",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("actor_id", sa.String(length=128), nullable=False),
        sa.Column("actor_role", sa.String(length=24), nullable=False),
        sa.Column("store_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("action", sa.String(length=128), nullable=False),
        sa.Column("resource_type", sa.String(length=64), nullable=False),
        sa.Column("resource_id", sa.String(length=128), nullable=False),
        sa.Column("before_ref", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("after_ref", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("correlation_id", sa.String(length=128), nullable=False),
        sa.ForeignKeyConstraint(
            ["store_id"], ["stores.id"], name="fk_audit_log_store_id_stores", ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_audit_log"),
    )
    op.create_index(
        "ix_audit_log_occurred_at",
        "audit_log",
        [sa.text("occurred_at DESC")],
    )
    op.create_index(
        "ix_audit_log_store_occurred",
        "audit_log",
        ["store_id", sa.text("occurred_at DESC")],
    )

    op.execute(
        "COMMENT ON TABLE events IS "
        "'Hot retention: 90 days per ADR-002; R02 prunes only after archive/snapshot checks.'"
    )
    op.execute(
        "COMMENT ON TABLE idempotency_records IS "
        "'Retention: 7 days; prune expired request deduplication records.'"
    )
    op.execute(
        "COMMENT ON TABLE audit_log IS "
        "'Append-only audit records; grant the application role INSERT and SELECT only.'"
    )


def downgrade() -> None:
    op.drop_index("ix_audit_log_store_occurred", table_name="audit_log")
    op.drop_index("ix_audit_log_occurred_at", table_name="audit_log")
    op.drop_table("audit_log")
    op.drop_index("ix_scenarios_store_created", table_name="scenarios")
    op.drop_table("scenarios")
    op.drop_index("ix_forecasts_zone_bucket", table_name="forecasts")
    op.drop_table("forecasts")
    op.drop_index("ix_idempotency_records_created_at", table_name="idempotency_records")
    op.drop_table("idempotency_records")
    op.drop_index("ix_jobs_status_created", table_name="jobs")
    op.drop_table("jobs")
    op.drop_index("ix_events_occurred_at", table_name="events")
    op.drop_index("ix_events_store_stream", table_name="events")
    op.drop_table("events")
    op.drop_index("ix_assignments_order", table_name="assignments")
    op.drop_index("ix_assignments_plan_rider", table_name="assignments")
    op.drop_table("assignments")
    op.drop_index("ix_orders_customer_location_gist", table_name="orders")
    op.drop_index("ix_orders_store_status_created", table_name="orders")
    op.drop_table("orders")
    op.drop_index("ix_riders_current_location_gist", table_name="riders")
    op.drop_index("ix_riders_store_status", table_name="riders")
    op.drop_table("riders")
    op.drop_index("uq_plans_current_store", table_name="plans")
    op.drop_index("ix_plans_store_created", table_name="plans")
    op.drop_table("plans")
    op.drop_index("ix_stores_location_gist", table_name="stores")
    op.drop_table("stores")
