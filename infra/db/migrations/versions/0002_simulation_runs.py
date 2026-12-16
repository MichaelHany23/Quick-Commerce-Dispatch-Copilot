"""Add simulation_runs metadata table and nullable simulation_run_id links.

Revision ID: 0002_simulation_runs
Revises: 0001_initial_schema
Create Date: 2026-12-16
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002_simulation_runs"
down_revision: str | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "simulation_runs",
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("config_version", sa.Integer(), nullable=False),
        sa.Column("config_hash", sa.String(length=64), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("simulation_day", sa.Date(), nullable=False),
        sa.Column("seed", sa.BigInteger(), nullable=False),
        sa.Column("scale", sa.String(length=16), nullable=False),
        sa.Column("geography_fixture_sha256", sa.String(length=64), nullable=True),
        sa.Column("store_count", sa.Integer(), nullable=False),
        sa.Column("rider_count", sa.Integer(), nullable=False),
        sa.Column("order_count", sa.Integer(), nullable=False),
        sa.Column("event_count", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "config_version > 0",
            name="config_version_positive",
        ),
        sa.CheckConstraint(
            "config_hash ~ '^[0-9a-f]{64}$'",
            name="config_hash_valid",
        ),
        sa.CheckConstraint(
            "content_hash ~ '^[0-9a-f]{64}$'",
            name="content_hash_valid",
        ),
        sa.CheckConstraint("seed >= 0", name="seed_nonnegative"),
        sa.CheckConstraint(
            "scale IN ('small', 'medium', 'large')",
            name="scale_valid",
        ),
        sa.CheckConstraint(
            "geography_fixture_sha256 IS NULL OR geography_fixture_sha256 ~ '^[0-9a-f]{64}$'",
            name="geography_fixture_sha256_valid",
        ),
        sa.CheckConstraint("store_count >= 0", name="store_count_nonnegative"),
        sa.CheckConstraint("rider_count >= 0", name="rider_count_nonnegative"),
        sa.CheckConstraint("order_count >= 0", name="order_count_nonnegative"),
        sa.CheckConstraint("event_count >= 0", name="event_count_nonnegative"),
        sa.PrimaryKeyConstraint("run_id", name="pk_simulation_runs"),
    )

    for table_name in ("stores", "riders", "orders", "events"):
        op.add_column(
            table_name,
            sa.Column("simulation_run_id", postgresql.UUID(as_uuid=True), nullable=True),
        )
        op.create_foreign_key(
            f"fk_{table_name}_simulation_run_id_simulation_runs",
            table_name,
            "simulation_runs",
            ["simulation_run_id"],
            ["run_id"],
            ondelete="RESTRICT",
        )
        op.create_index(
            f"ix_{table_name}_simulation_run_id",
            table_name,
            ["simulation_run_id"],
            unique=False,
        )


def downgrade() -> None:
    for table_name in ("events", "orders", "riders", "stores"):
        op.drop_index(f"ix_{table_name}_simulation_run_id", table_name=table_name)
        op.drop_constraint(
            f"fk_{table_name}_simulation_run_id_simulation_runs",
            table_name,
            type_="foreignkey",
        )
        op.drop_column(table_name, "simulation_run_id")

    op.drop_table("simulation_runs")
