# DispatchIQ Architecture

## Status and source of truth

This is the intended architecture, not a claim that services are implemented. The detailed file ownership and module contracts are in [implementation-contracts.md](./implementation-contracts.md); shared data types are in [domain-and-events.md](./contracts/domain-and-events.md), and HTTP behavior is in [api-contract.md](./contracts/api-contract.md).

The product blueprint remains the source of product scope. Decisions that depend on current provider terms, commercial licensing, or account setup must be recorded by the project lead before implementation. Do not hard-code a deployment provider into domain code.

## Runtime boundaries

```text
Browser (React)
  -> HTTPS API (FastAPI)
      -> shared domain/core
      -> PostgreSQL + PostGIS through persistence adapters
      -> Postgres-backed job queue
      -> event log and current-state projections
  -> SSE stream (API, resumable by event ID)

Worker
  -> claims re-plan jobs from Postgres
  -> loads a consistent dispatch snapshot
  -> obtains travel-time matrix through a provider interface
  -> calls optimizer and validates the candidate
  -> persists a versioned plan and emits events

Simulator
  -> deterministic config + seed
  -> emits the same versioned event envelope as ingestion
  -> uses persistence adapter to populate a demo/replay

Copilot gateway (local PC or approved host)
  -> parses instruction into typed proposal only
  -> validator checks allowlist, entities, permissions, and version
  -> API dry-run and explicit dispatcher confirmation perform changes
```

## Required invariants

- The API process never runs a long solver call inline. Re-plan requests enqueue work and return a job ID.
- The database event log is the replay/audit source; current entity/plan tables are projections, not a substitute for event history.
- A plan is immutable after publication. A re-plan creates a new monotonically versioned plan; applying a proposal requires the version it was previewed against.
- Picked-up orders are frozen during re-planning. Every solver result passes the shared plan validator before persistence.
- The optimizer and forecasting code depend on core types and ports, not FastAPI, SQLAlchemy, cloud SDKs, or UI modules.
- The copilot can only propose allowlisted typed actions. Only authenticated API application code can mutate state, after confirmation and permission checks.
- Provider-specific code lives behind adapters. Local Compose is the required development/test environment; the first hosted provider remains a P00 decision.
- Every time, distance, weight, coordinate, and status follows the shared conventions in the domain contract.

## Dependency direction

```text
apps/web ----------------------> API contract
apps/api ----------------------> core + persistence
apps/worker -------------------> core + persistence + optimizer + travel-time port
apps/simulator ---------------> core + persistence
apps/copilot_gateway ---------> core action contract; API for previews/proposals
packages/optimizer -----------> core only
packages/forecasting ---------> core only
packages/persistence ---------> core only
```

No dependency points from `packages/core` to an application or infrastructure adapter. Cross-boundary behavior is tested with contract tests and small deterministic fixtures.

## Proposed local and hosted shape

The blueprint calls for Docker Compose locally with Postgres/PostGIS, API, worker, simulator, and web. Routing may use local OSRM or a precomputed matrix; choose one initial path in an ADR before implementation. The API/worker hosting provider, database host, map tiles, auth, weather, and model artifact registry are also P00 decisions. Keep provider-specific deployment configuration outside domain/application logic.

## Failure behavior

- Database or readiness failure: `/ready` reports unhealthy and returns a structured error; no endpoint fabricates data.
- Solver timeout with incumbent: publish the validated incumbent marked degraded. Without an incumbent, invoke the configured heuristic; if all planning fails, retain the previous plan and alert.
- Event delivery disconnect: clients reconnect with the last event ID and can fall back to polling.
- Forecast/model unavailable: return explicit freshness/model status and use the documented baseline only where the product contract permits.
- LLM unavailable or invalid: preserve all non-LLM dispatch functionality and offer a structured command path.
