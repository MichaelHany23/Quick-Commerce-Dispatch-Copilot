# Core Schema and Migration Plan (P02 / ADR-002)

This document defines the relational, spatial, constraint, indexing, and retention plan implemented by `D01` (`packages/persistence` + `infra/db/migrations/versions/0001_initial_schema.py`) and extended by `D05` (`infra/db/migrations/versions/0002_simulation_runs.py`).

## Conventions

- **Primary keys:** UUID (`uuid` column type, lowercase canonical string on wire).
- **Timestamps:** `TIMESTAMPTZ` stored in UTC; server ingestion defaults use `NOW() AT TIME ZONE 'UTC'`.
- **Geometry:** PostGIS `Geometry(POINT, 4326)` with `GIST` spatial indexes; wire serialization converts to GeoJSON `[longitude, latitude]`.
- **Quantities:** Positive integers (`INTEGER`) for `weight_g`, `max_orders`, `max_weight_g`, `prep_time_s`, `solver_time_ms`, and distance/duration metrics.

## Tables, Constraints, and Indexes

| Table | Key columns | Constraints & Uniqueness | Indexes |
| --- | --- | --- | --- |
| `simulation_runs` | `run_id` (PK), `config_version`, `config_hash`, `content_hash`, `simulation_day`, `seed`, `scale`, `geography_fixture_sha256`, `store_count`, `rider_count`, `order_count`, `event_count`, `created_at` | `CHECK (config_version > 0)`, `CHECK (config_hash ~ '^[0-9a-f]{64}$')`, `CHECK (content_hash ~ '^[0-9a-f]{64}$')`, `CHECK (seed >= 0)`, `CHECK (scale IN ('small','medium','large'))`, `CHECK (geography_fixture_sha256 IS NULL OR geography_fixture_sha256 ~ '^[0-9a-f]{64}$')`, non-negative entity/event counts | `PK (run_id)` |
| `stores` | `id`, `simulation_run_id` (FK nullable, `RESTRICT`), `name`, `location`, `opens_at_local`, `closes_at_local`, `prep_time_s`, `timezone`, `created_at` | `CHECK (prep_time_s >= 0)` | `(simulation_run_id)`, `GIST(location)` |
| `riders` | `id`, `simulation_run_id` (FK nullable, `RESTRICT`), `store_id` (FK), `vehicle_type`, `max_orders`, `max_weight_g`, `shift_start`, `shift_end`, `status`, `current_location`, `active_plan_id` (nullable), `updated_at` | `CHECK (max_orders > 0 AND max_weight_g > 0)`, `CHECK (shift_end > shift_start)`, `CHECK (status IN ('available','unavailable','offline'))` | `(simulation_run_id)`, `(store_id, status)`, `GIST(current_location)` |
| `orders` | `id`, `simulation_run_id` (FK nullable, `RESTRICT`), `store_id` (FK), `customer_location`, `created_at`, `ready_at`, `promised_by`, `items` (JSONB), `weight_g`, `status`, `priority`, `updated_at` | `CHECK (weight_g > 0)`, `CHECK (ready_at >= created_at)`, `CHECK (promised_by > created_at)`, `CHECK (status IN ('created','accepted','picked_up','delivered','cancelled'))` | `(simulation_run_id)`, `(store_id, status, created_at DESC)`, `GIST(customer_location)` |
| `plans` | `id`, `store_id` (FK), `version`, `created_at`, `trigger`, `status`, `solver_name`, `solver_time_ms`, `objective_json` (JSONB), `degraded_reason`, `input_event_watermark`, `unassigned_json` (JSONB), `is_current` | `UNIQUE (store_id, version)`, `CHECK (version >= 1)`, partial `UNIQUE (store_id) WHERE is_current = true` | `(store_id, created_at DESC)` |
| `assignments` | `id`, `plan_id` (FK), `plan_version`, `order_id` (FK), `rider_id` (FK), `sequence`, `planned_pickup_at`, `planned_delivery_at`, `explanation_json` (JSONB) | `UNIQUE (plan_id, order_id)`, `UNIQUE (plan_id, rider_id, sequence)`, `CHECK (planned_delivery_at >= planned_pickup_at)` | `(plan_id, rider_id)`, `(order_id)` |
| `events` | `stream_seq` (`BIGSERIAL`), `event_id`, `simulation_run_id` (FK nullable, `RESTRICT`), `schema_version`, `event_type`, `aggregate_type`, `aggregate_id`, `aggregate_version`, `store_id`, `occurred_at`, `received_at`, `idempotency_key`, `actor_json` (JSONB), `payload` (JSONB) | `UNIQUE (event_id)`, `UNIQUE (idempotency_key, event_type)`, `UNIQUE (aggregate_type, aggregate_id, aggregate_version)` | `UNIQUE (stream_seq)`, `(simulation_run_id)`, `(store_id, stream_seq)`, `(occurred_at)` |
| `jobs` | `id`, `job_type`, `store_id` (FK), `status`, `idempotency_key`, `expected_plan_version`, `result_plan_id` (FK nullable), `error_code`, `error_detail`, `lease_owner`, `lease_expires_at`, `attempts`, `created_at`, `updated_at` | `UNIQUE (job_type, idempotency_key)`, `CHECK (status IN ('queued','running','succeeded','degraded','failed'))` | `(status, created_at)` for `FOR UPDATE SKIP LOCKED` |
| `idempotency_records` | `id`, `principal_id`, `endpoint`, `idempotency_key`, `request_hash`, `status_code`, `response_json` (JSONB), `created_at` | `UNIQUE (principal_id, endpoint, idempotency_key)` | `(created_at)` |
| `forecasts` | `id`, `store_id` (FK nullable), `zone_id`, `h3_resolution`, `bucket_start`, `horizon_minutes`, `yhat`, `yhat_lower`, `yhat_upper`, `model_version`, `generated_at` | `UNIQUE (zone_id, bucket_start, horizon_minutes, model_version)`, `CHECK (yhat >= 0)` | `(zone_id, bucket_start)` |
| `scenarios` | `id`, `store_id` (FK), `base_plan_id` (FK), `base_plan_version`, `created_by`, `parameters_json` (JSONB), `result_json` (JSONB), `status`, `created_at` | Isolated from `plans.is_current`; no FK modifying `plans` | `(store_id, created_at DESC)` |
| `audit_log` | `id`, `occurred_at`, `actor_id`, `actor_role`, `store_id`, `action`, `resource_type`, `resource_id`, `before_ref` (JSONB), `after_ref` (JSONB), `correlation_id` | Append-only (application role grants `INSERT`/`SELECT` only) | `(occurred_at DESC)`, `(store_id, occurred_at DESC)` |

## Retention & Migration Rules

- `events` retains **90 days** of hot rows per ADR-002 (pruned in batches by `R02` only after snapshot/archive checks); SSE replay queries cover the most recent **24 hours** (`ADR-006`).
- `idempotency_records` retains **7 days** of request deduplication records.
- `audit_log` is append-only and excluded from 90-day event pruning.
- Migrations under `infra/db/migrations/` are strictly append-only after merge; the migration sequence (`0001_initial_schema.py` through `0002_simulation_runs.py`) must pass `upgrade -> downgrade -> upgrade` on an empty PostGIS database (`D01`, `D05`).
