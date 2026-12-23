import type { ReactNode } from "react";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import { escapeCsvField } from "../../src/api/csv";
import type {
  AssignmentDTO,
  FieldError,
  OrderResponse,
  PlanCurrentResponse,
  PlanSummaryDTO,
  ProblemDetails,
  RiderResponse,
  UserRole,
  UUID,
} from "../../src/api/types";
import { OrdersPage } from "../../src/features/orders/OrdersPage";
import { exportOrdersToCsv } from "../../src/features/orders/ordersWorkflow";
import { RidersPage } from "../../src/features/riders/RidersPage";
import { exportRidersToCsv } from "../../src/features/riders/ridersWorkflow";
import { I18nProvider } from "../../src/i18n";
import { shortId } from "../../src/lib/format";

const STORE_ID = "550e8400-e29b-41d4-a716-446655440000";
const RIDER_REF = "660e8400-e29b-41d4-a716-446655440099";
const PLAN_ID = "880e8400-e29b-41d4-a716-446655440001";

function orderId(n: number): UUID {
  return `770e8400-e29b-41d4-a716-${String(n).padStart(12, "0")}`;
}

function riderId(n: number): UUID {
  return `660e8400-e29b-41d4-a716-${String(n).padStart(12, "0")}`;
}

function makeOrder(n: number, overrides: Partial<OrderResponse> = {}): OrderResponse {
  const baseTime = Date.UTC(2026, 11, 21, 10, 0, 0);
  const promised = new Date(baseTime + n * 60_000).toISOString();
  return {
    id: orderId(n),
    store_id: STORE_ID,
    customer_location: {
      type: "Point",
      coordinates: [31.3 + n * 0.001, 30.05 + n * 0.001],
    },
    created_at: "2026-12-21T09:45:00Z",
    ready_at: "2026-12-21T09:50:00Z",
    promised_by: promised,
    items: [
      {
        sku: `SKU-${n}`,
        name: `Item ${n}`,
        quantity: 1,
        unit_weight_g: 1000,
      },
    ],
    weight_g: 1000,
    status: "created",
    priority: 2,
    ...overrides,
  };
}

function makeRider(n: number, overrides: Partial<RiderResponse> = {}): RiderResponse {
  return {
    id: riderId(n),
    store_id: STORE_ID,
    vehicle_type: "scooter",
    capacity: { max_orders: 5, max_weight_g: 15000 },
    shift_start: "2026-12-21T08:00:00Z",
    shift_end: "2026-12-21T20:00:00Z",
    status: "available",
    is_busy: false,
    active_orders_count: 0,
    active_weight_g: 0,
    current_location: { type: "Point", coordinates: [31.23, 30.04] },
    active_plan_id: null,
    location_updated_at: "2026-12-21T10:00:00Z",
    ...overrides,
  };
}

function makeAssignment(
  order: UUID,
  rider: UUID,
  version: number,
  slackSeconds = 300
): AssignmentDTO {
  return {
    plan_id: PLAN_ID,
    plan_version: version,
    order_id: order,
    rider_id: rider,
    sequence: 1,
    planned_pickup_at: "2026-12-21T10:05:00Z",
    planned_delivery_at: "2026-12-21T10:25:00Z",
    explanation: {
      marginal_cost_s: 120,
      next_best_rider_id: null,
      slack_s: slackSeconds,
      binding_constraints: [],
    },
  };
}

function makePlanResponse(
  version: number,
  assignments: AssignmentDTO[] = []
): PlanCurrentResponse {
  const plan: PlanSummaryDTO = {
    id: `aaaaaaaa-aaaa-4aaa-8aaa-${String(version).padStart(12, "0")}`,
    store_id: STORE_ID,
    version,
    created_at: "2026-12-21T09:00:00Z",
    trigger: "scheduled",
    status: "succeeded",
    degraded: false,
    degraded_reason: null,
    solver_name: "ortools_cvrptw_v1",
    solver_time_ms: 300,
    input_event_watermark: 10 + version,
    objective: {
      lateness_s: 0,
      travel_time_s: 600,
      unassigned_count: 0,
      workload_imbalance_s: 0,
      total_cost: 1000,
    },
    assignments,
    unassigned_orders: [],
  };
  return {
    status: "succeeded",
    server_time: "2026-12-21T10:00:00Z",
    plan,
  };
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function problemResponse(
  status: number,
  code: string,
  detail: string,
  requestId = "req-test",
  errors: FieldError[] = []
): Response {
  const problem: ProblemDetails = {
    type: "about:blank",
    title: status === 403 ? "Forbidden" : status === 409 ? "Conflict" : "Unprocessable Entity",
    status,
    detail,
    code,
    request_id: requestId,
    errors,
  };
  return new Response(JSON.stringify(problem), {
    status,
    headers: { "content-type": "application/problem+json" },
  });
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

interface RecordedRequest {
  method: string;
  url: string;
  path: string;
  idempotencyKey: string | null;
  contentType: string | null;
  authorization: string | null;
  body: unknown;
}

type RouteHandler = (
  request: RecordedRequest,
  resourceId: string
) => Response | Promise<Response>;

interface BackendState {
  roles: UserRole[];
  orders: OrderResponse[];
  riders: RiderResponse[];
  planVersion: number;
  assignments: AssignmentDTO[];
  paginateOrders: boolean;
  priorityHandler?: RouteHandler;
  availabilityHandler?: RouteHandler;
  capacityHandler?: RouteHandler;
}

function createBackend(initial: Partial<BackendState> = {}) {
  const state: BackendState = {
    roles: initial.roles ?? ["dispatcher"],
    orders: initial.orders ?? [],
    riders: initial.riders ?? [],
    planVersion: initial.planVersion ?? 1,
    assignments: initial.assignments ?? [],
    paginateOrders: initial.paginateOrders ?? false,
    priorityHandler: initial.priorityHandler,
    availabilityHandler: initial.availabilityHandler,
    capacityHandler: initial.capacityHandler,
  };
  const requests: RecordedRequest[] = [];

  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url =
      typeof input === "string"
        ? input
        : input instanceof URL
          ? input.toString()
          : input.url;
    const parsed = new URL(url, "http://localhost");
    const method = (init?.method ?? "GET").toUpperCase();
    const headers = new Headers(init?.headers);
    let body: unknown = null;
    if (typeof init?.body === "string") {
      try {
        body = JSON.parse(init.body);
      } catch {
        body = init.body;
      }
    }
    const request: RecordedRequest = {
      method,
      url,
      path: parsed.pathname,
      idempotencyKey: headers.get("Idempotency-Key"),
      contentType: headers.get("Content-Type"),
      authorization: headers.get("Authorization"),
      body,
    };
    requests.push(request);

    if (parsed.pathname === "/api/v1/auth/me" && method === "GET") {
      return jsonResponse({
        actor_id: "user-test",
        roles: state.roles,
        store_ids: null,
        expires_at: "2099-01-01T00:00:00Z",
      });
    }

    if (parsed.pathname === "/api/v1/orders" && method === "GET") {
      if (!state.paginateOrders) {
        return jsonResponse({ items: state.orders, next_cursor: null });
      }
      const cursor = parsed.searchParams.get("cursor");
      const start = cursor ? Number.parseInt(cursor, 10) : 0;
      const limit = Number.parseInt(parsed.searchParams.get("limit") ?? "200", 10);
      const items = state.orders.slice(start, start + limit);
      const nextStart = start + items.length;
      return jsonResponse({
        items,
        next_cursor: nextStart < state.orders.length ? String(nextStart) : null,
      });
    }

    if (parsed.pathname === "/api/v1/riders" && method === "GET") {
      return jsonResponse({ items: state.riders, next_cursor: null });
    }

    if (parsed.pathname === "/api/v1/plan/current" && method === "GET") {
      return jsonResponse(makePlanResponse(state.planVersion, state.assignments));
    }

    const priorityMatch = parsed.pathname.match(/^\/api\/v1\/orders\/([^/]+)\/priority$/);
    if (priorityMatch && method === "PATCH") {
      const id = decodeURIComponent(priorityMatch[1]);
      if (state.priorityHandler) {
        return state.priorityHandler(request, id);
      }
      const target = state.orders.find((order) => order.id === id);
      if (!target) return problemResponse(404, "not_found", "Order not found");
      const patch = body as { priority: number };
      const updated = { ...target, priority: patch.priority };
      state.orders = state.orders.map((order) => (order.id === id ? updated : order));
      return jsonResponse(updated);
    }

    const availabilityMatch = parsed.pathname.match(
      /^\/api\/v1\/riders\/([^/]+)\/availability$/
    );
    if (availabilityMatch && method === "POST") {
      const id = decodeURIComponent(availabilityMatch[1]);
      if (state.availabilityHandler) {
        return state.availabilityHandler(request, id);
      }
      const target = state.riders.find((rider) => rider.id === id);
      if (!target) return problemResponse(404, "not_found", "Rider not found");
      const patch = body as { status: "available" | "unavailable" };
      const updated = { ...target, status: patch.status };
      state.riders = state.riders.map((rider) => (rider.id === id ? updated : rider));
      return jsonResponse(updated);
    }

    const capacityMatch = parsed.pathname.match(/^\/api\/v1\/riders\/([^/]+)\/capacity$/);
    if (capacityMatch && method === "PATCH") {
      const id = decodeURIComponent(capacityMatch[1]);
      if (state.capacityHandler) {
        return state.capacityHandler(request, id);
      }
      const target = state.riders.find((rider) => rider.id === id);
      if (!target) return problemResponse(404, "not_found", "Rider not found");
      const patch = body as { capacity: RiderResponse["capacity"] };
      const updated = { ...target, capacity: { ...patch.capacity } };
      state.riders = state.riders.map((rider) => (rider.id === id ? updated : rider));
      return jsonResponse(updated);
    }

    throw new Error(`Unexpected request: ${method} ${url}`);
  });

  vi.stubGlobal("fetch", fetchMock);
  return { state, requests, fetchMock };
}

function renderWithProviders(ui: ReactNode, locale: "en" | "ar" = "en") {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false, gcTime: 0 },
      mutations: { retry: false },
    },
  });
  const view = render(
    <QueryClientProvider client={queryClient}>
      <I18nProvider initialLocale={locale}>{ui}</I18nProvider>
    </QueryClientProvider>
  );
  return { ...view, queryClient };
}

async function waitForDispatcherPill(testId: "orders-role-pill" | "riders-role-pill") {
  await waitFor(() => {
    expect(screen.getByTestId(testId)).toHaveAttribute("data-can-dispatch", "true");
  });
}

function visibleOrderIds(): string[] {
  return Array.from(
    screen.getByTestId("orders-table").querySelectorAll("tbody tr")
  ).map((row) => row.getAttribute("data-order-id") ?? "");
}

function visibleRiderIds(): string[] {
  return Array.from(
    screen.getByTestId("riders-table").querySelectorAll("tbody tr")
  ).map((row) => row.getAttribute("data-rider-id") ?? "");
}

function parseCsv(csv: string): string[][] {
  const rows: string[][] = [];
  let row: string[] = [];
  let field = "";
  let inQuotes = false;
  for (let index = 0; index < csv.length; index += 1) {
    const char = csv[index];
    if (inQuotes) {
      if (char === '"') {
        if (csv[index + 1] === '"') {
          field += '"';
          index += 1;
        } else {
          inQuotes = false;
        }
      } else {
        field += char;
      }
    } else if (char === '"') {
      inQuotes = true;
    } else if (char === ",") {
      row.push(field);
      field = "";
    } else if (char === "\n") {
      row.push(field);
      field = "";
      rows.push(row);
      row = [];
    } else {
      field += char;
    }
  }
  row.push(field);
  rows.push(row);
  return rows;
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  localStorage.clear();
  document.documentElement.lang = "en";
  document.documentElement.dir = "ltr";
});

describe("U03 Orders and riders workflows", () => {
  it("hides enabled mutation controls for viewers on both workflows", async () => {
    const order = makeOrder(1, { priority: 2 });
    const rider = makeRider(1, {
      is_busy: true,
      active_orders_count: 2,
      active_weight_g: 4500,
    });
    const backend = createBackend({
      roles: ["viewer"],
      orders: [order],
      riders: [rider],
      planVersion: 3,
    });

    const ordersView = renderWithProviders(<OrdersPage />);
    await screen.findByTestId("orders-table");
    await waitFor(() => {
      expect(screen.getByTestId("orders-role-pill")).toHaveAttribute(
        "data-can-dispatch",
        "false"
      );
    });
    expect(screen.getByTestId("orders-role-pill")).toHaveTextContent(/viewer/i);
    fireEvent.click(screen.getByTestId(`inspect-order-${shortId(order.id)}`));
    const drawer = await screen.findByTestId("order-detail-drawer");
    expect(within(drawer).getByTestId("order-priority-value")).toHaveTextContent("P2");
    expect(within(drawer).queryByTestId("order-priority-increase")).not.toBeInTheDocument();
    expect(within(drawer).queryByTestId("order-priority-decrease")).not.toBeInTheDocument();
    expect(within(drawer).queryByTestId("order-priority-confirm")).not.toBeInTheDocument();
    expect(within(drawer).getByTestId("order-priority-readonly")).toBeInTheDocument();
    ordersView.unmount();

    const ridersView = renderWithProviders(<RidersPage />);
    await screen.findByTestId("riders-table");
    await waitFor(() => {
      expect(screen.getByTestId("riders-role-pill")).toHaveAttribute(
        "data-can-dispatch",
        "false"
      );
    });
    const row = screen.getByTestId("rider-row-001");
    expect(within(row).queryByTestId("rider-toggle-001")).not.toBeInTheDocument();
    expect(within(row).queryByTestId("rider-edit-001")).not.toBeInTheDocument();
    expect(screen.getByTestId("riders-readonly-chip")).toBeInTheDocument();
    fireEvent.click(within(row).getByTestId("rider-details-001"));
    expect(await screen.findByTestId("rider-detail-drawer")).toBeInTheDocument();
    expect(backend.requests.filter((request) => request.method !== "GET")).toHaveLength(0);
    ridersView.unmount();
  });

  it("sends a confirmed order priority PATCH with plan version, headers, and pending/confirmed states", async () => {
    const order = makeOrder(1, { priority: 2 });
    const gate = deferred<boolean>();
    const backend = createBackend({ orders: [order], planVersion: 3 });
    backend.state.priorityHandler = async (request, id) => {
      await gate.promise;
      const patch = request.body as { priority: number };
      const updated = { ...order, priority: patch.priority };
      backend.state.orders = backend.state.orders.map((item) =>
        item.id === id ? updated : item
      );
      return jsonResponse(updated);
    };

    renderWithProviders(<OrdersPage />);
    await screen.findByTestId("orders-table");
    await waitForDispatcherPill("orders-role-pill");
    fireEvent.click(screen.getByTestId(`inspect-order-${shortId(order.id)}`));
    const drawer = await screen.findByTestId("order-detail-drawer");
    const row = screen.getByTestId(`order-row-${shortId(order.id)}`);

    fireEvent.click(within(drawer).getByTestId("order-priority-increase"));
    const confirm = within(drawer).getByTestId("order-priority-confirm");
    expect(confirm).toBeEnabled();
    fireEvent.click(confirm);

    const pending = await within(drawer).findByTestId("order-priority-status");
    expect(pending).toHaveAttribute("data-state", "pending");
    expect(pending).toHaveTextContent("Pending confirmation...");
    expect(confirm).toBeDisabled();
    expect(within(drawer).getByTestId("order-priority-value")).toHaveTextContent("P2");
    expect(within(row).getByText("P2")).toBeInTheDocument();
    expect(within(row).queryByText("P3")).not.toBeInTheDocument();

    await waitFor(() => {
      expect(
        backend.requests.some(
          (request) =>
            request.method === "PATCH" &&
            request.path === `/api/v1/orders/${order.id}/priority`
        )
      ).toBe(true);
    });
    const patchRequest = backend.requests.find(
      (request) => request.method === "PATCH"
    );
    expect(patchRequest).toBeDefined();
    expect(patchRequest?.contentType).toContain("application/json");
    expect(patchRequest?.idempotencyKey).toMatch(/^order-priority:order-/);
    expect(patchRequest?.body).toEqual({ expected_plan_version: 3, priority: 3 });

    gate.resolve(true);
    await waitFor(() => {
      expect(within(drawer).getByTestId("order-priority-status")).toHaveAttribute(
        "data-state",
        "confirmed"
      );
    });
    expect(within(drawer).getByTestId("order-priority-status")).toHaveTextContent(
      "Confirmed: priority P3"
    );
    expect(within(drawer).getByTestId("order-priority-value")).toHaveTextContent("P3");
    expect(within(row).getByText("P3")).toBeInTheDocument();
  });

  it("surfaces stale plan conflicts on order priority without corrupting local state and reloads the plan", async () => {
    const order = makeOrder(1, { priority: 2 });
    const backend = createBackend({ orders: [order], planVersion: 3 });
    backend.state.priorityHandler = () =>
      problemResponse(
        409,
        "stale_plan_version",
        "Plan version 4 is current; expected 3.",
        "req-stale-order"
      );

    renderWithProviders(<OrdersPage />);
    await screen.findByTestId("orders-table");
    await waitForDispatcherPill("orders-role-pill");
    fireEvent.click(screen.getByTestId(`inspect-order-${shortId(order.id)}`));
    const drawer = await screen.findByTestId("order-detail-drawer");
    const row = screen.getByTestId(`order-row-${shortId(order.id)}`);

    fireEvent.click(within(drawer).getByTestId("order-priority-increase"));
    fireEvent.click(within(drawer).getByTestId("order-priority-confirm"));

    const banner = await screen.findByTestId("order-stale-plan-banner");
    expect(banner).toHaveTextContent("Plan version changed");
    expect(within(banner).getByTestId("order-reload-plan-button")).toHaveTextContent(
      "Reload latest plan"
    );
    expect(within(drawer).getByTestId("order-priority-error")).toHaveTextContent(
      "Plan version 4 is current; expected 3."
    );
    expect(within(drawer).getByTestId("order-priority-status")).toHaveAttribute(
      "data-state",
      "error"
    );
    expect(within(drawer).getByTestId("order-priority-value")).toHaveTextContent("P2");
    expect(within(row).getByText("P2")).toBeInTheDocument();
    expect(within(row).queryByText("P3")).not.toBeInTheDocument();
    expect(within(drawer).getByTestId("order-priority-confirm")).toBeDisabled();

    backend.state.planVersion = 4;
    backend.state.priorityHandler = async (request, id) => {
      const patch = request.body as { priority: number };
      const updated = { ...order, priority: patch.priority };
      backend.state.orders = backend.state.orders.map((item) =>
        item.id === id ? updated : item
      );
      return jsonResponse(updated);
    };

    fireEvent.click(within(banner).getByTestId("order-reload-plan-button"));
    await waitFor(() => {
      expect(screen.queryByTestId("order-stale-plan-banner")).not.toBeInTheDocument();
    });

    fireEvent.click(within(drawer).getByTestId("order-priority-increase"));
    fireEvent.click(within(drawer).getByTestId("order-priority-confirm"));
    await waitFor(() => {
      expect(within(drawer).getByTestId("order-priority-status")).toHaveAttribute(
        "data-state",
        "confirmed"
      );
    });
    const patchRequests = backend.requests.filter(
      (request) => request.method === "PATCH"
    );
    expect(patchRequests).toHaveLength(2);
    expect(patchRequests[0].body).toEqual({ expected_plan_version: 3, priority: 3 });
    expect(patchRequests[1].body).toEqual({ expected_plan_version: 4, priority: 3 });
    expect(within(drawer).getByTestId("order-priority-value")).toHaveTextContent("P3");
  });

  it("confirms rider availability with a reason, recovers from a stale plan, and keeps failed state unchanged", async () => {
    const rider = makeRider(1, {
      is_busy: true,
      active_orders_count: 2,
      active_weight_g: 4500,
      active_plan_id: PLAN_ID,
    });
    const gate = deferred<boolean>();
    let availabilityCalls = 0;
    const backend = createBackend({ riders: [rider], planVersion: 2 });
    backend.state.availabilityHandler = async (request, id) => {
      availabilityCalls += 1;
      if (availabilityCalls === 1) {
        return problemResponse(
          409,
          "stale_plan_version",
          "Plan version 3 is current; expected 2.",
          "req-stale-rider"
        );
      }
      await gate.promise;
      const patch = request.body as {
        status: "available" | "unavailable";
        expected_plan_version: number;
      };
      const updated = { ...rider, status: patch.status };
      backend.state.riders = backend.state.riders.map((item) =>
        item.id === id ? updated : item
      );
      return jsonResponse(updated);
    };

    renderWithProviders(<RidersPage />);
    await screen.findByTestId("riders-table");
    await waitForDispatcherPill("riders-role-pill");
    const row = screen.getByTestId("rider-row-001");
    expect(within(row).getByText("available")).toBeInTheDocument();

    fireEvent.click(within(row).getByTestId("rider-toggle-001"));
    const modal = await screen.findByTestId("riders-availability-modal");
    fireEvent.change(within(modal).getByTestId("rider-availability-reason"), {
      target: { value: "Heavy rain" },
    });
    fireEvent.click(within(modal).getByTestId("rider-availability-confirm"));

    const banner = await screen.findByTestId("rider-stale-plan-banner");
    expect(banner).toHaveTextContent("Plan version changed");
    expect(within(modal).getByTestId("rider-availability-error")).toHaveTextContent(
      "Plan version 3 is current; expected 2."
    );
    expect(within(modal).getByTestId("rider-availability-status")).toHaveAttribute(
      "data-state",
      "error"
    );
    expect(within(row).getByText("available")).toBeInTheDocument();
    expect(within(row).queryByText("unavailable")).not.toBeInTheDocument();
    expect(within(modal).getByTestId("rider-availability-confirm")).toBeDisabled();

    const firstRequest = backend.requests.find((request) => request.method === "POST");
    expect(firstRequest?.path).toBe(`/api/v1/riders/${rider.id}/availability`);
    expect(firstRequest?.idempotencyKey).toMatch(/^rider-availability:rider-/);
    expect(firstRequest?.body).toEqual({
      expected_plan_version: 2,
      status: "unavailable",
      reason: "Heavy rain",
    });

    backend.state.planVersion = 3;
    fireEvent.click(within(banner).getByTestId("rider-reload-plan-button"));
    await waitFor(() => {
      expect(screen.queryByTestId("rider-stale-plan-banner")).not.toBeInTheDocument();
    });
    await waitFor(() => {
      expect(within(modal).getByTestId("rider-availability-confirm")).toBeEnabled();
    });

    fireEvent.click(within(modal).getByTestId("rider-availability-confirm"));
    const pending = await within(modal).findByTestId("rider-availability-status");
    expect(pending).toHaveAttribute("data-state", "pending");
    expect(within(row).getByText("available")).toBeInTheDocument();

    gate.resolve(true);
    await waitFor(() => {
      expect(within(modal).getByTestId("rider-availability-status")).toHaveAttribute(
        "data-state",
        "confirmed"
      );
    });
    expect(within(modal).getByTestId("rider-availability-status")).toHaveTextContent(
      "Availability updated"
    );
    expect(within(row).getByText("unavailable")).toBeInTheDocument();
    const postRequests = backend.requests.filter((request) => request.method === "POST");
    expect(postRequests).toHaveLength(2);
    expect(postRequests[1].body).toEqual({
      expected_plan_version: 3,
      status: "unavailable",
      reason: "Heavy rain",
    });
    expect(postRequests[1].idempotencyKey).not.toBe(postRequests[0].idempotencyKey);

    fireEvent.click(within(modal).getByTestId("rider-availability-cancel"));
    expect(screen.queryByTestId("riders-availability-modal")).not.toBeInTheDocument();
  });

  it("validates rider capacity locally and surfaces capacity_exceeded without corrupting state", async () => {
    const rider = makeRider(1, {
      is_busy: true,
      active_orders_count: 2,
      active_weight_g: 4500,
      capacity: { max_orders: 5, max_weight_g: 15000 },
    });
    const gate = deferred<boolean>();
    let capacityCalls = 0;
    const backend = createBackend({ riders: [rider], planVersion: 2 });
    backend.state.capacityHandler = async (request, id) => {
      capacityCalls += 1;
      if (capacityCalls === 1) {
        return problemResponse(
          409,
          "capacity_exceeded",
          "Requested capacity is below current active load.",
          "req-capacity-1"
        );
      }
      await gate.promise;
      const patch = request.body as {
        capacity: { max_orders: number; max_weight_g: number };
      };
      const updated = { ...rider, capacity: { ...patch.capacity } };
      backend.state.riders = backend.state.riders.map((item) =>
        item.id === id ? updated : item
      );
      return jsonResponse(updated);
    };

    renderWithProviders(<RidersPage />);
    await screen.findByTestId("riders-table");
    await waitForDispatcherPill("riders-role-pill");
    const row = screen.getByTestId("rider-row-001");
    fireEvent.click(within(row).getByTestId("rider-edit-001"));
    const modal = await screen.findByTestId("capacity-modal");

    fireEvent.change(within(modal).getByTestId("capacity-orders-input"), {
      target: { value: "1" },
    });
    fireEvent.submit(modal);
    expect(
      within(modal).getByText("Max orders cannot be below the current active load (2).")
    ).toBeInTheDocument();
    expect(backend.requests.some((request) => request.method === "PATCH")).toBe(false);

    fireEvent.change(within(modal).getByTestId("capacity-orders-input"), {
      target: { value: "6" },
    });
    fireEvent.change(within(modal).getByTestId("capacity-weight-input"), {
      target: { value: "1000" },
    });
    fireEvent.submit(modal);
    expect(
      within(modal).getByText(/Max weight cannot be below the current active load/)
    ).toBeInTheDocument();
    expect(backend.requests.some((request) => request.method === "PATCH")).toBe(false);

    fireEvent.change(within(modal).getByTestId("capacity-weight-input"), {
      target: { value: "16000" },
    });
    fireEvent.submit(modal);

    const conflict = await screen.findByTestId("capacity-conflict-banner");
    expect(conflict).toHaveTextContent("Capacity exceeded");
    expect(conflict).toHaveTextContent("Requested capacity is below current active load.");
    expect(within(modal).getByTestId("capacity-status")).toHaveAttribute(
      "data-state",
      "error"
    );
    expect(within(row).getByText("2/5")).toBeInTheDocument();
    expect(within(row).queryByText("2/6")).not.toBeInTheDocument();
    expect(within(row).getByText(/15 kg/)).toBeInTheDocument();
    expect(within(row).queryByText(/16 kg/)).not.toBeInTheDocument();

    const patchRequests = backend.requests.filter((request) => request.method === "PATCH");
    expect(patchRequests).toHaveLength(1);
    expect(patchRequests[0].path).toBe(`/api/v1/riders/${rider.id}/capacity`);
    expect(patchRequests[0].idempotencyKey).toMatch(/^rider-capacity:rider-/);
    expect(patchRequests[0].body).toEqual({
      expected_plan_version: 2,
      capacity: { max_orders: 6, max_weight_g: 16000 },
    });

    fireEvent.click(within(modal).getByTestId("capacity-save-button"));
    await waitFor(() => {
      expect(within(modal).getByTestId("capacity-status")).toHaveAttribute(
        "data-state",
        "pending"
      );
    });
    expect(within(row).getByText("2/5")).toBeInTheDocument();

    gate.resolve(true);
    await waitFor(() => {
      expect(within(modal).getByTestId("capacity-status")).toHaveAttribute(
        "data-state",
        "confirmed"
      );
    });
    expect(within(modal).getByTestId("capacity-status")).toHaveTextContent(
      "Capacity updated"
    );
    expect(within(row).getByText("2/6")).toBeInTheDocument();
    expect(within(row).getByText(/16 kg/)).toBeInTheDocument();
    const allPatchRequests = backend.requests.filter(
      (request) => request.method === "PATCH"
    );
    expect(allPatchRequests).toHaveLength(2);
    expect(allPatchRequests[1].idempotencyKey).toBe(allPatchRequests[0].idempotencyKey);
  });

  it("searches, filters, and sorts orders and riders", async () => {
    const orders: OrderResponse[] = [
      makeOrder(1, {
        status: "created",
        priority: 1,
        weight_g: 500,
        promised_by: "2026-12-21T10:15:00Z",
        store_id: "store-cairo-nasr",
        items: [{ sku: "ALPHA-1", name: "Milk", quantity: 1, unit_weight_g: 500 }],
      }),
      makeOrder(2, {
        status: "created",
        priority: 3,
        weight_g: 3000,
        promised_by: "2026-12-21T10:20:00Z",
        items: [{ sku: "BETA-2", name: "Bread", quantity: 1, unit_weight_g: 3000 }],
      }),
      makeOrder(3, {
        status: "delivered",
        priority: 1,
        weight_g: 1000,
        promised_by: "2026-12-21T10:10:00Z",
        items: [{ sku: "GAMMA-3", name: "Rice", quantity: 1, unit_weight_g: 1000 }],
      }),
      makeOrder(4, {
        status: "accepted",
        priority: 2,
        weight_g: 2000,
        promised_by: "2026-12-21T10:05:00Z",
        items: [{ sku: "DELTA-4", name: "Dates", quantity: 1, unit_weight_g: 2000 }],
      }),
    ];
    const assignments: AssignmentDTO[] = [
      makeAssignment(orderId(3), riderId(1), 1),
      makeAssignment(orderId(4), riderId(2), 1),
    ];
    const backend = createBackend({ orders, assignments, planVersion: 1 });

    const ordersView = renderWithProviders(<OrdersPage />);
    await screen.findByTestId("orders-table");
    await waitForDispatcherPill("orders-role-pill");

    expect(visibleOrderIds()).toEqual([
      orderId(4),
      orderId(3),
      orderId(1),
      orderId(2),
    ]);

    const search = screen.getByTestId("orders-search");
    fireEvent.change(search, { target: { value: "00000003" } });
    expect(visibleOrderIds()).toEqual([orderId(3)]);
    fireEvent.change(search, { target: { value: "BETA-2" } });
    expect(visibleOrderIds()).toEqual([orderId(2)]);
    fireEvent.change(search, { target: { value: "nasr" } });
    expect(visibleOrderIds()).toEqual([orderId(1)]);
    fireEvent.change(search, { target: { value: "" } });

    fireEvent.change(screen.getByTestId("orders-status-filter"), {
      target: { value: "delivered" },
    });
    expect(visibleOrderIds()).toEqual([orderId(3)]);
    fireEvent.change(screen.getByTestId("orders-status-filter"), {
      target: { value: "all" },
    });

    fireEvent.change(screen.getByTestId("orders-priority-filter"), {
      target: { value: "high" },
    });
    expect(visibleOrderIds()).toEqual([orderId(2)]);
    fireEvent.change(screen.getByTestId("orders-priority-filter"), {
      target: { value: "all" },
    });

    fireEvent.change(screen.getByTestId("orders-risk-filter"), {
      target: { value: "high" },
    });
    expect(visibleOrderIds()).toEqual([orderId(2)]);
    fireEvent.change(screen.getByTestId("orders-risk-filter"), {
      target: { value: "low" },
    });
    expect(visibleOrderIds()).toEqual([orderId(3)]);
    fireEvent.change(screen.getByTestId("orders-risk-filter"), {
      target: { value: "medium" },
    });
    expect(visibleOrderIds()).toEqual([orderId(4), orderId(1)]);

    fireEvent.click(screen.getByTestId("orders-reset-filters"));
    expect(visibleOrderIds()).toHaveLength(4);

    fireEvent.click(screen.getByTestId("orders-sort-promised_by"));
    expect(visibleOrderIds()).toEqual([
      orderId(2),
      orderId(1),
      orderId(3),
      orderId(4),
    ]);
    fireEvent.click(screen.getByTestId("orders-sort-priority"));
    expect(visibleOrderIds()).toEqual([
      orderId(1),
      orderId(3),
      orderId(4),
      orderId(2),
    ]);
    fireEvent.click(screen.getByTestId("orders-sort-priority"));
    expect(visibleOrderIds()).toEqual([
      orderId(2),
      orderId(4),
      orderId(1),
      orderId(3),
    ]);
    fireEvent.click(screen.getByTestId("orders-sort-weight_g"));
    expect(visibleOrderIds()).toEqual([
      orderId(1),
      orderId(3),
      orderId(4),
      orderId(2),
    ]);
    fireEvent.click(screen.getByTestId("orders-sort-status"));
    expect(visibleOrderIds()).toEqual([
      orderId(1),
      orderId(2),
      orderId(4),
      orderId(3),
    ]);
    ordersView.unmount();

    const riders: RiderResponse[] = [
      makeRider(1, {
        status: "available",
        vehicle_type: "scooter",
        is_busy: true,
        active_orders_count: 2,
        active_weight_g: 4500,
      }),
      makeRider(2, { status: "available", vehicle_type: "motorbike" }),
      makeRider(3, {
        status: "unavailable",
        vehicle_type: "bicycle",
        active_orders_count: 1,
        active_weight_g: 1200,
      }),
      makeRider(4, { status: "offline", vehicle_type: "car" }),
    ];
    backend.state.riders = riders;
    const ridersView = renderWithProviders(<RidersPage />);
    await screen.findByTestId("riders-table");
    await waitForDispatcherPill("riders-role-pill");
    expect(visibleRiderIds()).toEqual([riderId(1), riderId(2), riderId(3), riderId(4)]);

    const riderSearch = screen.getByTestId("riders-search");
    fireEvent.change(riderSearch, { target: { value: "motorbike" } });
    expect(visibleRiderIds()).toEqual([riderId(2)]);
    fireEvent.change(riderSearch, { target: { value: "offline" } });
    expect(visibleRiderIds()).toEqual([riderId(4)]);
    fireEvent.change(riderSearch, { target: { value: "" } });

    fireEvent.change(screen.getByTestId("riders-status-filter"), {
      target: { value: "unavailable" },
    });
    expect(visibleRiderIds()).toEqual([riderId(3)]);
    fireEvent.change(screen.getByTestId("riders-status-filter"), {
      target: { value: "all" },
    });

    fireEvent.change(screen.getByTestId("riders-vehicle-filter"), {
      target: { value: "bicycle" },
    });
    expect(visibleRiderIds()).toEqual([riderId(3)]);
    fireEvent.change(screen.getByTestId("riders-vehicle-filter"), {
      target: { value: "car" },
    });
    fireEvent.change(screen.getByTestId("riders-status-filter"), {
      target: { value: "available" },
    });
    expect(screen.getByTestId("riders-filter-empty")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("riders-reset-filters"));
    expect(visibleRiderIds()).toHaveLength(4);

    fireEvent.click(screen.getByTestId("riders-sort-vehicle_type"));
    expect(visibleRiderIds()).toEqual([riderId(3), riderId(4), riderId(2), riderId(1)]);
    fireEvent.click(screen.getByTestId("riders-sort-active_orders_count"));
    expect(visibleRiderIds()).toEqual([riderId(2), riderId(4), riderId(3), riderId(1)]);
    fireEvent.click(screen.getByTestId("riders-sort-active_orders_count"));
    expect(visibleRiderIds()).toEqual([riderId(1), riderId(3), riderId(2), riderId(4)]);
    ridersView.unmount();
  });

  it("escapes CSV fields and neutralizes spreadsheet formula prefixes for safe exports", () => {
    expect(escapeCsvField("=SUM(A1)")).toBe("'=SUM(A1)");
    expect(escapeCsvField("+1")).toBe("'+1");
    expect(escapeCsvField("-1")).toBe("'-1");
    expect(escapeCsvField("@cmd")).toBe("'@cmd");
    expect(escapeCsvField('a,b')).toBe('"a,b"');
    expect(escapeCsvField('a"b')).toBe('"a""b"');
    expect(escapeCsvField("a\nb")).toBe('"a\nb"');

    const maliciousOrder = makeOrder(9, {
      id: "=1+1",
      store_id: '+store,"quoted"\nline',
      items: [
        {
          sku: "-sku",
          name: '=HYPERLINK("http://evil","click")',
          quantity: 1,
          unit_weight_g: 100,
        },
        { sku: "@sku", name: "line1\nline2", quantity: 2, unit_weight_g: 50 },
      ],
      weight_g: 200,
    });
    const secondOrder = makeOrder(10, { id: "-order", store_id: "@store" });

    const orderRows = parseCsv(exportOrdersToCsv([maliciousOrder, secondOrder]));
    expect(orderRows[0][0]).toBe("id");
    const firstOrderCells = orderRows[1];
    expect(firstOrderCells[0]).toBe("'=1+1");
    expect(firstOrderCells[1]).toBe('\'+store,"quoted"\nline');
    expect(firstOrderCells[9]).toContain("'-sku x1");
    expect(firstOrderCells[9]).toContain('=HYPERLINK("http://evil","click")');
    expect(firstOrderCells[9]).toContain("@sku x2 (line1\nline2)");
    const secondOrderCells = orderRows[2];
    expect(secondOrderCells[0]).toBe("'-order");
    expect(secondOrderCells[1]).toBe("'@store");

    const riderA = makeRider(7, { id: "=rider", store_id: "+store" });
    const riderB = makeRider(8, { id: "-rider", store_id: "@store" });
    const riderRows = parseCsv(exportRidersToCsv([riderA, riderB]));
    expect(riderRows[0][0]).toBe("id");
    expect(riderRows[1][0]).toBe("'=rider");
    expect(riderRows[1][1]).toBe("'+store");
    expect(riderRows[2][0]).toBe("'-rider");
    expect(riderRows[2][1]).toBe("'@store");
  });

  it("renders 500+ orders with pagination, Arabic RTL copy, and truncated long names", async () => {
    const longArabicName = "منتج طويل جداً ".repeat(8).trim();
    const longEnglishName = "Extra long English product name ".repeat(6).trim();
    const orders = Array.from({ length: 520 }, (_, index) => {
      const n = index + 1;
      if (n === 1) {
        return makeOrder(n, {
          items: [
            { sku: "LONG-AR", name: longArabicName, quantity: 1, unit_weight_g: 500 },
            { sku: "LONG-EN", name: longEnglishName, quantity: 2, unit_weight_g: 250 },
          ],
          weight_g: 1000,
        });
      }
      return makeOrder(n);
    });
    const backend = createBackend({
      roles: ["dispatcher"],
      orders,
      planVersion: 1,
      paginateOrders: true,
    });

    const ordersView = renderWithProviders(<OrdersPage />, "ar");
    await screen.findByTestId("orders-table");
    await waitForDispatcherPill("orders-role-pill");
    await waitFor(() => {
      expect(screen.getByTestId("orders-pagination-info")).toHaveTextContent("520");
    });

    expect(document.documentElement.lang).toBe("ar");
    expect(document.documentElement.dir).toBe("rtl");
    expect(screen.getByRole("heading", { name: "الطلبات" })).toBeInTheDocument();
    expect(screen.getByTestId("orders-pagination-page")).toHaveTextContent(
      "الصفحة 1 من 21"
    );

    const table = screen.getByTestId("orders-table");
    expect(table.querySelectorAll("tbody tr")).toHaveLength(25);
    expect(visibleOrderIds()[0]).toBe(orderId(1));
    expect(
      backend.requests.filter((request) => request.path === "/api/v1/orders")
    ).toHaveLength(3);

    fireEvent.click(screen.getByTestId(`inspect-order-${shortId(orderId(1))}`));
    const drawer = await screen.findByTestId("order-detail-drawer");
    const arabicItem = within(drawer).getByTestId("order-item-name-LONG-AR");
    expect(arabicItem).toHaveAttribute("dir", "auto");
    expect(arabicItem).toHaveAttribute("title", longArabicName);
    expect(arabicItem.style.overflow).toBe("hidden");
    expect(arabicItem.style.textOverflow).toBe("ellipsis");
    expect(arabicItem.style.whiteSpace).toBe("nowrap");
    const englishItem = within(drawer).getByTestId("order-item-name-LONG-EN");
    expect(englishItem).toHaveAttribute("title", longEnglishName);
    expect(englishItem.style.overflow).toBe("hidden");
    expect(englishItem.style.textOverflow).toBe("ellipsis");
    fireEvent.click(screen.getByTestId("order-detail-close"));

    fireEvent.click(screen.getByTestId("orders-pagination-next"));
    await waitFor(() => {
      expect(screen.getByTestId("orders-pagination-page")).toHaveTextContent(
        "الصفحة 2 من 21"
      );
    });
    expect(visibleOrderIds()).toHaveLength(25);
    expect(visibleOrderIds()[0]).toBe(orderId(26));
    ordersView.unmount();

    const rider = makeRider(1, {
      is_busy: true,
      active_orders_count: 2,
      active_weight_g: 4500,
      active_plan_id: PLAN_ID,
    });
    backend.state.riders = [rider];
    const ridersView = renderWithProviders(<RidersPage />, "ar");
    await screen.findByTestId("riders-table");
    await waitFor(() => {
      expect(document.documentElement.dir).toBe("rtl");
    });
    expect(screen.getByRole("heading", { name: "المناديب" })).toBeInTheDocument();
    expect(screen.getByTestId("riders-table")).toHaveTextContent("المندوب");
    const riderRow = screen.getByTestId("rider-row-001");
    const identity = within(riderRow).getByTitle(rider.id);
    expect(identity.style.overflow).toBe("hidden");
    expect(identity.style.textOverflow).toBe("ellipsis");
    expect(identity.style.whiteSpace).toBe("nowrap");
    ridersView.unmount();

    expect(RIDER_REF.length).toBeGreaterThan(0);
  });
});
