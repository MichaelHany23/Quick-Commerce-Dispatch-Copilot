import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { AssignmentDTO, OrderResponse, RiderResponse } from "../../src/api/types";
import { MapCanvas } from "../../src/features/map/MapCanvas";
import {
  buildMapGeometry,
  hitTestMapGeometry,
  parseCoordinate,
  pointCoordinate,
} from "../../src/features/map/mapGeometry";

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

function makeAssignment(orderId: string, riderId: string, sequence: number): AssignmentDTO {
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
      binding_constraints: [],
    },
  };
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

describe("map geometry", () => {
  it("produces finite geometry for a zero-order day", () => {
    const geometry = buildMapGeometry({ orders: [], riders: [], assignments: [] });

    expect(geometry.orders).toEqual([]);
    expect(geometry.riders).toEqual([]);
    expect(geometry.routes).toEqual([]);
    expect(Number.isFinite(geometry.storePoint.x)).toBe(true);
    expect(Number.isFinite(geometry.storePoint.y)).toBe(true);
    expect(geometry.storePoint.x).toBeGreaterThan(0);
    expect(geometry.storePoint.x).toBeLessThan(geometry.width);
    expect(geometry.storePoint.y).toBeGreaterThan(0);
    expect(geometry.storePoint.y).toBeLessThan(geometry.height);
  });

  it("rejects malformed GeoJSON coordinates instead of emitting NaN", () => {
    expect(parseCoordinate([NaN, 30.0])).toBeNull();
    expect(parseCoordinate([31.2, Infinity])).toBeNull();
    expect(parseCoordinate([181, 30.0])).toBeNull();
    expect(parseCoordinate([31.2, 91])).toBeNull();
    expect(parseCoordinate(["31.2", 30])).toBeNull();
    expect(pointCoordinate({ type: "Point", coordinates: [31.2, 30] })).toEqual([31.2, 30]);
    expect(
      pointCoordinate({ type: "Point", coordinates: [NaN, 30] } as unknown as {
        type: "Point";
        coordinates: [number, number];
      })
    ).toBeNull();
  });

  it("skips invalid order coordinates and derives riders/routes from plan assignments", () => {
    const orders = [
      makeOrder(ORDER_A, [31.3, 30.06]),
      makeOrder(ORDER_B, [NaN, 30.1]),
    ];
    const geometry = buildMapGeometry({
      orders,
      riders: [],
      assignments: [makeAssignment(ORDER_A, RIDER_A, 1)],
    });

    expect(geometry.orders.map((order) => order.id)).toEqual([ORDER_A]);
    expect(geometry.riders).toHaveLength(1);
    expect(geometry.riders[0]?.rider.source).toBe("plan");
    expect(geometry.riders[0]?.label).toContain("R-");
    expect(geometry.routes).toHaveLength(1);
    for (const point of [
      geometry.storePoint,
      ...geometry.orders,
      ...geometry.riders,
      ...geometry.routes.flatMap((route) => route.points),
    ]) {
      expect(Number.isFinite(point.x)).toBe(true);
      expect(Number.isFinite(point.y)).toBe(true);
    }
  });

  it("hit-tests orders, riders, and the store with bounded thresholds", () => {
    const geometry = buildMapGeometry({
      orders: [makeOrder(ORDER_A, [31.3, 30.06])],
      riders: [makeRider(RIDER_A, [31.36, 30.08])],
      assignments: [makeAssignment(ORDER_A, RIDER_A, 1)],
    });

    const order = geometry.orders[0];
    const rider = geometry.riders[0];
    if (!order || !rider) {
      throw new Error("Expected projected order and rider");
    }
    expect(hitTestMapGeometry(geometry, order.x, order.y)).toEqual({
      kind: "order",
      id: ORDER_A,
    });
    expect(hitTestMapGeometry(geometry, rider.x, rider.y)).toEqual({
      kind: "rider",
      id: RIDER_A,
    });
    expect(
      hitTestMapGeometry(geometry, geometry.storePoint.x, geometry.storePoint.y)
    ).toEqual({ kind: "store", id: "DS-01" });
    expect(hitTestMapGeometry(geometry, 2, 2)).toBeNull();
  });
});

describe("MapCanvas", () => {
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

  it("renders one canvas with attribution, tile fallback, and no per-marker DOM", () => {
    const { container } = render(
      <MapCanvas orders={[]} riders={[]} assignments={[]} />
    );

    expect(container.querySelectorAll("canvas")).toHaveLength(1);
    expect(container.querySelectorAll("svg")).toHaveLength(0);
    expect(container.querySelectorAll(".map-marker")).toHaveLength(0);
    expect(screen.getByTestId("cairo-map")).toHaveAttribute("data-order-count", "0");
    expect(screen.getByTestId("map-tile-fallback")).toHaveTextContent(
      /map tiles unavailable/i
    );
    expect(screen.getByTestId("map-attribution")).toHaveTextContent(
      /OpenStreetMap contributors/i
    );
    expect(screen.getByTestId("map-empty-state")).toHaveTextContent(
      /no orders in this window/i
    );
    expect(screen.getByTestId("map-selection")).toHaveTextContent(
      /Click an order, rider, or store marker/i
    );
    expect(container.textContent).not.toMatch(/NaN|Infinity|undefined/);
    expect(fakeContext.fillRect).toHaveBeenCalled();
  });

  it("draws orders, riders, routes, and store layers without throwing", () => {
    const orders = [makeOrder(ORDER_A, [31.3, 30.06]), makeOrder(ORDER_B, [31.4, 30.09])];
    const riders = [makeRider(RIDER_A, [31.36, 30.08])];
    const assignments = [
      makeAssignment(ORDER_A, RIDER_A, 1),
      makeAssignment(ORDER_B, RIDER_A, 2),
    ];

    render(
      <MapCanvas orders={orders} riders={riders} assignments={assignments} />
    );

    const canvas = screen.getByTestId("cairo-map");
    expect(canvas).toHaveAttribute("data-order-count", "2");
    expect(canvas).toHaveAttribute("data-rider-count", "1");
    expect(canvas).toHaveAttribute("data-route-count", "1");
    expect(screen.queryByTestId("map-empty-state")).not.toBeInTheDocument();

    // Store + 2 orders + 1 rider + 2 route stops = at least 6 arcs on one canvas.
    expect(fakeContext.arc.mock.calls.length).toBeGreaterThanOrEqual(6);
    expect(fakeContext.fill.mock.calls.length).toBeGreaterThan(0);
    expect(fakeContext.stroke.mock.calls.length).toBeGreaterThan(0);
  });

  it("selects an order by clicking the canvas using data-driven hit testing", () => {
    const orders = [makeOrder(ORDER_A, [31.3, 30.06])];
    const riders = [makeRider(RIDER_A, [31.36, 30.08])];
    const assignments = [makeAssignment(ORDER_A, RIDER_A, 1)];
    render(
      <MapCanvas orders={orders} riders={riders} assignments={assignments} />
    );

    const canvas = screen.getByTestId("cairo-map") as HTMLCanvasElement;
    vi.spyOn(canvas, "getBoundingClientRect").mockReturnValue({
      x: 0,
      y: 0,
      left: 0,
      top: 0,
      right: 820,
      bottom: 470,
      width: 820,
      height: 470,
      toJSON: () => ({}),
    });

    const geometry = buildMapGeometry({ orders, riders, assignments });
    const orderPoint = geometry.orders[0];
    if (!orderPoint) {
      throw new Error("Expected projected order point");
    }
    fireEvent.click(canvas, {
      clientX: orderPoint.x,
      clientY: orderPoint.y,
    });

    expect(screen.getByTestId("map-selection")).toHaveTextContent(/Selected order/i);
    expect(screen.getByTestId("map-selection")).toHaveTextContent(/In current plan/i);

    fireEvent.click(canvas, {
      clientX: geometry.storePoint.x,
      clientY: geometry.storePoint.y,
    });
    expect(screen.getByTestId("map-selection")).toHaveTextContent(/Selected node/i);

    const riderPoint = geometry.riders[0];
    if (!riderPoint) {
      throw new Error("Expected projected rider point");
    }
    fireEvent.click(canvas, {
      clientX: riderPoint.x,
      clientY: riderPoint.y,
    });
    expect(screen.getByTestId("map-selection")).toHaveTextContent(/Selected rider/i);
  });

  it("renders 1,500 orders and 60 riders on one canvas without per-marker DOM nodes", () => {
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
      if (!rider) {
        throw new Error("Expected rider fixture");
      }
      return makeAssignment(
        order.id,
        rider.id,
        Math.floor(index / riders.length) + 1
      );
    });

    const { container } = render(
      <MapCanvas orders={orders} riders={riders} assignments={assignments} />
    );

    const canvas = screen.getByTestId("cairo-map");
    expect(container.querySelectorAll("canvas")).toHaveLength(1);
    expect(container.querySelectorAll("svg")).toHaveLength(0);
    expect(canvas).toHaveAttribute("data-order-count", "1500");
    expect(canvas).toHaveAttribute("data-rider-count", "60");
    expect(canvas).toHaveAttribute("data-route-count", "60");
    expect(container.textContent).not.toMatch(/NaN|Infinity|undefined/);
  });
});
