import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type {
  AssignmentDTO,
  ForecastResponse,
  KPIResponse,
  OrderResponse,
  PlanCurrentResponse,
  PlanSummaryDTO,
  ProblemDetails,
  SSEEventData,
  UUID,
} from "../../src/api/types";
import { I18nProvider } from "../../src/i18n";
import {
  OverviewPage,
  resolveOverviewMode,
  resolveOverviewStoreId,
} from "../../src/features/overview/OverviewPage";
import { resolveKpiWindow } from "../../src/features/overview/useOverview";
import type { LiveUpdateOptions } from "../../src/features/overview/useLiveUpdates";

const encoder = new TextEncoder();
const STORE_ID = "11111111-1111-4111-8111-111111111111";
const RIDER_A = "660e8400-e29b-41d4-a716-446655440001";
const RIDER_B = "660e8400-e29b-41d4-a716-446655440002";
const ORDER_A = "770e8400-e29b-41d4-a716-446655440001";
const ORDER_B = "770e8400-e29b-41d4-a716-446655440002";
const ORDER_C = "770e8400-e29b-41d4-a716-446655440003";

function makeOrder(id: UUID, coordinates: [number, number]): OrderResponse {
  return {
    id,
    store_id: STORE_ID,
    customer_location: { type: "Point", coordinates },
    created_at: "2026-12-21T09:45:00Z",
    ready_at: "2026-12-21T09:50:00Z",
    promised_by: "2026-12-21T10:25:00Z",
    items: [{ sku: "sku-1", name: "Milk", quantity: 1, unit_weight_g: 1000 }],
    weight_g: 1000,
    status: "created",
    priority: 2,
  };
}

function makeAssignment(
  orderId: UUID,
  riderId: UUID,
  sequence: number,
  planVersion: number
): AssignmentDTO {
  return {
    plan_id: `aaaaaaaa-aaaa-4aaa-8aaa-00000000000${planVersion}`,
    plan_version: planVersion,
    order_id: orderId,
    rider_id: riderId,
    sequence,
    planned_pickup_at: "2026-12-21T09:55:00Z",
    planned_delivery_at: "2026-12-21T10:10:00Z",
    explanation: {
      marginal_cost_s: 120,
      next_best_rider_id: null,
      slack_s: 300,
      binding_constraints: [],
    },
  };
}

function makePlan(version: number, orders: readonly OrderResponse[]): PlanCurrentResponse {
  const assignments = orders.map((order, index) =>
    makeAssignment(
      order.id,
      index % 2 === 0 ? RIDER_A : RIDER_B,
      Math.floor(index / 2) + 1,
      version
    )
  );
  const summary: PlanSummaryDTO = {
    id: `aaaaaaaa-aaaa-4aaa-8aaa-00000000000${version}`,
    store_id: STORE_ID,
    version,
    created_at: "2026-12-21T10:00:00Z",
    trigger: "scheduled",
    status: "succeeded",
    degraded: false,
    degraded_reason: null,
    solver_name: "ortools_cvrptw_v1",
    solver_time_ms: 420,
    input_event_watermark: 10 + version,
    objective: {
      lateness_s: 0,
      travel_time_s: 900,
      unassigned_count: 0,
      workload_imbalance_s: 60,
      total_cost: 1200,
    },
    assignments,
    unassigned_orders: [],
  };
  return {
    status: "succeeded",
    server_time: "2026-12-21T10:00:00Z",
    plan: summary,
  };
}

function makeKpis(overrides: Partial<KPIResponse> = {}): KPIResponse {
  return {
    status: "ok",
    store_id: STORE_ID,
    plan_version: 1,
    from_utc: "2026-12-21T00:00:00Z",
    to_utc: "2026-12-21T10:00:00Z",
    total_orders: 2,
    delivered_orders: 1,
    late_orders: 0,
    on_time_rate: 1,
    avg_lateness_s: 0,
    total_distance_m: 5000,
    distance_per_order_m: 2500,
    rider_utilization: 0.5,
    freshness_status: "fresh",
    generated_at: "2026-12-21T10:00:00Z",
    ...overrides,
  };
}

function makeEvent(overrides: Partial<SSEEventData> = {}): SSEEventData {
  return {
    schema_version: 1,
    event_type: "plan.published",
    occurred_at: "2026-12-21T10:00:00Z",
    store_id: STORE_ID,
    resource_id: "aaaaaaaa-aaaa-4aaa-8aaa-000000000002",
    plan_version: 2,
    job_id: null,
    ...overrides,
  };
}

interface ControlledStream {
  response: Response;
  emit: (chunk: string) => void;
  close: () => void;
}

const openStreams: ControlledStream[] = [];

function createControlledStream(): ControlledStream {
  let controller!: ReadableStreamDefaultController<Uint8Array>;
  let closed = false;
  const stream = new ReadableStream<Uint8Array>({
    start(ctrl) {
      controller = ctrl;
    },
  });
  return {
    response: new Response(stream, {
      status: 200,
      headers: { "content-type": "text/event-stream" },
    }),
    emit(chunk: string) {
      if (!closed) controller.enqueue(encoder.encode(chunk));
    },
    close() {
      if (closed) return;
      closed = true;
      try {
        controller.close();
      } catch {
        // Already closed/cancelled.
      }
    },
  };
}

function problemResponse(status: number, code: string, detail: string): Response {
  const problem: ProblemDetails = {
    type: "about:blank",
    title: status === 410 ? "Gone" : "Service Unavailable",
    status,
    detail,
    code,
    request_id: "req-test",
    errors: [],
  };
  return new Response(JSON.stringify(problem), {
    status,
    headers: { "content-type": "application/problem+json" },
  });
}

function jsonResponse(body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "content-type": "application/json" },
  });
}

interface BackendState {
  orders: OrderResponse[];
  plan: PlanCurrentResponse;
  kpis: KPIResponse;
  failSnapshot: boolean;
  streamMode: "open" | "cursor_expired";
}

function createBackend(initial: Partial<BackendState> = {}) {
  const orders = initial.orders ?? [
    makeOrder(ORDER_A, [31.3, 30.06]),
    makeOrder(ORDER_B, [31.4, 30.09]),
  ];
  const state: BackendState = {
    orders,
    plan: initial.plan ?? makePlan(1, orders),
    kpis: initial.kpis ?? makeKpis(),
    failSnapshot: initial.failSnapshot ?? false,
    streamMode: initial.streamMode ?? "open",
  };
  const connections: ControlledStream[] = [];
  const streamRequests: Array<{ url: string; lastEventId: string | null }> = [];

  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url =
      typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;

    if (url.includes("/api/v1/stream")) {
      const headers = new Headers(init?.headers);
      streamRequests.push({ url, lastEventId: headers.get("Last-Event-ID") });
      if (state.streamMode === "cursor_expired") {
        return problemResponse(410, "sse_cursor_expired", "cursor expired");
      }
      const connection = createControlledStream();
      connections.push(connection);
      openStreams.push(connection);
      return connection.response;
    }

    if (state.failSnapshot) {
      return problemResponse(503, "unavailable", "snapshot unavailable");
    }
    if (url.includes("/api/v1/orders")) {
      return jsonResponse({ items: state.orders, next_cursor: null });
    }
    if (url.includes("/api/v1/plan/current")) {
      return jsonResponse(state.plan);
    }
    if (url.includes("/api/v1/kpis")) {
      return jsonResponse(state.kpis);
    }
    throw new Error(`Unexpected request: ${url}`);
  });

  vi.stubGlobal("fetch", fetchMock);

  return {
    state,
    connections,
    streamRequests,
    fetchMock,
    latest: () => connections[connections.length - 1],
  };
}

function renderLive(liveOptions: LiveUpdateOptions = {}) {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false, gcTime: 0 },
      mutations: { retry: false },
    },
  });
  const view = render(
    <QueryClientProvider client={queryClient}>
      <OverviewPage
        mode="live"
        liveOptions={{ refreshDebounceMs: 10, ...liveOptions }}
      />
    </QueryClientProvider>
  );
  return { ...view, queryClient };
}

async function flushUi(rounds = 8): Promise<void> {
  for (let i = 0; i < rounds; i += 1) {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
      await Promise.resolve();
    });
  }
}

async function advanceUi(ms: number): Promise<void> {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
  await flushUi();
}

beforeEach(() => {
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
});

afterEach(() => {
  openStreams.splice(0).forEach((stream) => stream.close());
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("OverviewPage live mode", () => {
  it("loads a seeded live snapshot, then updates after a plan.published SSE event", async () => {
    const backend = createBackend();
    const { unmount } = renderLive({ staleAfterMs: 30_000 });

    await waitFor(() => {
      expect(screen.getByTestId("kpi-total-orders")).toHaveTextContent("2");
      expect(screen.getByTestId("kpi-delivered")).toHaveTextContent("1");
      expect(screen.getByTestId("kpi-on-time")).toHaveTextContent("100.0%");
    });
    await waitFor(() => {
      expect(screen.getByTestId("plan-status-badge")).toHaveTextContent("succeeded");
      expect(screen.getByTestId("live-connection-status")).toHaveAttribute(
        "data-state",
        "live"
      );
    });

    expect(screen.getByTestId("kpi-active-riders")).toHaveTextContent("2");
    expect(screen.getByTestId("cairo-map")).toHaveAttribute("data-order-count", "2");
    expect(screen.getByTestId("cairo-map")).toHaveAttribute("data-rider-count", "2");
    expect(screen.getByTestId("cairo-map")).toHaveAttribute("data-route-count", "2");
    expect(screen.getByTestId("forecast-card-unavailable")).toBeInTheDocument();
    expect(screen.getByTestId("map-attribution")).toHaveTextContent(
      /OpenStreetMap contributors/i
    );

    backend.state.orders = [
      makeOrder(ORDER_A, [31.3, 30.06]),
      makeOrder(ORDER_B, [31.4, 30.09]),
      makeOrder(ORDER_C, [31.35, 30.08]),
    ];
    backend.state.plan = makePlan(2, backend.state.orders);
    backend.latest().emit(
      `id: 42\nevent: plan.published\ndata: ${JSON.stringify(makeEvent({ plan_version: 2 }))}\n\n`
    );

    await waitFor(() => {
      expect(screen.getByTestId("cairo-map")).toHaveAttribute("data-order-count", "3");
      expect(screen.getByTestId("plan-card")).toHaveTextContent("v2");
    });
    await waitFor(() => {
      expect(screen.getByTestId("live-event")).toHaveTextContent("plan.published");
    });
    expect(screen.getByTestId("live-event")).toHaveTextContent(/plan v2/);
    expect(screen.getByText(/last-event-id:42/)).toBeInTheDocument();
    expect(screen.getByTestId("live-connection-status")).toHaveAttribute(
      "data-state",
      "live"
    );

    unmount();
  });

  it("shows stale state, then disconnects when snapshot polling fails, and recovers", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-12-21T10:00:00Z"));
    const backend = createBackend();
    const { unmount } = renderLive({
      staleAfterMs: 1_000,
      pollIntervalMs: 5_000,
      reconnectDelayMs: 100,
      maxStreamFailures: 1,
      refreshDebounceMs: 10,
    });

    await flushUi();
    expect(screen.getByTestId("kpi-total-orders")).toHaveTextContent("2");
    expect(screen.getByTestId("live-connection-status")).toHaveAttribute(
      "data-state",
      "live"
    );
    expect(screen.getByTestId("overview-page")).toHaveAttribute("data-stale", "false");

    await advanceUi(1_300);
    expect(screen.getByTestId("live-connection-status")).toHaveAttribute(
      "data-state",
      "stale"
    );
    expect(screen.getByTestId("live-connection-status")).toHaveTextContent("Stale data");
    expect(screen.getByTestId("live-stale-banner")).toHaveTextContent(/stale/i);
    expect(screen.getByTestId("overview-page")).toHaveAttribute("data-stale", "true");

    backend.state.failSnapshot = true;
    backend.latest().close();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    await flushUi();

    expect(screen.getByTestId("live-connection-status")).toHaveAttribute(
      "data-state",
      "disconnected"
    );
    expect(screen.getByTestId("live-connection-status")).toHaveTextContent(
      "Disconnected (stale)"
    );
    expect(screen.getByTestId("live-stale-banner")).toHaveTextContent(/Disconnected/);
    expect(screen.getByTestId("live-stream-error")).toHaveTextContent(
      "snapshot unavailable"
    );

    backend.state.failSnapshot = false;
    await advanceUi(5_000);
    expect(screen.getByTestId("live-connection-status")).toHaveAttribute(
      "data-state",
      "polling"
    );
    expect(screen.queryByTestId("live-stale-banner")).not.toBeInTheDocument();
    expect(screen.queryByTestId("live-stream-error")).not.toBeInTheDocument();
    unmount();
  });

  it("falls back to polling when the stream returns 410 sse_cursor_expired", async () => {
    createBackend({ streamMode: "cursor_expired" });
    const { unmount } = renderLive({ pollIntervalMs: 300 });

    await waitFor(() => {
      expect(screen.getByTestId("live-connection-status")).toHaveAttribute(
        "data-state",
        "polling"
      );
    });
    expect(screen.getByTestId("live-fallback-reason")).toHaveTextContent(/cursor expired/i);
    expect(screen.getByTestId("live-panel-state")).toHaveTextContent(/Polling/);
    expect(screen.getByTestId("kpi-total-orders")).toHaveTextContent("2");

    unmount();
  });

  it("renders a zero-order day without NaN or broken layout", async () => {
    const backend = createBackend({
      orders: [],
      plan: {
        status: "no_plan",
        server_time: "2026-12-21T10:00:00Z",
        plan: null,
      },
      kpis: makeKpis({
        status: "no_data",
        plan_version: null,
        total_orders: 0,
        delivered_orders: 0,
        late_orders: 0,
        on_time_rate: null,
        avg_lateness_s: null,
        total_distance_m: null,
        distance_per_order_m: null,
        rider_utilization: null,
        freshness_status: "missing",
      }),
    });
    const { unmount } = renderLive({ staleAfterMs: 30_000 });

    await waitFor(() => {
      expect(screen.getByTestId("kpi-total-orders")).toHaveTextContent("0");
      expect(screen.getByTestId("kpi-on-time")).toHaveTextContent("—");
      expect(screen.getByTestId("plan-card-empty")).toBeInTheDocument();
      expect(screen.getByTestId("map-empty-state")).toBeInTheDocument();
      expect(screen.getByTestId("live-connection-status")).toHaveAttribute(
        "data-state",
        "live"
      );
    });

    expect(backend.state.orders).toHaveLength(0);
    expect(screen.getByTestId("cairo-map")).toHaveAttribute("data-order-count", "0");
    expect(screen.getByTestId("cairo-map")).toHaveAttribute("data-rider-count", "0");
    expect(screen.getByTestId("cairo-map")).toHaveAttribute("data-route-count", "0");
    expect(screen.getByTestId("kpi-active-riders")).toHaveTextContent("0");
    expect(screen.getByTestId("forecast-card-unavailable")).toBeInTheDocument();
    expect(screen.getByTestId("kpi-cards")).toBeInTheDocument();
    expect(screen.getByTestId("map-selection")).toBeInTheDocument();
    expect(document.body.textContent ?? "").not.toMatch(/NaN|Infinity/);
    expect(document.body.textContent ?? "").not.toMatch(/undefined/);
    unmount();
  });

  it("paginates live orders across cursors and guarantees a non-zero KPI window", async () => {
    const identicalTimestampOrder: OrderResponse = {
      ...makeOrder(ORDER_A, [31.3, 30.06]),
      created_at: "2026-12-21T10:00:00Z",
      promised_by: "2026-12-21T10:00:00Z",
    };
    const kpiWindow = resolveKpiWindow([identicalTimestampOrder]);
    expect(Date.parse(kpiWindow.to_utc)).toBeGreaterThan(Date.parse(kpiWindow.from_utc));

    const originalUrl = globalThis.window.location.href;
    globalThis.history.pushState({}, "", `/overview?mode=live&store_id=${STORE_ID}`);
    try {
      expect(resolveOverviewMode()).toBe("live");
      expect(resolveOverviewStoreId()).toBe(STORE_ID);
    } finally {
      globalThis.history.pushState({}, "", originalUrl);
    }

    const page1Order = makeOrder(ORDER_A, [31.3, 30.06]);
    const page2Order = makeOrder(ORDER_B, [31.4, 30.09]);
    const stream = createControlledStream();
    openStreams.push(stream);

    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url =
        typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
      if (url.includes("/api/v1/stream")) return stream.response;
      if (url.includes("/api/v1/orders")) {
        const parsed = new URL(url);
        if (parsed.searchParams.get("cursor") === "page-2") {
          return jsonResponse({ items: [page2Order], next_cursor: null });
        }
        return jsonResponse({ items: [page1Order], next_cursor: "page-2" });
      }
      if (url.includes("/api/v1/plan/current")) {
        return jsonResponse(makePlan(1, [page1Order, page2Order]));
      }
      if (url.includes("/api/v1/kpis")) {
        return jsonResponse(makeKpis({ total_orders: 2 }));
      }
      throw new Error(`Unexpected request: ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);

    const { unmount } = renderLive({ staleAfterMs: 30_000 });
    await waitFor(() => {
      expect(screen.getByTestId("cairo-map")).toHaveAttribute("data-order-count", "2");
    });
    unmount();
  });

  it("honors ?mode=prototype and ?mode=mock query overrides, renders live 60-min forecast, triggers re-plan, and localizes Arabic RTL", async () => {
    const originalUrl = globalThis.window.location.href;
    try {
      globalThis.history.pushState({}, "", "/overview?mode=prototype");
      expect(resolveOverviewMode()).toBe("prototype");
      globalThis.history.pushState({}, "", "/overview?mode=mock");
      expect(resolveOverviewMode()).toBe("prototype");
      expect(resolveOverviewMode("?mode=live")).toBe("live");
    } finally {
      globalThis.history.pushState({}, "", originalUrl);
    }

    const orders = [makeOrder(ORDER_A, [31.3, 30.06])];
    const basePlanV1 = makePlan(1, orders);
    if (!basePlanV1.plan) {
      throw new Error("Expected v1 plan fixture");
    }
    let currentPlan: PlanCurrentResponse = {
      ...basePlanV1,
      plan: {
        ...basePlanV1.plan,
        solver_name: "nearest_available_rider",
        degraded: true,
        degraded_reason: "heuristic_fallback",
        objective: {
          lateness_s: 0,
          travel_time_s: 300,
          unassigned_count: 1,
          workload_imbalance_s: 0,
          total_cost: 2300000,
        },
      },
    };
    const liveForecast: ForecastResponse = {
      model_version: "lgbm-demand-v1.3",
      generated_at: "2026-12-21T10:00:00Z",
      freshness_status: "fresh",
      buckets: [
        {
          zone_id: "883e628e63fffff",
          h3_resolution: 8,
          bucket_start: "2026-12-21T10:15:00Z",
          horizon_minutes: 15,
          yhat: 16.4,
          yhat_lower: 12.0,
          yhat_upper: 21.0,
        },
      ],
    };
    let replanCalls = 0;
    const stream = createControlledStream();
    openStreams.push(stream);

    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url =
          typeof input === "string"
            ? input
            : input instanceof URL
              ? input.toString()
              : input.url;
        const method = (init?.method ?? "GET").toUpperCase();

        if (url.includes("/api/v1/stream")) return stream.response;
        if (url.includes("/api/v1/auth/me")) {
          return jsonResponse({
            actor_id: "local-demo-dispatcher",
            roles: ["dispatcher"],
            store_ids: null,
            expires_at: "2026-12-22T10:00:00Z",
          });
        }
        if (url.includes("/api/v1/orders")) {
          return jsonResponse({ items: orders, next_cursor: null });
        }
        if (url.includes("/api/v1/plan/current")) {
          return jsonResponse(currentPlan);
        }
        if (url.includes("/api/v1/kpis")) {
          return jsonResponse(makeKpis({ total_orders: 1 }));
        }
        if (url.includes("/api/v1/forecast")) {
          return jsonResponse(liveForecast);
        }
        if (url.includes("/api/v1/plan/replan") && method === "POST") {
          replanCalls += 1;
          const basePlanV2 = makePlan(2, orders);
          if (!basePlanV2.plan) {
            throw new Error("Expected v2 plan fixture");
          }
          currentPlan = {
            ...basePlanV2,
            plan: {
              ...basePlanV2.plan,
              solver_name: "ortools_vrptw",
            },
          };
          return new Response(
            JSON.stringify({
              job_id: "99999999-9999-4999-8999-999999999999",
              status: "queued",
              store_id: STORE_ID,
              expected_plan_version: 1,
            }),
            { status: 202, headers: { "content-type": "application/json" } }
          );
        }
        if (url.includes("/api/v1/jobs/")) {
          return jsonResponse({
            job_id: "99999999-9999-4999-8999-999999999999",
            job_type: "replan",
            store_id: STORE_ID,
            status: "succeeded",
            expected_plan_version: 1,
            result_plan_id: currentPlan.plan?.id ?? null,
            error_code: null,
            error_detail: null,
            attempts: 1,
            created_at: "2026-12-21T10:01:00Z",
            updated_at: "2026-12-21T10:01:01Z",
          });
        }
        throw new Error(`Unexpected request: ${method} ${url}`);
      })
    );

    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false, gcTime: 0 } },
    });
    const first = render(
      <QueryClientProvider client={queryClient}>
        <I18nProvider initialLocale="en">
          <OverviewPage mode="live" liveOptions={{ staleAfterMs: 30_000 }} />
        </I18nProvider>
      </QueryClientProvider>
    );

    await waitFor(() => {
      expect(screen.getByTestId("forecast-table")).toBeInTheDocument();
      expect(screen.getByTestId("plan-card")).toHaveTextContent("Nearest Rider Baseline");
      expect(screen.getByTestId("plan-card")).toHaveTextContent("2,300,000");
      expect(screen.getByTestId("plan-degraded-badge")).toHaveTextContent(
        "Degraded: Heuristic fallback"
      );
    });
    expect(screen.getByTestId("forecast-card")).toHaveTextContent("lgbm-demand-v1.3");
    expect(screen.getByTestId("forecast-table")).toHaveTextContent("16.4");

    fireEvent.click(screen.getByTestId("live-replan-button"));
    await waitFor(() => {
      expect(replanCalls).toBe(1);
      expect(screen.getByTestId("plan-card")).toHaveTextContent("v2");
      expect(screen.getByTestId("plan-card")).toHaveTextContent("OR-Tools VRPTW");
    });
    first.unmount();

    const arClient = new QueryClient({
      defaultOptions: { queries: { retry: false, gcTime: 0 } },
    });
    const rtlView = render(
      <QueryClientProvider client={arClient}>
        <I18nProvider initialLocale="ar">
          <OverviewPage mode="live" liveOptions={{ staleAfterMs: 30_000 }} />
        </I18nProvider>
      </QueryClientProvider>
    );
    await waitFor(() => {
      expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(
        "نظرة عامة على التوزيع"
      );
      expect(screen.getByTestId("kpi-total-orders")).toHaveTextContent("إجمالي الطلبات");
      expect(screen.getByTestId("plan-card")).toHaveTextContent("خطة التوزيع الحالية");
    });
    rtlView.unmount();
  });
});
