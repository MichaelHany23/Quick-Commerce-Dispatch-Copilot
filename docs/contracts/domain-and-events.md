# Domain and Event Contracts

This file is the canonical cross-service data contract. Implement shared types in `packages/core`; HTTP serialization belongs to the API boundary, and database serialization belongs to persistence adapters.

## Primitive conventions

| Value | Canonical representation | Validation |
| --- | --- | --- |
| IDs | UUID, lowercase canonical string when serialized | Generate once; preserve on replay |
| Time | timezone-aware UTC datetime internally; RFC 3339 with `Z` on the wire | Reject naive timestamps; convert for display with `Africa/Cairo` |
| Coordinates | GeoJSON `[longitude, latitude]` on the wire; named `latitude`/`longitude` fields internally | WGS84/SRID 4326, Cairo bounds, snap at most 150 m |
| Weight/capacity | positive integer grams | no floats; an over-capacity order is rejected or explicitly split |
| Duration | non-negative integer seconds | no minutes in internal APIs |
| Distance | non-negative integer meters | route-derived, not straight-line unless clearly labeled |
| Counts | non-negative integers | no implicit null/zero substitution |
| H3 zone | string index including resolution in metadata | resolution is a project config, not inferred from index |

JSON `null` means unknown/not supplied; it must not be silently converted to zero, empty string, or a successful default. All enums are versioned through code review; unknown enum values fail validation or are preserved only in a clearly forward-compatible raw event envelope.

## Entities

All entities carry their stable ID and timestamps where applicable. These are semantic contracts; exact implementation classes may be Pydantic models or dataclasses, but one canonical type must be shared across services.

### Store

`id`, `name`, `location`, `opens_at`, `closes_at`, `prep_time_s`, and `timezone` (initially `Africa/Cairo`). Location is a validated point. Store hours are interpreted in the store timezone, then converted to UTC instants for scheduling.

### Rider

`id`, `store_id`, `vehicle_type`, `capacity` (`RiderCapacity`: `max_orders` positive integer count **and** `max_weight_g` positive integer grams, both enforced simultaneously — **frozen by P02 decision**), `shift_start`, `shift_end`, `status`, `current_location`, and optional active-plan reference. Both limits in `capacity` apply to every route stop and assignment check: a rider may not simultaneously hold more than `max_orders` uncompleted picked-up/assigned orders nor exceed `max_weight_g` total grams. Persisted status is one of `available`, `unavailable`, or `offline`; `busy` is derived from active assignments and is not manually set. `unavailable` is an operator decision; `offline` is a telemetry/availability state. A rider cannot receive new work outside shift bounds or while unavailable/offline.

### Order

`id`, `store_id`, `customer_location`, `created_at`, `ready_at`, `promised_by`, `items`, `weight_g`, `status`, and optional priority. `promised_by` must be after creation and within the configured 15–90 minute simulation promise range. Weight and item quantities are positive; `weight_g` counts against the rider's `capacity.max_weight_g` and the order counts as `1` against `capacity.max_orders`. Names, phone numbers, and free-text addresses are synthetic only.

Statuses: `created -> accepted -> picked_up -> delivered`; cancellation is allowed before pickup. A cancellation after pickup is a distinct event requiring a return/handling policy; it must not erase the picked-up fact. Invalid transitions return a domain error and do not mutate state.

### Assignment and plan

An assignment identifies `plan_id`, `plan_version`, `order_id`, `rider_id`, `sequence`, `planned_pickup_at`, `planned_delivery_at`, and an explanation record. A plan includes `id`, monotonically increasing `version`, `created_at`, `trigger`, `status`, `solver_name`, `solver_time_ms`, objective components, degraded reason, input event watermark, assignments, and unassigned orders with reasons.

Plan statuses: `queued`, `running`, `succeeded`, `degraded`, `failed`. A published plan is immutable. Every order appears at most once in a plan. Picked-up orders are frozen and cannot be dropped or reassigned by a re-plan.

### Forecast

`zone_id`, `bucket_start`, `horizon_minutes`, `yhat`, optional lower/upper interval, `model_version`, `generated_at`, and freshness/status metadata. Counts cannot be negative. Forecast times are UTC-aligned 15-minute buckets; UI formats them in `Africa/Cairo`.

## Dispatch problem and solver output

`DispatchProblem` is a read-only snapshot with `decision_time`, `store_id`, active riders and their current states, eligible orders, frozen/picked-up route commitments, an integer-seconds travel-time matrix, current plan/version, and validated solver configuration.

`DispatchPlan` is the candidate result. It contains rider routes as ordered pickup/delivery stops, planned ETAs, unassigned order reasons, objective component values, solver status/runtime, degraded reason if applicable, and assignment explanations. A validator independently checks:

1. Every eligible order is assigned at most once or explicitly unassigned.
2. No frozen picked-up assignment changes.
3. Rider load never exceeds the rider-capacity rule frozen in P02; pickup precedes delivery.
4. Route times are non-decreasing and fit hard shift constraints.
5. All referenced riders/orders exist in the snapshot; all times and matrix indices are valid.

Invalid candidate plans are not persisted as successful plans. A solver result is not automatically a valid business plan.

## Event envelope

Every accepted event uses this envelope:

```json
{
  "event_id": "UUID",
  "schema_version": 1,
  "event_type": "order.created",
  "aggregate_type": "order",
  "aggregate_id": "UUID",
  "occurred_at": "2026-12-08T11:00:00Z",
  "received_at": "2026-12-08T11:00:01Z",
  "idempotency_key": "source-defined-stable-key",
  "actor": {"type": "system", "id": "simulator"},
  "payload": {}
}
```

`occurred_at` is the business/event time; `received_at` is server-assigned ingestion time. `event_id` is globally unique; `idempotency_key` is unique within its source and operation (for API requests, principal plus endpoint). Replaying a duplicate is idempotent. Out-of-order events are not silently applied over newer state: use aggregate sequence/version checks and report a conflict or stale-event outcome.

Initial event types include `order.created`, `order.accepted`, `order.picked_up`, `order.delivered`, `order.cancelled`, `rider.status_changed`, `rider.capacity_changed`, `order.priority_changed`, `plan.replan_requested`, `plan.published`, `plan.apply_confirmed`, and `scenario.completed`. Each payload is typed and contains IDs, not copied mutable entity snapshots unless needed for audit.

## Error behavior

Domain validation raises typed errors such as `InvalidTransition`, `UnknownEntity`, `CapacityExceeded`, `StaleVersion`, and `UnreachableLocation`. Core code does not translate these to HTTP. The API boundary maps them to the shared problem-details format in `api-contract.md`; worker errors are recorded with job/plan IDs and a safe failure code. No blanket exception handler may turn an unknown failure into success.
