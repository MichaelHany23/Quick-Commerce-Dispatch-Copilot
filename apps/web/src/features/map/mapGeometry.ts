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

export type MapLayerId = "stores" | "riders" | "orders" | "routes" | "clusters";

export type MapLayerVisibility = Record<MapLayerId, boolean>;

export const DEFAULT_MAP_LAYERS: MapLayerVisibility = {
  stores: true,
  riders: true,
  orders: true,
  routes: true,
  clusters: true,
};

export interface MapViewportBounds {
  minX: number;
  maxX: number;
  minY: number;
  maxY: number;
}

export const DEFAULT_MAP_VIEWPORT: MapViewportBounds = {
  minX: 0,
  maxX: MAP_WIDTH,
  minY: 0,
  maxY: MAP_HEIGHT,
};

export const DEFAULT_CLUSTER_THRESHOLD = 300;
export const DEFAULT_CLUSTER_CELL_SIZE = 28;

export interface ClusterMapOptions {
  /** Point count above which spatial grid clustering activates. */
  threshold?: number;
  /** Base grid cell size in map pixels at the default zoom. */
  cellSize?: number;
  /** Zoom-like scalar; zooming in shrinks cells, zooming out grows them. */
  zoom?: number;
  /** Explicitly disable clustering while retaining deterministic markers. */
  enabled?: boolean;
}

export interface MapCluster<T extends MapPoint = MapPoint> extends MapPoint {
  id: string;
  count: number;
  cellX: number;
  cellY: number;
  points: T[];
  bounds: MapViewportBounds;
}

function finiteOr(value: unknown, fallback: number): number {
  return typeof value === "number" && Number.isFinite(value) ? value : fallback;
}

/**
 * Deterministically cull projected map points to a pixel-space viewport.
 *
 * Non-finite coordinates are dropped, degenerate bounds are normalized, and
 * boundary points are kept. The full schematic map is the default viewport.
 */
export function filterPointsInViewport<T extends MapPoint>(
  points: readonly T[],
  viewport: Partial<MapViewportBounds> = {},
  padding = 0
): T[] {
  const rawMinX = finiteOr(viewport.minX, DEFAULT_MAP_VIEWPORT.minX);
  const rawMaxX = finiteOr(viewport.maxX, DEFAULT_MAP_VIEWPORT.maxX);
  const rawMinY = finiteOr(viewport.minY, DEFAULT_MAP_VIEWPORT.minY);
  const rawMaxY = finiteOr(viewport.maxY, DEFAULT_MAP_VIEWPORT.maxY);
  const minX = Math.min(rawMinX, rawMaxX);
  const maxX = Math.max(rawMinX, rawMaxX);
  const minY = Math.min(rawMinY, rawMaxY);
  const maxY = Math.max(rawMinY, rawMaxY);
  const pad = Math.max(0, finiteOr(padding, 0));

  return points.filter(
    (point) =>
      Number.isFinite(point.x) &&
      Number.isFinite(point.y) &&
      point.x >= minX - pad &&
      point.x <= maxX + pad &&
      point.y >= minY - pad &&
      point.y <= maxY + pad
  );
}

export function clusterRadius(count: number): number {
  const safeCount = Math.max(1, Number.isFinite(count) ? count : 1);
  return 9 + Math.min(12, Math.log2(safeCount) * 2.2);
}

/**
 * Deterministic spatial grid clustering for projected map points.
 *
 * Below the threshold every finite point is returned as a singleton cluster.
 * Above it, points are grouped by a fixed pixel cell; each output cluster is
 * drawn as one primitive and keeps its source points for hit testing/details.
 */
export function clusterMapPoints<T extends MapPoint>(
  points: readonly T[],
  options: ClusterMapOptions = {}
): MapCluster<T>[] {
  const finitePoints = points.filter(
    (point) => Number.isFinite(point.x) && Number.isFinite(point.y)
  );
  const threshold =
    options.threshold !== undefined && Number.isFinite(options.threshold) && options.threshold >= 0
      ? Math.floor(options.threshold)
      : DEFAULT_CLUSTER_THRESHOLD;
  const enabled = options.enabled !== false;

  if (!enabled || finitePoints.length <= threshold) {
    return finitePoints.map((point, index) => ({
      id: `point-${index}`,
      x: point.x,
      y: point.y,
      count: 1,
      cellX: 0,
      cellY: 0,
      points: [point],
      bounds: {
        minX: point.x,
        maxX: point.x,
        minY: point.y,
        maxY: point.y,
      },
    }));
  }

  const baseCellSize =
    options.cellSize !== undefined &&
    Number.isFinite(options.cellSize) &&
    options.cellSize > 0
      ? options.cellSize
      : DEFAULT_CLUSTER_CELL_SIZE;
  const zoom =
    options.zoom !== undefined && Number.isFinite(options.zoom) && options.zoom > 0
      ? options.zoom
      : 11;
  const zoomScale = Math.max(0.5, Math.min(3, 11 / zoom));
  const cellSize = Math.max(8, Math.min(96, baseCellSize * zoomScale));

  interface Accumulator {
    id: string;
    cellX: number;
    cellY: number;
    sumX: number;
    sumY: number;
    points: T[];
    minX: number;
    maxX: number;
    minY: number;
    maxY: number;
  }

  const cells = new Map<string, Accumulator>();
  for (const point of finitePoints) {
    const cellX = Math.floor(point.x / cellSize);
    const cellY = Math.floor(point.y / cellSize);
    const key = `${cellX}:${cellY}`;
    const existing = cells.get(key);
    if (existing) {
      existing.sumX += point.x;
      existing.sumY += point.y;
      existing.points.push(point);
      existing.minX = Math.min(existing.minX, point.x);
      existing.maxX = Math.max(existing.maxX, point.x);
      existing.minY = Math.min(existing.minY, point.y);
      existing.maxY = Math.max(existing.maxY, point.y);
    } else {
      cells.set(key, {
        id: `cluster-${cellX}-${cellY}`,
        cellX,
        cellY,
        sumX: point.x,
        sumY: point.y,
        points: [point],
        minX: point.x,
        maxX: point.x,
        minY: point.y,
        maxY: point.y,
      });
    }
  }

  return Array.from(cells.values()).map((cell) => {
    const count = cell.points.length;
    return {
      id: cell.id,
      x: cell.sumX / count,
      y: cell.sumY / count,
      count,
      cellX: cell.cellX,
      cellY: cell.cellY,
      points: cell.points,
      bounds: {
        minX: cell.minX,
        maxX: cell.maxX,
        minY: cell.minY,
        maxY: cell.maxY,
      },
    };
  });
}

/**
 * Cull projected orders, riders, and route vertices to a pixel-space viewport.
 * Routes with fewer than two remaining vertices are dropped so no degenerate
 * segment is drawn or hit-tested.
 */
export function filterGeometryToViewport(
  geometry: MapGeometry,
  viewport: Partial<MapViewportBounds> = {}
): MapGeometry {
  const orders = filterPointsInViewport(geometry.orders, viewport);
  const riders = filterPointsInViewport(geometry.riders, viewport);
  const routes = geometry.routes
    .map((route) => ({
      ...route,
      points: filterPointsInViewport(route.points, viewport),
    }))
    .filter((route) => route.points.length >= 2);
  return {
    ...geometry,
    orders,
    riders,
    routes,
  };
}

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
