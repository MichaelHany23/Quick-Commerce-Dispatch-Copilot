import type { ReactNode } from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type {
  AssignmentDTO,
  OrderResponse,
  RiderResponse,
  UUID,
} from "../../src/api/types";
import { mockData, setMockScenario } from "../../src/api/mock-adapter";
import { MapCanvas } from "../../src/features/map/MapCanvas";
import {
  buildMapGeometry,
  clusterMapPoints,
  filterGeometryToViewport,
  filterPointsInViewport,
  MAP_HEIGHT,
  MAP_WIDTH,
} from "../../src/features/map/mapGeometry";
import { OverviewPage } from "../../src/features/overview/OverviewPage";
import { buildReplaySteps } from "../../src/features/overview/overviewModel";
import { ar, en, I18nProvider, type Locale } from "../../src/i18n";

const STORE_ID = "11111111-1111-4111-8111-111111111111";
const ORDER_A = "770e8400-e29b-41d4-a716-446655440001";
const ORDER_B = "770e8400-e29b-41d4-a716-446655440002";
const RIDER_A = "660e8400-e29b-41d4-a716-446655440001";

function makeOrder(id: string, coordinates: [number, number]): OrderResponse {
  return {
    id,
    store_id: STORE_ID,
    customer_location: { type: "Point", coordinates },
    created_at: "2026-12-13T10:00:00Z",
    ready_at: "2026-12-13T10:05:00Z",
    promised_by: "2026-12-13T10:30:00Z",
    items: [{ sku: "sku-1", name: "Milk", quantity: 1, unit_weight_g: 1000 }],
    weight_g: 1000,
    status: "created",
    priority: 2,
  };
}

function makeRider(id: string, coordinates: [number, number]): RiderResponse {
  return {
    id,
    store_id: STORE_ID,
    vehicle_type: "scooter",
    capacity: { max_orders: 4, max_weight_g: 8000 },
    shift_start: "2026-12-13T08:00:00Z",
    shift_end: "2026-12-13T16:00:00Z",
    status: "available",
    is_busy: false,
    active_orders_count: 0,
    active_weight_g: 0,
    current_location: { type: "Point", coordinates },
    active_plan_id: null,
    location_updated_at: "2026-12-13T10:00:00Z",
  };
}

function makeAssignment(orderId: UUID, riderId: UUID, sequence: number): AssignmentDTO {
  return {
    plan_id: "plan-1",
    plan_version: 1,
    order_id: orderId,
    rider_id: riderId,
    sequence,
    planned_pickup_at: "2026-12-13T10:10:00Z",
    planned_delivery_at: "2026-12-13T10:20:00Z",
    explanation: {
      marginal_cost_s: 120,
      next_best_rider_id: null,
      slack_s: 300,
      binding_constraints: ["time_window"],
    },
  };
}

function buildLargeFixture() {
  const orders: OrderResponse[] = Array.from({ length: 1_500 }, (_, index) =>
    makeOrder(`770e8400-e29b-41d4-a716-${String(index + 1).padStart(12, "0")}`, [
      31.2 + (index % 50) * 0.004,
      30.0 + Math.floor(index / 50) * 0.003,
    ])
  );
  const riders: RiderResponse[] = Array.from({ length: 60 }, (_, index) =>
    makeRider(`660e8400-e29b-41d4-a716-${String(index + 1).padStart(12, "0")}`, [
      31.21 + (index % 10) * 0.015,
      30.01 + Math.floor(index / 10) * 0.012,
    ])
  );
  const assignments: AssignmentDTO[] = orders.slice(0, 180).map((order, index) => {
    const rider = riders[index % riders.length];
    if (!rider) throw new Error("Expected rider fixture");
    return makeAssignment(order.id, rider.id, Math.floor(index / riders.length) + 1);
  });
  return { orders, riders, assignments };
}

function createFakeContext() {
  const gradient = { addColorStop: vi.fn() };
  return {
    save: vi.fn(),
    restore: vi.fn(),
    fillRect: vi.fn(),
    clearRect: vi.fn(),
    setTransform: vi.fn(),
    beginPath: vi.fn(),
    moveTo: vi.fn(),
    lineTo: vi.fn(),
    bezierCurveTo: vi.fn(),
    stroke: vi.fn(),
    fill: vi.fn(),
    arc: vi.fn(),
    arcTo: vi.fn(),
    closePath: vi.fn(),
    setLineDash: vi.fn(),
    fillText: vi.fn(),
    createRadialGradient: vi.fn(() => gradient),
  };
}

function overviewWrapper(locale?: Locale) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0 } },
  });
  return function Wrapper({ children }: { children: ReactNode }) {
    const tree = (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );
    return locale ? <I18nProvider initialLocale={locale}>{tree}</I18nProvider> : tree;
  };
}

function canvasRect() {
  return {
    x: 0,
    y: 0,
    left: 0,
    top: 0,
    right: MAP_WIDTH,
    bottom: MAP_HEIGHT,
    width: MAP_WIDTH,
    height: MAP_HEIGHT,
    toJSON: () => ({}),
  };
}

describe("U02 viewport filtering and spatial clustering", () => {
  it("culls points to a normalized viewport and rejects non-finite coordinates", () => {
    const points = [
      { id: "a", x: 10, y: 10 },
      { id: "b", x: 200, y: 200 },
      { id: "c", x: 50, y: 50 },
      { id: "bad", x: Number.NaN, y: 20 },
      { id: "bad2", x: 20, y: Number.POSITIVE_INFINITY },
    ];

    expect(filterPointsInViewport(points)).toEqual([
      { id: "a", x: 10, y: 10 },
      { id: "b", x: 200, y: 200 },
      { id: "c", x: 50, y: 50 },
    ]);
    expect(
      filterPointsInViewport(points, { minX: 200, maxX: 40, minY: 60, maxY: 0 })
    ).toEqual([{ id: "c", x: 50, y: 50 }]);
    expect(
      filterPointsInViewport(points, { minX: 0, maxX: 60, minY: 0, maxY: 60 }, 5)
    ).toEqual([
      { id: "a", x: 10, y: 10 },
      { id: "c", x: 50, y: 50 },
    ]);
  });

  it("clusters the 1,500-order / 60-rider fixture deterministically and preserves every point", () => {
    const fixture = buildLargeFixture();
    const geometry = buildMapGeometry(fixture);
    const points = filterPointsInViewport(geometry.orders);
    expect(points).toHaveLength(1_500);

    const clusters = clusterMapPoints(points);
    expect(clusters.length).toBeGreaterThan(0);
    expect(clusters.length).toBeLessThan(points.length);
    expect(clusters.reduce((sum, cluster) => sum + cluster.count, 0)).toBe(1_500);
    expect(new Set(clusters.map((cluster) => cluster.id)).size).toBe(clusters.length);

    for (const cluster of clusters) {
      expect(Number.isFinite(cluster.x)).toBe(true);
      expect(Number.isFinite(cluster.y)).toBe(true);
      expect(Number.isFinite(cluster.bounds.minX)).toBe(true);
      expect(Number.isFinite(cluster.bounds.maxY)).toBe(true);
      expect(cluster.count).toBeGreaterThan(0);
      expect(cluster.points).toHaveLength(cluster.count);
    }

    const repeated = clusterMapPoints(points);
    expect(
      repeated.map((cluster) => [cluster.id, cluster.count, cluster.x, cluster.y])
    ).toEqual(
      clusters.map((cluster) => [cluster.id, cluster.count, cluster.x, cluster.y])
    );

    const unclustered = clusterMapPoints(points, { enabled: false });
    expect(unclustered).toHaveLength(1_500);
    expect(unclustered.every((cluster) => cluster.count === 1)).toBe(true);

    const small = clusterMapPoints(points.slice(0, 50));
    expect(small).toHaveLength(50);
    expect(small.every((cluster) => cluster.count === 1)).toBe(true);
  });

  it("filters projected orders, riders, and route vertices to a spatial viewport", () => {
    const fixture = buildLargeFixture();
    const geometry = buildMapGeometry(fixture);
    const target = geometry.orders[0];
    if (!target) throw new Error("Expected projected order");

    const filtered = filterGeometryToViewport(geometry, {
      minX: target.x - 2,
      maxX: target.x + 2,
      minY: target.y - 2,
      maxY: target.y + 2,
    });

    expect(filtered.orders).toHaveLength(1);
    expect(filtered.orders[0]?.id).toBe(target.id);
    expect(filtered.riders.length).toBeLessThanOrEqual(geometry.riders.length);
    expect(filtered.routes.length).toBeLessThanOrEqual(geometry.routes.length);
    for (const route of filtered.routes) {
      expect(route.points.length).toBeGreaterThanOrEqual(2);
      for (const point of route.points) {
        expect(point.x).toBeGreaterThanOrEqual(target.x - 2);
        expect(point.x).toBeLessThanOrEqual(target.x + 2);
      }
    }
  });
});

describe("U02 MapCanvas product experience", () => {
  let fakeContext: ReturnType<typeof createFakeContext>;

  beforeEach(() => {
    function FakeCanvasRenderingContext2D() {}
    vi.stubGlobal("CanvasRenderingContext2D", FakeCanvasRenderingContext2D);
    fakeContext = createFakeContext();
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(
      fakeContext as unknown as CanvasRenderingContext2D
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("renders the 1,500-order / 60-rider fixture as canvas-only clustered primitives", () => {
    const fixture = buildLargeFixture();
    const first = render(
      <MapCanvas
        orders={fixture.orders}
        riders={fixture.riders}
        assignments={fixture.assignments}
      />
    );
    const canvas = screen.getByTestId("cairo-map");
    expect(first.container.querySelectorAll("canvas")).toHaveLength(1);
    expect(first.container.querySelectorAll("svg")).toHaveLength(0);
    expect(first.container.querySelectorAll(".map-marker")).toHaveLength(0);
    expect(canvas).toHaveAttribute("data-order-count", "1500");
    expect(canvas).toHaveAttribute("data-rider-count", "60");
    expect(canvas).toHaveAttribute("data-route-count", "60");

    const renderedPrimitives = Number(
      canvas.getAttribute("data-rendered-order-primitives")
    );
    const clusterCount = Number(canvas.getAttribute("data-cluster-count"));
    expect(renderedPrimitives).toBeGreaterThan(0);
    expect(renderedPrimitives).toBeLessThan(1_500);
    expect(clusterCount).toBeGreaterThan(0);
    expect(screen.getByTestId("map-cluster-summary")).toHaveTextContent(
      /primitives from 1500 orders/
    );
    expect(first.container.textContent).not.toMatch(/NaN|Infinity|undefined/);

    const clusteredArcs = fakeContext.arc.mock.calls.length;
    expect(clusteredArcs).toBeGreaterThan(0);
    expect(clusteredArcs).toBeLessThan(1_500);
    first.unmount();

    fakeContext.arc.mockClear();
    render(
      <MapCanvas
        orders={fixture.orders}
        riders={fixture.riders}
        assignments={fixture.assignments}
        initialLayers={{ clusters: false }}
      />
    );
    const unclusteredCanvas = screen.getByTestId("cairo-map");
    expect(unclusteredCanvas).toHaveAttribute("data-cluster-count", "0");
    expect(unclusteredCanvas).toHaveAttribute(
      "data-rendered-order-primitives",
      "1500"
    );
    expect(fakeContext.arc.mock.calls.length).toBeGreaterThan(clusteredArcs);
  });

  it("supports viewport culling, layer toggles, legend, attribution, and explicit tile failure", () => {
    const orders = [
      makeOrder(ORDER_A, [31.3, 30.06]),
      makeOrder(ORDER_B, [31.4, 30.09]),
    ];
    const riders = [makeRider(RIDER_A, [31.36, 30.08])];
    const assignments = [makeAssignment(ORDER_A, RIDER_A, 1)];
    const geometry = buildMapGeometry({ orders, riders, assignments });
    const orderA = geometry.orders.find((order) => order.id === ORDER_A);
    if (!orderA) throw new Error("Expected projected order");

    const view = render(
      <MapCanvas
        orders={orders}
        riders={riders}
        assignments={assignments}
        viewport={{
          minX: orderA.x - 2,
          maxX: orderA.x + 2,
          minY: orderA.y - 2,
          maxY: orderA.y + 2,
        }}
        tileStatus="error"
      />
    );
    const canvas = screen.getByTestId("cairo-map");
    expect(canvas).toHaveAttribute("data-order-count", "1");
    expect(screen.getByTestId("map-tile-fallback")).toHaveTextContent(
      /failed to load/i
    );
    expect(screen.getByTestId("map-tile-fallback")).toHaveAttribute(
      "role",
      "alert"
    );
    expect(screen.getByTestId("map-attribution")).toHaveTextContent(
      /OpenStreetMap contributors/i
    );
    expect(screen.getByRole("list", { name: "Map legend" })).toBeInTheDocument();
    expect(screen.getByTestId("map-toolbar")).toHaveAttribute(
      "aria-label",
      "Map layers"
    );
    expect(screen.getByTestId("map-layer-toggle-orders")).toHaveAttribute(
      "aria-pressed",
      "true"
    );

    fireEvent.click(screen.getByTestId("map-layer-toggle-orders"));
    expect(screen.getByTestId("map-layer-toggle-orders")).toHaveAttribute(
      "aria-pressed",
      "false"
    );
    expect(canvas).toHaveAttribute("data-rendered-order-primitives", "0");
    fireEvent.click(screen.getByTestId("map-layer-toggle-orders"));
    expect(canvas).toHaveAttribute("data-rendered-order-primitives", "1");

    fireEvent.click(screen.getByTestId("map-layer-toggle-routes"));
    expect(screen.getByTestId("map-layer-toggle-routes")).toHaveAttribute(
      "aria-pressed",
      "false"
    );

    view.rerender(
      <MapCanvas
        orders={orders}
        riders={riders}
        assignments={assignments}
        tileStatus="available"
      />
    );
    expect(screen.getByTestId("cairo-map")).toHaveAttribute("data-order-count", "2");
    expect(screen.getByTestId("map-tile-fallback")).toHaveTextContent(/ready/i);
  });

  it("localizes map fallback copy, legend, and attribution through the U01 provider", () => {
    render(
      <I18nProvider initialLocale="ar">
        <MapCanvas orders={[]} riders={[]} assignments={[]} />
      </I18nProvider>
    );

    expect(screen.getByTestId("map-tile-fallback")).toHaveTextContent(
      /بلاطات الخريطة غير متاحة/
    );
    expect(screen.getByTestId("map-attribution")).toHaveTextContent(/OpenStreetMap/);
    expect(screen.getByTestId("map-selection")).toHaveTextContent(/انقر على علامة/);
    expect(screen.getByRole("list", { name: "دليل الخريطة" })).toBeInTheDocument();
  });
});

describe("U02 Overview product workflows", () => {
  beforeEach(() => {
    setMockScenario("populated", { delayMs: 0 });
  });

  afterEach(() => {
    setMockScenario("populated", { delayMs: 0 });
    document.documentElement.lang = "en";
    document.documentElement.dir = "ltr";
    vi.restoreAllMocks();
  });

  it("keeps KPIs, filters, replay, and entity details usable when the canvas context is unavailable", async () => {
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
    render(<OverviewPage />, { wrapper: overviewWrapper() });

    await waitFor(() => {
      expect(screen.getByTestId("kpi-total-orders")).toHaveTextContent("150");
      expect(screen.getByTestId("kpi-delivered")).toHaveTextContent("135");
    });
    expect(screen.getByTestId("cairo-map")).toHaveAttribute("data-order-count", "8");
    expect(screen.getByTestId("overview-filters")).toBeInTheDocument();
    expect(screen.getByTestId("map-tile-fallback")).toHaveTextContent(
      /map tiles unavailable/i
    );
    expect(screen.getByTestId("map-attribution")).toHaveTextContent(
      /OpenStreetMap contributors/i
    );

    fireEvent.change(screen.getByTestId("order-filter"), {
      target: { value: "unassigned" },
    });
    expect(screen.getByTestId("cairo-map")).toHaveAttribute("data-order-count", "4");
    expect(screen.getByTestId("filter-summary")).toHaveTextContent(/4 orders/);

    fireEvent.change(screen.getByTestId("order-filter"), {
      target: { value: "high-risk" },
    });
    expect(screen.getByTestId("cairo-map")).toHaveAttribute("data-order-count", "2");

    fireEvent.change(screen.getByTestId("order-filter"), { target: { value: "all" } });
    fireEvent.change(screen.getByTestId("rider-filter"), {
      target: { value: "available" },
    });
    expect(screen.getByTestId("cairo-map")).toHaveAttribute("data-rider-count", "3");
    expect(screen.getByTestId("cairo-map")).toHaveAttribute("data-route-count", "3");

    fireEvent.change(screen.getByTestId("rider-filter"), {
      target: { value: "unavailable" },
    });
    expect(screen.getByTestId("cairo-map")).toHaveAttribute("data-rider-count", "2");
    expect(screen.getByTestId("cairo-map")).toHaveAttribute("data-route-count", "0");

    fireEvent.click(screen.getByTestId("filter-reset"));
    expect(screen.getByTestId("cairo-map")).toHaveAttribute("data-order-count", "8");
    expect(screen.getByTestId("cairo-map")).toHaveAttribute("data-rider-count", "5");

    const planAssignments = mockData.plan.populated.plan?.assignments ?? [];
    expect(buildReplaySteps(planAssignments)).toHaveLength(4);
    expect(screen.getByTestId("replay-step-label")).toHaveTextContent(/Stop 1 of 4/);
    fireEvent.click(screen.getByTestId("replay-next"));
    expect(screen.getByTestId("replay-step-label")).toHaveTextContent(/Stop 2 of 4/);
    expect(screen.getByTestId("map-selection")).toHaveTextContent(/Selected order/i);
    fireEvent.change(screen.getByTestId("replay-slider"), {
      target: { value: "3" },
    });
    expect(screen.getByTestId("replay-step-label")).toHaveTextContent(/Stop 4 of 4/);
    fireEvent.click(screen.getByTestId("replay-play"));
    expect(screen.getByTestId("replay-play")).toHaveTextContent(/Pause/);
    fireEvent.click(screen.getByTestId("replay-play"));
    expect(screen.getByTestId("replay-play")).toHaveTextContent(/Play/);

    const canvas = screen.getByTestId("cairo-map") as HTMLCanvasElement;
    vi.spyOn(canvas, "getBoundingClientRect").mockReturnValue(canvasRect());
    const geometry = buildMapGeometry({
      orders: mockData.orders.populated.items,
      riders: mockData.riders.populated.items,
      assignments: planAssignments,
    });
    const orderPoint = geometry.orders[0];
    if (!orderPoint) throw new Error("Expected projected order");

    fireEvent.click(canvas, { clientX: orderPoint.x, clientY: orderPoint.y });
    expect(screen.getByTestId("entity-detail-drawer")).toBeInTheDocument();
    expect(screen.getByTestId("entity-detail-order-id")).toHaveTextContent(orderPoint.id);
    expect(screen.getByTestId("entity-detail-drawer")).toHaveTextContent(
      /Assignment explanation/
    );
    expect(screen.getByTestId("entity-detail-drawer")).toHaveTextContent(/Slack/);
    fireEvent.click(screen.getByTestId("entity-detail-close"));
    expect(screen.queryByTestId("entity-detail-drawer")).not.toBeInTheDocument();
    expect(screen.getByTestId("map-selection")).toHaveTextContent(
      /Click an order, rider, or store marker/
    );

    fireEvent.click(canvas, { clientX: orderPoint.x, clientY: orderPoint.y });
    expect(screen.getByTestId("entity-detail-drawer")).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => {
      expect(screen.queryByTestId("entity-detail-drawer")).not.toBeInTheDocument();
    });

    fireEvent.click(screen.getByTestId("map-layer-toggle-orders"));
    expect(screen.getByTestId("map-layer-toggle-orders")).toHaveAttribute(
      "aria-pressed",
      "false"
    );
    expect(screen.getByTestId("cairo-map")).toHaveAttribute(
      "data-rendered-order-primitives",
      "0"
    );
  });

  it("localizes degraded and stale badges in English and Arabic", async () => {
    setMockScenario("degraded", { delayMs: 0 });
    const first = render(<OverviewPage />, { wrapper: overviewWrapper("ar") });
    await waitFor(() => {
      expect(screen.getByTestId("plan-status-badge")).toHaveTextContent("متدهورة");
      expect(screen.getByTestId("plan-degraded-badge")).toHaveTextContent(
        "متدهور: نتيجة انتهاء المهلة"
      );
    });
    expect(screen.getByTestId("degraded-plan-banner")).toHaveTextContent(
      /خطة متدهورة نشطة/
    );
    first.unmount();

    setMockScenario("stale", { delayMs: 0 });
    render(<OverviewPage />, { wrapper: overviewWrapper("en") });
    await waitFor(() => {
      expect(screen.getByTestId("kpi-stale-badge")).toHaveTextContent("Stale");
    });
    expect(screen.getByTestId("kpi-freshness")).toHaveTextContent("stale");
  });

  it("keeps the U02 English and Arabic catalog keys in exact parity", () => {
    const englishKeys = Object.keys(en).sort();
    const arabicKeys = Object.keys(ar).sort();
    expect(arabicKeys).toEqual(englishKeys);
    for (const key of englishKeys as (keyof typeof en)[]) {
      expect(en[key].trim().length).toBeGreaterThan(0);
      expect(ar[key].trim().length).toBeGreaterThan(0);
    }
  });
});
