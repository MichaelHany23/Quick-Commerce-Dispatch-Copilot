# ADR-006: SSE Cursor Retention and Polling Fallback Behavior

- **Status:** accepted
- **Date:** 2026-12-08
- **Owner:** Project Lead / Technical Lead
- **Review trigger:** High-frequency event bursts exceeding 24h replay storage or switching streaming transport.

## Context

`GET /api/v1/stream` provides live plan, KPI, and job updates via Server-Sent Events (SSE) with reconnect support using `Last-Event-ID`. Clients must detect stale state and recover cleanly from expired cursors or dropped connections.

## Decision

1. **Cursor format:** Each streamed event uses a monotonically increasing integer sequence ID (`stream_seq`) encoded as a string in the SSE `id:` field, paired with `event:` (`plan.published`, `job.updated`, `order.updated`, `rider.updated`, `kpi.updated`, and non-domain `heartbeat`).
2. **Replay window:** The server retains streamable events for a **24-hour replay window**.
3. **Expired cursor behavior:** If a client reconnects with a `Last-Event-ID` older than the retained 24-hour window (or unknown/out-of-range), the endpoint returns **HTTP `410 Gone`** with RFC 7807 `application/problem+json` (`code: "sse_cursor_expired"`).
4. **Client fallback:** Upon `410 Gone` or repeated SSE failure, the frontend reloads `GET /api/v1/plan/current`, `GET /api/v1/kpis`, and active list endpoints, resets its cursor, and falls back to **5-second polling** while displaying explicit stale/reconnecting state.

## Alternatives Considered

- **1-hour replay window:** Too short for dispatchers resuming after brief shift breaks or sleeping laptops.
- **Silent replay from latest event on expired cursor:** Risks silently skipping missed plan versions or cancellations without refreshing state.

## Consequences

- `openapi.yaml` and `docs/contracts/api-contract.md` explicitly document `410 Gone` (`sse_cursor_expired`) on `GET /api/v1/stream`.
- `T05` implements monotonic cursor replay and heartbeat emission; `T06`/`T07` implement `Last-Event-ID` deduplication and 5-second polling fallback.
