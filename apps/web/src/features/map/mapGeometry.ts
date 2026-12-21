import type {
  AssignmentDTO,
  GeoJSONPointDTO,
  OrderResponse,
  RiderResponse,
  UUID,
} from "../../api/types";
import { shortId } from "../../lib/format";

export const MAP_WIDTH = 820;
export const MAP_HEIGHT = 470;
export const MAP_PADDING = 48;
export const DEFAULT_STORE_COORDINATE = [31.343, 30.073] as const;
const MIN_VIEWPORT_SPAN_DEGREES = 0.04;

export type MapCoordinate = readonly [longitude: number, latitude: number];

export interface MapStoreInput {
  id?: string;
  label?: string;
  coordinate?: MapCoordinate;
}

export interface MapPoint {
  x: number;
  y: number;
}

export interface ResolvedMapRider {
  id: UUID;
  label: string;
  status: string;
  isBusy: boolean;
  location: MapCoordinate | null;
  assignmentCount: number;
  source: "rider" | "plan";
  rider: RiderResponse | null;
}

export interface ProjectedOrder {
  id: UUID;
  x: number;
  y: number;
  status: OrderResponse["status"];
  priority: number;
  order: OrderResponse;
  hasAssignment: boolean;
}

export interface ProjectedRider {
  id: UUID;
  x: number;
  y: number;
  status: string;
  label: string;
  rider: ResolvedMapRider;
}

export interface ProjectedRoute {
  riderId: UUID;
  colorIndex: number;
  orderIds: UUID[];
  points: MapPoint[];
}

export interface MapGeometry {
  width: number;
  height: number;
  storePoint: MapPoint;
  store: {
    id: string;
    label: string;
    coordinate: MapCoordinate;
  };
  orders: ProjectedOrder[];
  riders: ProjectedRider[];
  routes: ProjectedRoute[];
}

export type MapSelection =
  | { kind: "order"; id: string }
  | { kind: "rider"; id: string }
  | { kind: "store"; id: string }
  | null;

export const ORDER_STATUS_COLORS: Record<OrderResponse["status"], string> = {
  created: "#6366f1",
  accepted: "#818cf8",
  picked_up: "#f59e0b",
  delivered: "#10b981",
  cancelled: "#64748b",
};

export const RIDER_STATUS_COLORS: Record<string, string> = {
  available: "#14b8a6",
  unavailable: "#f59e0b",
  offline: "#64748b",
  planned: "#38bdf8",
};

function isFiniteNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

export function parseCoordinate(value: unknown): MapCoordinate | null {
  if (!Array.isArray(value) || value.length < 2) return null;
  const longitude = value[0];
  const latitude = value[1];
  if (!isFiniteNumber(longitude) || !isFiniteNumber(latitude)) return null;
  if (longitude < -180 || longitude > 180 || latitude < -90 || latitude > 90) return null;
  return [longitude, latitude];
}

export function pointCoordinate(location: GeoJSONPointDTO | null | undefined): MapCoordinate | null {
  if (!location || location.type !== "Point") return null;
  return parseCoordinate(location.coordinates);
}

function projectCoordinate(
  coordinate: MapCoordinate,
  bounds: { minLon: number; maxLon: number; minLat: number; maxLat: number }
): MapPoint {
  const x =
    MAP_PADDING +
    ((coordinate[0] - bounds.minLon) / (bounds.maxLon - bounds.minLon)) *
      (MAP_WIDTH - MAP_PADDING * 2);
  const y =
    MAP_PADDING +
    ((bounds.maxLat - coordinate[1]) / (bounds.maxLat - bounds.minLat)) *
      (MAP_HEIGHT - MAP_PADDING * 2);
  return {
    x: Math.min(MAP_WIDTH - 8, Math.max(8, Number.isFinite(x) ? x : MAP_WIDTH / 2)),
    y: Math.min(MAP_HEIGHT - 8, Math.max(8, Number.isFinite(y) ? y : MAP_HEIGHT / 2)),
  };
}

function fitBounds(coordinates: readonly MapCoordinate[]): {
  minLon: number;
  maxLon: number;
  minLat: number;
  maxLat: number;
} {
  let minLon = Infinity;
  let maxLon = -Infinity;
  let minLat = Infinity;
  let maxLat = -Infinity;

  for (const coordinate of coordinates) {
    minLon = Math.min(minLon, coordinate[0]);
    maxLon = Math.max(maxLon, coordinate[0]);
    minLat = Math.min(minLat, coordinate[1]);
    maxLat = Math.max(maxLat, coordinate[1]);
  }

  if (!Number.isFinite(minLon) || !Number.isFinite(maxLon) || !Number.isFinite(minLat) || !Number.isFinite(maxLat)) {
    minLon = DEFAULT_STORE_COORDINATE[0];
    maxLon = DEFAULT_STORE_COORDINATE[0];
    minLat = DEFAULT_STORE_COORDINATE[1];
    maxLat = DEFAULT_STORE_COORDINATE[1];
  }

  if (maxLon - minLon < MIN_VIEWPORT_SPAN_DEGREES) {
    const center = (minLon + maxLon) / 2;
    minLon = center - MIN_VIEWPORT_SPAN_DEGREES / 2;
    maxLon = center + MIN_VIEWPORT_SPAN_DEGREES / 2;
  }
  if (maxLat - minLat < MIN_VIEWPORT_SPAN_DEGREES) {
    const center = (minLat + maxLat) / 2;
    minLat = center - MIN_VIEWPORT_SPAN_DEGREES / 2;
    maxLat = center + MIN_VIEWPORT_SPAN_DEGREES / 2;
  }

  return { minLon, maxLon, minLat, maxLat };
}

function resolveRiders(
  riders: readonly RiderResponse[],
  assignments: readonly AssignmentDTO[]
): ResolvedMapRider[] {
  const assignmentCounts = new Map<UUID, number>();
  for (const assignment of assignments) {
    assignmentCounts.set(
      assignment.rider_id,
      (assignmentCounts.get(assignment.rider_id) ?? 0) + 1
    );
  }

  const resolved: ResolvedMapRider[] = [];
  const known = new Set<UUID>();
  riders.forEach((rider, index) => {
    known.add(rider.id);
    resolved.push({
      id: rider.id,
      label: `R${index + 1}`,
      status: rider.status,
      isBusy: rider.is_busy,
      location: pointCoordinate(rider.current_location),
      assignmentCount: assignmentCounts.get(rider.id) ?? 0,
      source: "rider",
      rider,
    });
  });

  for (const assignment of assignments) {
    if (known.has(assignment.rider_id)) continue;
    known.add(assignment.rider_id);
    resolved.push({
      id: assignment.rider_id,
      label: `R-${shortId(assignment.rider_id, 3)}`,
      status: "planned",
      isBusy: true,
      location: null,
      assignmentCount: assignmentCounts.get(assignment.rider_id) ?? 0,
      source: "plan",
      rider: null,
    });
  }

  return resolved;
}

export function buildMapGeometry({
  orders,
  riders,
  assignments,
  store,
}: {
  orders: readonly OrderResponse[];
  riders: readonly RiderResponse[];
  assignments: readonly AssignmentDTO[];
  store?: MapStoreInput;
}): MapGeometry {
  const storeCoordinate = parseCoordinate(store?.coordinate) ?? DEFAULT_STORE_COORDINATE;
  const resolvedRiders = resolveRiders(riders, assignments);

  const ordersById = new Map<UUID, OrderResponse>();
  const orderCoordinates = new Map<UUID, MapCoordinate>();
  for (const order of orders) {
    ordersById.set(order.id, order);
    const coordinate = pointCoordinate(order.customer_location);
    if (coordinate) {
      orderCoordinates.set(order.id, coordinate);
    }
  }

  const assignedOrderIds = new Set(assignments.map((assignment) => assignment.order_id));
  const coordinates: MapCoordinate[] = [storeCoordinate];
  for (const coordinate of orderCoordinates.values()) {
    coordinates.push(coordinate);
  }
  for (const rider of resolvedRiders) {
    if (rider.location) coordinates.push(rider.location);
  }

  const bounds = fitBounds(coordinates);
  const storePoint = projectCoordinate(storeCoordinate, bounds);

  const projectedOrders: ProjectedOrder[] = [];
  for (const order of orders) {
    const coordinate = orderCoordinates.get(order.id);
    if (!coordinate) continue;
    const point = projectCoordinate(coordinate, bounds);
    projectedOrders.push({
      id: order.id,
      x: point.x,
      y: point.y,
      status: order.status,
      priority: order.priority,
      order,
      hasAssignment: assignedOrderIds.has(order.id),
    });
  }

  const routes: ProjectedRoute[] = [];
  const projectedRiders: ProjectedRider[] = [];
  const plannedRiderCount = resolvedRiders.filter((rider) => !rider.location).length;
  let plannedRiderIndex = 0;

  resolvedRiders.forEach((rider, riderIndex) => {
    const riderAssignments = assignments
      .filter((assignment) => assignment.rider_id === rider.id)
      .filter((assignment) => ordersById.has(assignment.order_id))
      .sort((a, b) => {
        if (a.sequence !== b.sequence) return a.sequence - b.sequence;
        return a.order_id.localeCompare(b.order_id);
      });

    const routeCoordinates: MapCoordinate[] = [];
    const routeOrderIds: UUID[] = [];
    const origin = rider.location ?? storeCoordinate;
    routeCoordinates.push(origin);
    for (const assignment of riderAssignments) {
      const coordinate = orderCoordinates.get(assignment.order_id);
      if (!coordinate) continue;
      routeCoordinates.push(coordinate);
      routeOrderIds.push(assignment.order_id);
    }

    const routePoints = routeCoordinates.map((coordinate) =>
      projectCoordinate(coordinate, bounds)
    );
    if (routeOrderIds.length > 0) {
      routes.push({
        riderId: rider.id,
        colorIndex: riderIndex % 4,
        orderIds: routeOrderIds,
        points: routePoints,
      });
    }

    let riderPoint: MapPoint;
    if (rider.location) {
      riderPoint = projectCoordinate(rider.location, bounds);
    } else {
      const count = Math.max(1, plannedRiderCount);
      const angle = -Math.PI / 2 + (plannedRiderIndex * 2 * Math.PI) / count;
      plannedRiderIndex += 1;
      riderPoint = {
        x: Math.min(MAP_WIDTH - 16, Math.max(16, storePoint.x + Math.cos(angle) * 28)),
        y: Math.min(MAP_HEIGHT - 16, Math.max(16, storePoint.y + Math.sin(angle) * 28)),
      };
    }

    projectedRiders.push({
      id: rider.id,
      x: riderPoint.x,
      y: riderPoint.y,
      status: rider.status,
      label: rider.label,
      rider,
    });
  });

  return {
    width: MAP_WIDTH,
    height: MAP_HEIGHT,
    storePoint,
    store: {
      id: store?.id ?? "DS-01",
      label: store?.label ?? "Dark store DS-01",
      coordinate: storeCoordinate,
    },
    orders: projectedOrders,
    riders: projectedRiders,
    routes,
  };
}

export function circleSubpath(x: number, y: number, radius: number): string {
  const r = Math.max(0.1, radius);
  return `M ${(x - r).toFixed(1)} ${y.toFixed(1)} a ${r.toFixed(1)} ${r.toFixed(1)} 0 1 0 ${(r * 2).toFixed(1)} 0 a ${r.toFixed(1)} ${r.toFixed(1)} 0 1 0 ${(-r * 2).toFixed(1)} 0 Z`;
}

export function buildCircleLayerPath(
  points: readonly { x: number; y: number }[],
  radius: number
): string {
  return points.map((point) => circleSubpath(point.x, point.y, radius)).join(" ");
}

export function buildRouteLayerPaths(routes: readonly ProjectedRoute[]): string[] {
  const layers: string[][] = [[], [], [], []];
  for (const route of routes) {
    if (route.points.length < 2) continue;
    const path = route.points
      .map((point, index) => `${index === 0 ? "M" : "L"} ${point.x.toFixed(1)} ${point.y.toFixed(1)}`)
      .join(" ");
    layers[route.colorIndex % 4]?.push(path);
  }
  return layers.map((segments) => segments.join(" "));
}

export function hitTestMapGeometry(
  geometry: MapGeometry,
  x: number,
  y: number
): MapSelection {
  let best: { selection: MapSelection; distance: number } = { selection: null, distance: Infinity };

  const consider = (selection: MapSelection, px: number, py: number, threshold: number) => {
    const distance = Math.hypot(px - x, py - y);
    if (distance <= threshold && distance < best.distance) {
      best = { selection, distance };
    }
  };

  for (const order of geometry.orders) {
    consider({ kind: "order", id: order.id }, order.x, order.y, 15);
  }
  for (const rider of geometry.riders) {
    consider({ kind: "rider", id: rider.id }, rider.x, rider.y, 17);
  }
  consider(
    { kind: "store", id: geometry.store.id },
    geometry.storePoint.x,
    geometry.storePoint.y,
    22
  );
  return best.selection;
}
