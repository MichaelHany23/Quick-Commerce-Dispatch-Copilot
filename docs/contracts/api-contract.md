# HTTP API Contract

This contract is the shared boundary between the web app, API, worker-facing jobs, and copilot. Implement the OpenAPI document from these semantics; do not let an agent invent a second version of an endpoint or response shape.

## General rules

- Base path is `/api/v1`; health endpoints may be mounted at root for host probes by an ADR.
- JSON request/response bodies use UTF-8. Timestamps are UTC RFC 3339 with `Z`; geographic coordinate arrays are `[longitude, latitude]`.
- All mutation endpoints require authentication and a role check. The UI hiding a control is not authorization.
- Mutations that can be retried accept an `Idempotency-Key`; applying a proposal/re-plan also supplies the expected current plan version.
- List endpoints use cursor pagination (`items`, `next_cursor`) and bounded page size. Filters are explicit query parameters; never accept arbitrary SQL/sort expressions.
- Errors use `application/problem+json` with stable `code`, `request_id`, and optional field errors.
- Never return synthetic/demo data as a success-shaped response when the database/provider is unavailable.

## Problem details

```json
{
  "type": "about:blank",
  "title": "Plan version conflict",
  "status": 409,
  "detail": "The current plan changed after this proposal was created.",
  "code": "stale_plan_version",
  "request_id": "UUID",
  "errors": []
}
```

Use HTTP semantics consistently: `400` malformed request, `401` unauthenticated, `403` forbidden, `404` missing resource, `409` duplicate/conflicting/stale mutation, `422` valid JSON with invalid domain values, `429` rate limit, and `5xx` unexpected/unavailable dependencies.

## Endpoint contract

| Method/path | Input | Output / side effect |
| --- | --- | --- |
| `POST /api/v1/orders` | `Idempotency-Key`; store ID, GeoJSON point, creation/ready/promise times, item/weight data | First accepted ingest returns `201` and order; same key/same body returns existing order without duplicate event; same key/different body returns `409`; invalid order returns `422` |
| `GET /api/v1/orders` | cursor, bounded limit, store/status/time/risk filters | `{items, next_cursor}`; stable ordering; no personal data |
| `GET /api/v1/orders/{order_id}` | path ID | order plus current assignment/risk metadata or `404` |
| `GET /api/v1/riders` | cursor, store/status filters | `{items, next_cursor}` with load, shift, and current location freshness |
| `GET /api/v1/plan/current` | optional store ID | current immutable plan, version, server timestamp, routes, unassigned reasons, degraded status; before the first plan returns `200` with `plan: null` and `status: "no_plan"` |
| `POST /api/v1/plan/replan` | idempotency key, store/scope, trigger, expected version (nullable only when no plan exists) | `202` with job ID; never waits for solver completion |
| `GET /api/v1/jobs/{job_id}` | job ID | queued/running/succeeded/degraded/failed state and resulting plan reference when available |
| `GET /api/v1/kpis` | time range, store, optional plan version | KPI values with numerator/denominator and freshness metadata; empty range is `no_data`, not zero-filled |
| `GET /api/v1/stream` | store, optional `Last-Event-ID` | SSE with stable monotonic numeric `id`, event name, JSON data, and heartbeat; supports 24h replay or returns `410 Gone` (`sse_cursor_expired`) to trigger snapshot reload + 5s polling fallback (ADR-006) |
| `GET /api/v1/forecast` | zone/store, start, horizon | forecast buckets, intervals, model version, generated/freshness status |
| `POST /api/v1/riders/{id}/availability` | idempotency key, expected plan version, target status (`available` or `unavailable`), optional unavailable-until/reason | confirmed state change, event and audit record; requires dispatcher; rider cannot be manually set `offline` |
| `PATCH /api/v1/riders/{id}/capacity` | idempotency key, expected plan version, `capacity` (`{max_orders, max_weight_g}`, both positive ints frozen by P02) | validated result; requires dispatcher; must not invalidate picked-up load |
| `PATCH /api/v1/orders/{id}/priority` | idempotency key, expected plan version, priority | validated result; requires dispatcher |
| `GET /api/v1/scenarios` | cursor and filters | saved scenario summaries |
| `POST /api/v1/scenarios/run` | scenario inputs and base plan version | `202` job; works on a copy and cannot mutate live state |
| `GET /api/v1/scenarios/{id}` | scenario ID | isolated result with comparison to its base plan |
| `GET /api/v1/audit` | cursor, actor/action/time filters | role-filtered audit records; secrets and unnecessary free text excluded |
| `GET/PATCH /api/v1/admin/settings` | admin only; patch is allowlisted/validated | current settings or applied config version; changes audited |
| `GET /api/v1/auth/me` | authenticated principal | actor ID, roles, expiry metadata; no token echo |
| `POST /api/v1/copilot/message` | text, locale, current plan version, request ID | typed proposal with dry-run KPI/plan diff and expiry, clarification, refusal, or read-only answer; never applies a mutation |
| `POST /api/v1/copilot/confirm` | proposal ID, idempotency key, expected plan version | applies only a still-valid confirmed proposal and returns job/new plan reference plus audit ID |
| `GET /health` | none | process liveness only; no dependency detail |
| `GET /ready` | none | readiness and safe dependency status; non-ready returns non-2xx |
| `GET /metrics` | authorized/internal per deployment ADR | Prometheus metrics; no high-cardinality IDs or user payloads |

## Re-plan job state machine

`queued -> running -> succeeded | degraded | failed`. A worker lease may expire and permit retry; job claiming is atomic. Repeated idempotency keys resolve to the same job. A failed job retains the previous current plan and has an explicit safe error code. Do not expose stack traces to the client.

## SSE event envelope

Each event has a stable SSE `id`, an event name, and a JSON payload containing `schema_version`, `event_type`, `occurred_at`, and relevant resource IDs/version. Clients deduplicate by ID, reconnect with the last ID, and fall back to polling when SSE is unavailable. Heartbeats are not domain events.

## Copilot proposal and confirmation

`POST /copilot/message` returns a proposal ID, typed allowlisted action, preview result (before/after KPIs and plan diff when the action affects dispatch), the plan version used, expiry, and `requires_confirmation=true`. A clarification/refusal/read-only response has no proposal ID and cannot be confirmed. Preview runs against an isolated snapshot and has no live write side effects.

`POST /copilot/confirm` is the only copilot write path. It atomically verifies the caller's dispatcher/admin permission, proposal expiry, idempotency key, and unchanged plan version, then records the audit event and queues any required re-plan. The response is an accepted job/projection reference; it does not pretend the re-plan has already finished. A repeated confirm returns the original outcome; stale or expired proposals return `409` and require a new preview.

## Authorization matrix

| Capability | Viewer | Dispatcher | Admin |
| --- | --- | --- | --- |
| Read orders/riders/plans/KPIs/forecasts/scenarios/health | yes | yes | yes |
| Run isolated what-if scenario | yes, subject to rate limit | yes | yes |
| Change rider/order operational state or confirm copilot proposal | no | yes | yes |
| Read audit log | no | authorized store scope | workspace scope |
| Change settings/users | no | no | yes |

This is the initial single-workspace policy. The project lead must approve any narrower or multi-tenant store-scoping policy before real-client use; a dispatcher must never read another unauthorized store's data.
