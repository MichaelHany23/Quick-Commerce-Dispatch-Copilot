# ADR-002: Postgres/PostGIS Ownership, Migrations, Idempotency, and Event Retention

- **Status:** accepted
- **Date:** 2026-12-08
- **Owner:** Project Lead / Technical Lead
- **Review trigger:** Exceeding free-tier database storage limits, changing retention policy, or introducing multi-region replication.

## Context

`docs/architecture.md` and the blueprint require a single Postgres + PostGIS database serving both relational projections, spatial queries (`SRID 4326`), the append-only event log, and the Postgres-backed solver job queue (`FOR UPDATE SKIP LOCKED`), while keeping storage within free-tier database limits (e.g., 500 MB–1 GB).

## Decision

1. **Schema ownership & migration tool:** `packages/persistence` owns SQLAlchemy/GeoAlchemy2 ORM definitions; `infra/db/` (`alembic.ini`, `migrations/`) owns append-only, reversible Alembic migrations (`D01`).
2. **Spatial & temporal standards:** All geometries use WGS84 `SRID 4326` with GiST indexes; all timestamps use `TIMESTAMPTZ` stored in UTC.
3. **Event log & idempotency:**
   - Events are append-only in `events` with unique `event_id` (UUID) and unique `(idempotency_key, event_type)` / operation uniqueness constraints.
   - HTTP mutations record `(principal_id, endpoint, idempotency_key, request_hash, response_snapshot)` so exact retries return the original outcome and conflicting bodies return HTTP `409 Conflict`.
4. **Retention:** Raw operational events in `events` carry a **90-day hot retention window** (pruned/archived by `R02` maintenance jobs after snapshot/aggregate verification). `audit_log` records are append-only and retained longer per compliance/ops policy.

## Alternatives Considered

- **30-day event retention:** Saves slightly more storage, but leaves too little margin for rolling-origin forecasting backfills and 30-day paired benchmarks.
- **Separate Redis queue + Postgres:** Adds another service and free-tier quota limit without solving transactional outbox consistency.

## Consequences

- `D01` implements `infra/db/migrations/versions/0001_initial_schema.py` matching `docs/contracts/schema-and-migrations.md`.
- Simulator runs and benchmark replays older than 90 days are re-seeded deterministically from versioned config + seed rather than stored indefinitely in hot Postgres tables.
