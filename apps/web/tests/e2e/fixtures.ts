import type { Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import { expect } from "@playwright/test";
import type { UserRole } from "../../src/api/types";

export const STORE_ID = "11111111-1111-4111-8111-111111111111";
export const ORDER_ID = "22222222-2222-4222-8222-222222222222";
export const RIDER_ID = "33333333-3333-4333-8333-333333333333";

export interface MockApiOptions {
  roles?: UserRole[];
  failNextOrderPriorityWithConflict?: boolean;
  failInitialOrdersCount?: number;
}

export async function mockDispatchApi(page: Page, options: MockApiOptions = {}) {
  const roles = options.roles ?? ["dispatcher"];
  let conflictRemaining = options.failNextOrderPriorityWithConflict ? 1 : 0;
  let initialOrdersFailures = options.failInitialOrdersCount ?? 0;
  let planVersion = 5;
  let orderPriority = 2;
  let configVersion = 3;

  await page.route("**/health", async (route) => {
    if (route.request().resourceType() === "document") {
      await route.continue();
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ status: "ok" }),
    });
  });

  await page.route("**/ready", async (route) => {
    if (route.request().resourceType() === "document") {
      await route.continue();
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        status: "ready",
        database: "ok",
        worker_queue: "ok",
      }),
    });
  });

  await page.route("**/api/v1/auth/me", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        actor_id: `e2e-${roles[0] ?? "viewer"}`,
        roles,
        store_ids: [STORE_ID],
        expires_at: "2026-12-31T23:59:59Z",
      }),
    })
  );

  await page.route("**/api/v1/plan/current**", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        status: "succeeded",
        server_time: "2026-12-24T08:00:00Z",
        plan: {
          id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
          store_id: STORE_ID,
          version: planVersion,
          created_at: "2026-12-24T07:55:00Z",
          trigger: "scheduled",
          status: "succeeded",
          degraded: false,
          degraded_reason: null,
          solver_name: "ortools_vrptw",
          solver_time_ms: 210,
          input_event_watermark: 12,
          objective: {
            lateness_s: 0,
            travel_time_s: 540,
            unassigned_count: 0,
            workload_imbalance_s: 30,
            total_cost: 570,
          },
          assignments: [
            {
              plan_id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
              plan_version: planVersion,
              order_id: ORDER_ID,
              rider_id: RIDER_ID,
              sequence: 1,
              planned_pickup_at: "2026-12-24T08:05:00Z",
              planned_delivery_at: "2026-12-24T08:18:00Z",
              explanation: {
                marginal_cost_s: 240,
                next_best_rider_id: null,
                slack_s: 420,
                binding_constraints: ["capacity_ok"],
              },
            },
          ],
          unassigned_orders: [],
        },
      }),
    })
  );

  await page.route("**/api/v1/kpis**", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        status: "ok",
        store_id: STORE_ID,
        plan_version: planVersion,
        from_utc: "2026-12-23T08:00:00Z",
        to_utc: "2026-12-24T08:00:00Z",
        total_orders: 12,
        delivered_orders: 11,
        late_orders: 1,
        on_time_rate: 0.916,
        avg_lateness_s: 22,
        total_distance_m: 14500,
        distance_per_order_m: 1208,
        rider_utilization: 0.68,
        freshness_status: "fresh",
        generated_at: "2026-12-24T08:00:00Z",
      }),
    })
  );

  await page.route("**/api/v1/orders/*/priority", async (route) => {
    if (conflictRemaining > 0) {
      conflictRemaining -= 1;
      planVersion += 1;
      await route.fulfill({
        status: 409,
        contentType: "application/problem+json",
        body: JSON.stringify({
          type: "about:blank",
          title: "Plan version conflict",
          status: 409,
          detail: "The current plan changed after this action was initiated.",
          code: "stale_plan_version",
          request_id: "99999999-9999-4999-8999-999999999999",
          errors: [],
        }),
      });
      return;
    }

    const body = route.request().postDataJSON() as { priority?: number };
    orderPriority = body.priority ?? orderPriority;
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        id: ORDER_ID,
        store_id: STORE_ID,
        customer_location: { type: "Point", coordinates: [31.33, 30.06] },
        created_at: "2026-12-24T07:50:00Z",
        ready_at: "2026-12-24T08:00:00Z",
        promised_by: "2026-12-24T08:25:00Z",
        items: [{ sku: "MILK-1L", name: "Fresh Milk 1L", quantity: 2, unit_weight_g: 1000 }],
        weight_g: 2000,
        status: "accepted",
        priority: orderPriority,
      }),
    });
  });

  await page.route("**/api/v1/orders**", async (route) => {
    if (route.request().url().includes("/priority")) {
      await route.fallback();
      return;
    }
    if (initialOrdersFailures > 0) {
      initialOrdersFailures -= 1;
      await route.fulfill({
        status: 503,
        contentType: "application/problem+json",
        body: JSON.stringify({
          type: "about:blank",
          title: "Service waking up",
          status: 503,
          detail: "Backend is warming up from cold start. Retry shortly.",
          code: "service_unavailable",
          request_id: "88888888-8888-4888-8888-888888888888",
          errors: [],
        }),
      });
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        items: [
          {
            id: ORDER_ID,
            store_id: STORE_ID,
            customer_location: { type: "Point", coordinates: [31.33, 30.06] },
            created_at: "2026-12-24T07:50:00Z",
            ready_at: "2026-12-24T08:00:00Z",
            promised_by: "2026-12-24T08:25:00Z",
            items: [{ sku: "MILK-1L", name: "Fresh Milk 1L", quantity: 2, unit_weight_g: 1000 }],
            weight_g: 2000,
            status: "accepted",
            priority: orderPriority,
          },
        ],
        next_cursor: null,
      }),
    });
  });

  await page.route("**/api/v1/riders**", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        items: [
          {
            id: RIDER_ID,
            store_id: STORE_ID,
            vehicle_type: "scooter",
            capacity: { max_orders: 3, max_weight_g: 15000 },
            shift_start: "2026-12-24T06:00:00Z",
            shift_end: "2026-12-24T14:00:00Z",
            status: "available",
            is_busy: true,
            active_orders_count: 1,
            active_weight_g: 2000,
            current_location: { type: "Point", coordinates: [31.325, 30.055] },
            active_plan_id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
            location_updated_at: "2026-12-24T07:59:00Z",
          },
        ],
        next_cursor: null,
      }),
    })
  );

  await page.route("**/api/v1/forecast**", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        model_version: "lgbm-demand-v1",
        generated_at: "2026-12-24T08:00:00Z",
        freshness_status: "fresh",
        buckets: [
          {
            zone_id: "883e628e63fffff",
            h3_resolution: 8,
            bucket_start: "2026-12-24T08:15:00Z",
            horizon_minutes: 15,
            yhat: 18.0,
            yhat_lower: 14.0,
            yhat_upper: 22.0,
          },
        ],
      }),
    })
  );

  await page.route("**/api/v1/scenarios/run", async (route) => {
    const req = route.request().postDataJSON() as {
      name: string;
      demand_multiplier: number;
      solver_mode: string;
    };
    await route.fulfill({
      status: 202,
      contentType: "application/json",
      body: JSON.stringify({
        scenario_id: "66666666-6666-4666-8666-666666666666",
        name: req.name,
        store_id: STORE_ID,
        status: "succeeded",
        created_at: "2026-12-24T08:01:00Z",
        created_by: `e2e-${roles[0] ?? "viewer"}`,
        demand_multiplier: req.demand_multiplier,
        unavailable_rider_ids: [],
        solver_mode: req.solver_mode,
        comparison: {
          base_plan_version: planVersion,
          base_assigned_orders: 12,
          scenario_assigned_orders: 14,
          base_unassigned_orders: 0,
          scenario_unassigned_orders: 1,
          projected_late_orders_delta: 1,
          isolated_from_live_state: true,
        },
      }),
    });
  });

  await page.route("**/api/v1/scenarios**", async (route) => {
    if (route.request().url().includes("/run")) {
      await route.fallback();
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ items: [] }),
    });
  });

  await page.route("**/api/v1/audit**", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        items: [
          {
            id: "77777777-7777-4777-8777-777777777777",
            occurred_at: "2026-12-24T07:58:00Z",
            actor_id: "dispatcher-1",
            actor_role: "dispatcher",
            store_id: STORE_ID,
            action: "order.priority.updated",
            resource_type: "order",
            resource_id: ORDER_ID,
            correlation_id: "55555555-5555-4555-8555-555555555555",
            before_ref: { priority: 2 },
            after_ref: { priority: 4 },
          },
        ],
      }),
    })
  );

  await page.route("**/api/v1/admin/settings", async (route) => {
    if (route.request().method() === "PATCH") {
      configVersion += 1;
      const patch = route.request().postDataJSON() as Record<string, unknown>;
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          config_version: configVersion,
          solver_time_limit_ms: patch.solver_time_limit_ms ?? 5000,
          lateness_weight: patch.lateness_weight ?? 100,
          travel_time_weight: patch.travel_time_weight ?? 10,
          unassigned_penalty: patch.unassigned_penalty ?? 10000,
          stability_penalty: patch.stability_penalty ?? 120,
          solver_mode: patch.solver_mode ?? "ortools_with_fallback",
          enable_heuristic_fallback: patch.enable_heuristic_fallback ?? true,
          updated_at: "2026-12-24T08:02:00Z",
          updated_by: "e2e-admin",
        }),
      });
      return;
    }

    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        config_version: configVersion,
        solver_time_limit_ms: 5000,
        lateness_weight: 100,
        travel_time_weight: 10,
        unassigned_penalty: 10000,
        stability_penalty: 120,
        solver_mode: "ortools_with_fallback",
        enable_heuristic_fallback: true,
        updated_at: "2026-12-24T07:00:00Z",
        updated_by: "e2e-admin",
      }),
    });
  });

  await page.route("**/api/v1/stream**", (route) =>
    route.fulfill({
      status: 200,
      contentType: "text/event-stream",
      body: ": heartbeat\n\n",
    })
  );
}

/**
 * Assert that the current page has zero critical axe accessibility violations.
 */
export async function expectNoCriticalA11yViolations(page: Page) {
  const results = await new AxeBuilder({ page }).analyze();
  const critical = results.violations.filter((v) => v.impact === "critical");
  expect(
    critical,
    `Critical axe violations found: ${JSON.stringify(
      critical.map((v) => ({ id: v.id, help: v.help, nodes: v.nodes.length }))
    )}`
  ).toEqual([]);
}
