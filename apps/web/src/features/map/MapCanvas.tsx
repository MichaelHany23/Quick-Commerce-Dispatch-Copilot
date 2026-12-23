import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { MouseEvent as ReactMouseEvent } from "react";
import type {
  AssignmentDTO,
  OrderResponse,
  RiderResponse,
} from "../../api/types";
import { formatCairoTime, formatGrams, shortId } from "../../lib/format";
import { useLocalizedText } from "../overview/useLocalizedText";
import {
  buildMapGeometry,
  clusterMapPoints,
  clusterRadius,
  DEFAULT_CLUSTER_CELL_SIZE,
  DEFAULT_CLUSTER_THRESHOLD,
  DEFAULT_MAP_LAYERS,
  DEFAULT_MAP_VIEWPORT,
  filterGeometryToViewport,
  MAP_HEIGHT,
  MAP_WIDTH,
  ORDER_STATUS_COLORS,
  RIDER_STATUS_COLORS,
  type MapCluster,
  type MapLayerId,
  type MapLayerVisibility,
  type MapSelection,
  type MapStoreInput,
  type MapViewportBounds,
  type ProjectedOrder,
  type ProjectedRider,
} from "./mapGeometry";

export type MapTileStatus = "unavailable" | "error" | "available";

export interface MapCanvasProps {
  orders: readonly OrderResponse[];
  riders: readonly RiderResponse[];
  assignments: readonly AssignmentDTO[];
  store?: MapStoreInput;
  /** Overrides the map element test id (defaults to `cairo-map`). */
  testId?: string;
  /** Optional spatial viewport in schematic map pixel space. */
  viewport?: Partial<MapViewportBounds>;
  /** Initial layer visibility; operators can still toggle layers in the map toolbar. */
  initialLayers?: Partial<MapLayerVisibility>;
  /** Point count above which deterministic spatial grid clustering activates. */
  clusterThreshold?: number;
  /** Base grid cell size in map pixels at the default zoom. */
  clusterCellSize?: number;
  /** Zoom-like scalar passed to the clustering grid. */
  zoom?: number;
  /** Explicit tile state. The schematic fallback remains usable in every state. */
  tileStatus?: MapTileStatus;
  /** Optional controlled selection; when provided selection changes go through onSelectionChange. */
  selection?: MapSelection;
  onSelectionChange?: (selection: MapSelection) => void;
}

interface CanvasColors {
  land: string;
  grid: string;
  road: string;
  roadRing: string;
  nile: string;
  nileHighlight: string;
  textDim: string;
  accent: string;
  surface: string;
  text: string;
}

const FALLBACK_COLORS: CanvasColors = {
  land: "#0b1426",
  grid: "rgba(148, 163, 184, 0.08)",
  road: "rgba(148, 163, 184, 0.22)",
  roadRing: "rgba(56, 189, 248, 0.22)",
  nile: "rgba(56, 189, 248, 0.14)",
  nileHighlight: "rgba(125, 211, 252, 0.28)",
  textDim: "#64748b",
  accent: "#38bdf8",
  surface: "#111c33",
  text: "#e2e8f0",
};

const ROUTE_COLORS = ["#38bdf8", "#34d399", "#fbbf24", "#a78bfa"] as const;
const STORE_COLOR = "#f59e0b";
const CLUSTER_COLOR = "#4f46e5";

const LAYER_IDS: readonly MapLayerId[] = [
  "stores",
  "riders",
  "orders",
  "routes",
  "clusters",
];

const LAYER_LABEL_KEYS = {
  stores: "map.layers.stores",
  riders: "map.layers.riders",
  orders: "map.layers.orders",
  routes: "map.layers.routes",
  clusters: "map.layers.clusters",
} as const;

function cssVar(element: Element, name: string, fallback: string): string {
  try {
    const value = getComputedStyle(element).getPropertyValue(name).trim();
    return value || fallback;
  } catch {
    return fallback;
  }
}

function readColors(canvas: HTMLCanvasElement): CanvasColors {
  return {
    land: cssVar(canvas, "--map-land", FALLBACK_COLORS.land),
    grid: cssVar(canvas, "--map-grid", FALLBACK_COLORS.grid),
    road: cssVar(canvas, "--map-road", FALLBACK_COLORS.road),
    roadRing: cssVar(canvas, "--map-road-ring", FALLBACK_COLORS.roadRing),
    nile: cssVar(canvas, "--map-nile", FALLBACK_COLORS.nile),
    nileHighlight: cssVar(canvas, "--map-noise", FALLBACK_COLORS.nileHighlight),
    textDim: cssVar(canvas, "--text-dim", FALLBACK_COLORS.textDim),
    accent: cssVar(canvas, "--accent", FALLBACK_COLORS.accent),
    surface: cssVar(canvas, "--surface", FALLBACK_COLORS.surface),
    text: cssVar(canvas, "--text", FALLBACK_COLORS.text),
  };
}

function drawSchematicBackground(
  ctx: CanvasRenderingContext2D,
  width: number,
  height: number,
  colors: CanvasColors
): void {
  ctx.save();
  ctx.fillStyle = colors.land;
  ctx.fillRect(0, 0, width, height);

  ctx.strokeStyle = colors.grid;
  ctx.lineWidth = 1;
  ctx.beginPath();
  for (let x = 40; x < width; x += 40) {
    ctx.moveTo(x, 0);
    ctx.lineTo(x, height);
  }
  for (let y = 40; y < height; y += 40) {
    ctx.moveTo(0, y);
    ctx.lineTo(width, y);
  }
  ctx.stroke();

  // Schematic Nile corridor and arterial roads, scaled from a 820x470 reference.
  const sx = width / 820;
  const sy = height / 470;
  const trace = (commands: readonly (readonly [string, ...number[]])[]) => {
    ctx.beginPath();
    for (const [command, ...coords] of commands) {
      if (command === "M" && coords.length >= 2) {
        ctx.moveTo(coords[0] * sx, coords[1] * sy);
      } else if (command === "L" && coords.length >= 2) {
        ctx.lineTo(coords[0] * sx, coords[1] * sy);
      } else if (command === "C" && coords.length >= 6) {
        ctx.bezierCurveTo(
          coords[0] * sx,
          coords[1] * sy,
          coords[2] * sx,
          coords[3] * sy,
          coords[4] * sx,
          coords[5] * sy
        );
      }
    }
  };

  ctx.lineCap = "round";
  ctx.lineJoin = "round";

  const roads: readonly (readonly (readonly [string, ...number[]])[])[] = [
    [
      ["M", 122, 18],
      ["C", 190, 118, 112, 210, 166, 314],
      ["C", 202, 388, 178, 432, 168, 470],
    ],
    [
      ["M", 300, 460],
      ["C", 420, 380, 610, 356, 820, 300],
    ],
    [
      ["M", 0, 235],
      ["C", 150, 250, 260, 196, 390, 238],
      ["C", 560, 294, 690, 222, 820, 268],
    ],
    [
      ["M", 540, 0],
      ["C", 505, 118, 610, 206, 560, 340],
      ["C", 534, 404, 558, 440, 572, 470],
    ],
    [
      ["M", 0, 390],
      ["C", 150, 350, 225, 412, 355, 390],
      ["C", 510, 362, 615, 418, 820, 360],
    ],
  ];

  ctx.strokeStyle = colors.road;
  ctx.lineWidth = 5;
  for (const road of roads) {
    trace(road);
    ctx.stroke();
  }

  ctx.setLineDash([8 * sx, 7 * sy]);
  ctx.strokeStyle = colors.roadRing;
  ctx.lineWidth = 2.5;
  trace([
    ["M", 0, 390],
    ["C", 150, 350, 225, 412, 355, 390],
    ["C", 510, 362, 615, 418, 820, 360],
  ]);
  ctx.stroke();
  ctx.setLineDash([]);

  const nile: readonly (readonly [string, ...number[]])[] = [
    ["M", 264, 0],
    ["C", 302, 95, 230, 176, 272, 276],
    ["C", 301, 347, 276, 406, 260, 470],
  ];
  ctx.strokeStyle = colors.nile;
  ctx.lineWidth = 30;
  trace(nile);
  ctx.stroke();
  ctx.strokeStyle = colors.nileHighlight;
  ctx.lineWidth = 2;
  ctx.globalAlpha = 0.6;
  trace(nile);
  ctx.stroke();
  ctx.globalAlpha = 1;

  ctx.fillStyle = colors.textDim;
  ctx.font = '600 10px "JetBrains Mono", Consolas, monospace';
  ctx.textBaseline = "alphabetic";
  const districts: readonly [string, number, number][] = [
    ["SHUBRA", 180, 120],
    ["HELIOPOLIS", 590, 116],
    ["NASR CITY", 612, 182],
    ["DOWNTOWN", 362, 264],
    ["ZAMALEK", 320, 324],
    ["GIZA", 122, 344],
    ["MAADI", 446, 406],
    ["NEW CAIRO", 678, 392],
  ];
  for (const [label, x, y] of districts) {
    ctx.fillText(label, x * sx, y * sy);
  }

  // Subtle vignette keeps markers legible over the schematic base.
  const vignette = ctx.createRadialGradient(
    width / 2,
    height / 2,
    Math.min(width, height) * 0.2,
    width / 2,
    height / 2,
    Math.max(width, height) * 0.72
  );
  vignette.addColorStop(0, "rgba(0,0,0,0)");
  vignette.addColorStop(1, "rgba(2,6,23,0.35)");
  ctx.fillStyle = vignette;
  ctx.fillRect(0, 0, width, height);
  ctx.restore();
}

function drawRouteLayer(
  ctx: CanvasRenderingContext2D,
  geometry: ReturnType<typeof buildMapGeometry>,
  selection: MapSelection,
  visible: boolean
): void {
  if (!visible) return;
  const highlighted = (riderId: string, orderIds: readonly string[]): boolean => {
    if (!selection) return false;
    if (selection.kind === "rider") return selection.id === riderId;
    if (selection.kind === "order") return orderIds.includes(selection.id);
    return false;
  };

  const drawOne = (route: (typeof geometry.routes)[number], emphasis: boolean) => {
    if (route.points.length < 2) return;
    ctx.save();
    ctx.strokeStyle = ROUTE_COLORS[route.colorIndex % ROUTE_COLORS.length] ?? ROUTE_COLORS[0];
    ctx.lineWidth = emphasis ? 4 : 2.4;
    ctx.globalAlpha = emphasis ? 1 : 0.85;
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    ctx.beginPath();
    route.points.forEach((point, index) => {
      if (index === 0) ctx.moveTo(point.x, point.y);
      else ctx.lineTo(point.x, point.y);
    });
    ctx.stroke();

    for (const point of route.points.slice(1)) {
      ctx.beginPath();
      ctx.arc(point.x, point.y, emphasis ? 14 : 12, 0, Math.PI * 2);
      ctx.fillStyle = `${ROUTE_COLORS[route.colorIndex % ROUTE_COLORS.length] ?? ROUTE_COLORS[0]}22`;
      ctx.fill();
    }
    ctx.restore();
  };

  for (const route of geometry.routes) {
    if (!highlighted(route.riderId, route.orderIds)) drawOne(route, false);
  }
  for (const route of geometry.routes) {
    if (highlighted(route.riderId, route.orderIds)) drawOne(route, true);
  }
}

function orderStatusKey(status: string): keyof typeof ORDER_STATUS_COLORS {
  return status === "created" ||
    status === "accepted" ||
    status === "picked_up" ||
    status === "delivered" ||
    status === "cancelled"
    ? status
    : "created";
}

function drawOrderLayer(
  ctx: CanvasRenderingContext2D,
  geometry: ReturnType<typeof buildMapGeometry>,
  clusters: readonly MapCluster<ProjectedOrder>[],
  selection: MapSelection,
  visible: boolean,
  clustersVisible: boolean
): void {
  if (!visible) return;

  const multiClusters = clusters.filter((cluster) => cluster.count > 1);
  const singletonOrders = clusters.flatMap((cluster) =>
    cluster.count === 1 ? cluster.points : []
  );

  // Multi-order clusters draw as one primitive plus a single count label.
  if (clustersVisible && multiClusters.length > 0) {
    ctx.beginPath();
    for (const cluster of multiClusters) {
      const radius = clusterRadius(cluster.count);
      ctx.moveTo(cluster.x + radius, cluster.y);
      ctx.arc(cluster.x, cluster.y, radius, 0, Math.PI * 2);
    }
    ctx.fillStyle = CLUSTER_COLOR;
    ctx.fill();
    ctx.lineWidth = 1.6;
    ctx.strokeStyle = "rgba(224, 231, 255, 0.85)";
    ctx.stroke();

    ctx.fillStyle = "#ffffff";
    ctx.font = '700 9px "JetBrains Mono", Consolas, monospace';
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    for (const cluster of multiClusters) {
      ctx.fillText(String(cluster.count), cluster.x, cluster.y + 0.5);
    }
    ctx.textAlign = "start";
    ctx.textBaseline = "alphabetic";
  }

  const groups = new Map<string, ProjectedOrder[]>();
  for (const order of singletonOrders) {
    const list = groups.get(order.status) ?? [];
    list.push(order);
    groups.set(order.status, list);
  }

  for (const [status, list] of groups) {
    ctx.beginPath();
    for (const order of list) {
      ctx.moveTo(order.x + 9, order.y);
      ctx.arc(order.x, order.y, 9, 0, Math.PI * 2);
    }
    ctx.fillStyle = ORDER_STATUS_COLORS[orderStatusKey(status)] ?? "#6366f1";
    ctx.fill();
    ctx.lineWidth = 1.5;
    ctx.strokeStyle = "rgba(2, 6, 23, 0.75)";
    ctx.stroke();
  }

  const priorityOrders = singletonOrders.filter((order) => order.priority >= 3);
  if (priorityOrders.length > 0) {
    ctx.beginPath();
    for (const order of priorityOrders) {
      ctx.moveTo(order.x + 11.5, order.y - 8);
      ctx.arc(order.x + 9, order.y - 8, 2.6, 0, Math.PI * 2);
    }
    ctx.fillStyle = "#fb7185";
    ctx.fill();
  }

  if (singletonOrders.length > 0 && singletonOrders.length <= 40 && multiClusters.length === 0) {
    ctx.fillStyle = "#ffffff";
    ctx.font = '700 8px "JetBrains Mono", Consolas, monospace';
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    for (const order of singletonOrders) {
      ctx.fillText(order.id.slice(-2), order.x, order.y + 0.5);
    }
    ctx.textAlign = "start";
    ctx.textBaseline = "alphabetic";
  }

  if (selection?.kind === "order") {
    const selected = geometry.orders.find((order) => order.id === selection.id);
    if (selected) {
      ctx.beginPath();
      ctx.arc(selected.x, selected.y, 15, 0, Math.PI * 2);
      ctx.strokeStyle = FALLBACK_COLORS.accent;
      ctx.lineWidth = 2.2;
      ctx.stroke();
    }
  }
}

function drawRiderLayer(
  ctx: CanvasRenderingContext2D,
  geometry: ReturnType<typeof buildMapGeometry>,
  selection: MapSelection,
  visible: boolean
): void {
  if (!visible) return;
  const groups = new Map<string, ProjectedRider[]>();
  for (const rider of geometry.riders) {
    const key = rider.status;
    const list = groups.get(key) ?? [];
    list.push(rider);
    groups.set(key, list);
  }

  for (const [status, list] of groups) {
    const color = RIDER_STATUS_COLORS[status] ?? "#38bdf8";
    ctx.beginPath();
    for (const rider of list) {
      ctx.moveTo(rider.x + 12, rider.y);
      ctx.arc(rider.x, rider.y, 12, 0, Math.PI * 2);
    }
    ctx.fillStyle = color;
    ctx.fill();
    ctx.lineWidth = 2;
    ctx.strokeStyle = "rgba(2, 6, 23, 0.85)";
    ctx.stroke();
  }

  ctx.font = '700 9px "JetBrains Mono", Consolas, monospace';
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  for (const rider of geometry.riders) {
    ctx.fillStyle =
      rider.status === "available" || rider.status === "planned" ? "#03231f" : "#1c1300";
    ctx.fillText(rider.label, rider.x, rider.y + 0.5);
  }
  ctx.textAlign = "start";
  ctx.textBaseline = "alphabetic";

  if (selection?.kind === "rider") {
    const selected = geometry.riders.find((rider) => rider.id === selection.id);
    if (selected) {
      ctx.beginPath();
      ctx.arc(selected.x, selected.y, 18, 0, Math.PI * 2);
      ctx.strokeStyle = FALLBACK_COLORS.accent;
      ctx.lineWidth = 2.2;
      ctx.stroke();
    }
  }
}

function drawStoreLayer(
  ctx: CanvasRenderingContext2D,
  geometry: ReturnType<typeof buildMapGeometry>,
  selection: MapSelection,
  visible: boolean
): void {
  if (!visible) return;
  const { x, y } = geometry.storePoint;
  const selected = selection === null || selection.kind === "store";

  ctx.save();
  if (selected) {
    ctx.beginPath();
    ctx.arc(x, y, 21, 0, Math.PI * 2);
    ctx.strokeStyle = FALLBACK_COLORS.accent;
    ctx.lineWidth = 2;
    ctx.stroke();
  }
  ctx.fillStyle = STORE_COLOR;
  ctx.strokeStyle = "rgba(255, 237, 213, 0.65)";
  ctx.lineWidth = 1.5;
  ctx.beginPath();
  const size = 30;
  const radius = 9;
  const left = x - size / 2;
  const top = y - size / 2;
  ctx.moveTo(left + radius, top);
  ctx.arcTo(left + size, top, left + size, top + size, radius);
  ctx.arcTo(left + size, top + size, left, top + size, radius);
  ctx.arcTo(left, top + size, left, top, radius);
  ctx.arcTo(left, top, left + size, top, radius);
  ctx.closePath();
  ctx.fill();
  ctx.stroke();

  ctx.strokeStyle = "#1f1300";
  ctx.lineWidth = 1.7;
  ctx.lineCap = "round";
  ctx.beginPath();
  ctx.moveTo(x - 7, y + 2);
  ctx.lineTo(x - 7, y - 4);
  ctx.lineTo(x, y - 8);
  ctx.lineTo(x + 7, y - 4);
  ctx.lineTo(x + 7, y + 2);
  ctx.moveTo(x - 3, y + 2);
  ctx.lineTo(x - 3, y - 2);
  ctx.lineTo(x + 3, y - 2);
  ctx.lineTo(x + 3, y + 2);
  ctx.stroke();
  ctx.restore();
}

function drawGeometry(
  canvas: HTMLCanvasElement,
  geometry: ReturnType<typeof buildMapGeometry>,
  clusters: readonly MapCluster<ProjectedOrder>[],
  layers: MapLayerVisibility,
  selection: MapSelection
): void {
  // jsdom and non-canvas DOM implementations expose no 2D context API.
  if (typeof CanvasRenderingContext2D === "undefined") return;

  let ctx: CanvasRenderingContext2D | null = null;
  try {
    ctx = canvas.getContext("2d");
  } catch {
    ctx = null;
  }
  if (!ctx) return;

  const ratio =
    typeof window !== "undefined" && Number.isFinite(window.devicePixelRatio)
      ? Math.max(1, window.devicePixelRatio)
      : 1;
  const pixelWidth = Math.round(geometry.width * ratio);
  const pixelHeight = Math.round(geometry.height * ratio);
  if (canvas.width !== pixelWidth) canvas.width = pixelWidth;
  if (canvas.height !== pixelHeight) canvas.height = pixelHeight;

  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  ctx.clearRect(0, 0, geometry.width, geometry.height);

  const colors = readColors(canvas);
  drawSchematicBackground(ctx, geometry.width, geometry.height, colors);
  drawRouteLayer(ctx, geometry, selection, layers.routes);
  drawOrderLayer(ctx, geometry, clusters, selection, layers.orders, layers.clusters);
  drawRiderLayer(ctx, geometry, selection, layers.riders);
  drawStoreLayer(ctx, geometry, selection, layers.stores);
}

function findSelection(
  geometry: ReturnType<typeof buildMapGeometry>,
  selection: MapSelection
): { order?: ProjectedOrder; rider?: ProjectedRider; store: boolean } {
  if (!selection) return { store: true };
  if (selection.kind === "order") {
    return {
      order: geometry.orders.find((order) => order.id === selection.id),
      store: false,
    };
  }
  if (selection.kind === "rider") {
    return {
      rider: geometry.riders.find((rider) => rider.id === selection.id),
      store: false,
    };
  }
  return { store: true };
}

function selectionFromCluster(cluster: MapCluster<ProjectedOrder>): MapSelection {
  if (cluster.points.length === 0) return null;
  if (cluster.count === 1) {
    return { kind: "order", id: cluster.points[0].id };
  }
  // Deterministically focus the highest-priority order in a dense cell.
  let chosen = cluster.points[0];
  for (const point of cluster.points.slice(1)) {
    const higherPriority = point.priority > chosen.priority;
    const samePriorityEarlierId = point.priority === chosen.priority && point.id < chosen.id;
    if (higherPriority || samePriorityEarlierId) chosen = point;
  }
  return { kind: "order", id: chosen.id };
}

function hitTestVisibleMap({
  geometry,
  clusters,
  layers,
  x,
  y,
}: {
  geometry: ReturnType<typeof buildMapGeometry>;
  clusters: readonly MapCluster<ProjectedOrder>[];
  layers: MapLayerVisibility;
  x: number;
  y: number;
}): MapSelection {
  let best: { selection: MapSelection; distance: number } = {
    selection: null,
    distance: Infinity,
  };
  const consider = (selection: MapSelection, px: number, py: number, threshold: number) => {
    if (!selection) return;
    const distance = Math.hypot(px - x, py - y);
    if (distance <= threshold && distance < best.distance) {
      best = { selection, distance };
    }
  };

  if (layers.orders) {
    for (const cluster of clusters) {
      const threshold = cluster.count > 1 ? clusterRadius(cluster.count) + 4 : 15;
      consider(selectionFromCluster(cluster), cluster.x, cluster.y, threshold);
    }
  }
  if (layers.riders) {
    for (const rider of geometry.riders) {
      consider({ kind: "rider", id: rider.id }, rider.x, rider.y, 17);
    }
  }
  if (layers.stores) {
    consider(
      { kind: "store", id: geometry.store.id },
      geometry.storePoint.x,
      geometry.storePoint.y,
      22
    );
  }
  return best.selection;
}

function riderIdentityLabel(rider: ProjectedRider | undefined): {
  label: string;
  entity: RiderResponse | null;
} {
  if (!rider) return { label: "", entity: null };
  return { label: rider.label, entity: rider.rider.rider };
}

export function MapCanvas({
  orders,
  riders,
  assignments,
  store,
  testId = "cairo-map",
  viewport,
  initialLayers,
  clusterThreshold = DEFAULT_CLUSTER_THRESHOLD,
  clusterCellSize = DEFAULT_CLUSTER_CELL_SIZE,
  zoom = 11,
  tileStatus = "unavailable",
  selection: controlledSelection,
  onSelectionChange,
}: MapCanvasProps) {
  const t = useLocalizedText();
  const [internalSelection, setInternalSelection] = useState<MapSelection>(null);
  const isSelectionControlled = controlledSelection !== undefined;
  const activeSelection = isSelectionControlled ? controlledSelection : internalSelection;
  const [layers, setLayers] = useState<MapLayerVisibility>(() => ({
    ...DEFAULT_MAP_LAYERS,
    ...initialLayers,
  }));
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  const resolvedViewport = viewport ?? DEFAULT_MAP_VIEWPORT;

  const fullGeometry = useMemo(
    () => buildMapGeometry({ orders, riders, assignments, store }),
    [orders, riders, assignments, store]
  );
  const geometry = useMemo(
    () => filterGeometryToViewport(fullGeometry, resolvedViewport),
    [fullGeometry, resolvedViewport]
  );

  const orderClusters = useMemo<MapCluster<ProjectedOrder>[]>(() => {
    if (!layers.orders) return [];
    return clusterMapPoints(geometry.orders, {
      threshold: clusterThreshold,
      cellSize: clusterCellSize,
      zoom,
      enabled: layers.clusters,
    });
  }, [geometry.orders, layers.orders, layers.clusters, clusterThreshold, clusterCellSize, zoom]);

  const found = findSelection(geometry, activeSelection);
  const hasSelection =
    activeSelection === null ||
    Boolean(found.order) ||
    Boolean(found.rider) ||
    found.store;
  const effectiveSelection: MapSelection = hasSelection ? activeSelection : null;

  const updateSelection = useCallback(
    (next: MapSelection) => {
      if (!isSelectionControlled) {
        setInternalSelection(next);
      }
      onSelectionChange?.(next);
    },
    [isSelectionControlled, onSelectionChange]
  );

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    drawGeometry(canvas, geometry, orderClusters, layers, effectiveSelection);
  }, [geometry, orderClusters, layers, effectiveSelection]);

  useEffect(() => {
    if (!canvasRef.current) return;
    const observer = new MutationObserver(() => {
      const canvas = canvasRef.current;
      if (canvas) {
        drawGeometry(canvas, geometry, orderClusters, layers, effectiveSelection);
      }
    });
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["data-theme", "class"],
    });
    return () => observer.disconnect();
  }, [geometry, orderClusters, layers, effectiveSelection]);

  const handleCanvasClick = useCallback(
    (event: ReactMouseEvent<HTMLCanvasElement>) => {
      const canvas = canvasRef.current;
      if (!canvas) return;
      const rect = canvas.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) return;
      const x = ((event.clientX - rect.left) / rect.width) * geometry.width;
      const y = ((event.clientY - rect.top) / rect.height) * geometry.height;
      if (!Number.isFinite(x) || !Number.isFinite(y)) return;
      updateSelection(hitTestVisibleMap({ geometry, clusters: orderClusters, layers, x, y }));
    },
    [geometry, orderClusters, layers, updateSelection]
  );

  const selectedOrder = found.order;
  const selectedRider = found.rider;
  const { label: selectedRiderLabel, entity: selectedRiderEntity } =
    riderIdentityLabel(selectedRider);
  const storeLabel = geometry.store.label;

  const orderCount = geometry.orders.length;
  const riderCount = geometry.riders.length;
  const routeCount = geometry.routes.length;
  const clusterCount = orderClusters.filter((cluster) => cluster.count > 1).length;
  const renderedOrderPrimitives = layers.orders ? orderClusters.length : 0;
  const isEmpty = orderCount === 0 && routeCount === 0 && riderCount === 0;

  const tileMessage =
    tileStatus === "error"
      ? t("map.tiles.error")
      : tileStatus === "available"
        ? t("map.tiles.available")
        : t("map.tiles.unavailable");

  return (
    <div className="map-shell">
      <div className="map-canvas" data-tile-state={tileStatus}>
        <canvas
          ref={canvasRef}
          width={MAP_WIDTH}
          height={MAP_HEIGHT}
          className="cairo-map"
          role="img"
          tabIndex={0}
          aria-label={t("map.ariaLabel", {
            orders: orderCount,
            riders: riderCount,
            routes: routeCount,
            store: storeLabel,
          })}
          data-testid={testId}
          data-order-count={orderCount}
          data-rider-count={riderCount}
          data-route-count={routeCount}
          data-cluster-count={clusterCount}
          data-rendered-order-primitives={renderedOrderPrimitives}
          onClick={handleCanvasClick}
          onKeyDown={(event) => {
            if (event.key === "Escape") updateSelection(null);
          }}
        />

        <div className="map-hud map-hud--top">
          <span className="map-hud__title">{t("map.title")}</span>
          <span
            className="map-hud__sub"
            data-testid="map-tile-fallback"
            data-tile-state={tileStatus}
            role={tileStatus === "error" ? "alert" : "status"}
          >
            {tileMessage}
          </span>
          <span className="map-hud__sub">{t("map.tiles.fallbackNote")}</span>
        </div>

        {isEmpty && (
          <div
            className="map-hud"
            style={{
              top: "50%",
              left: "50%",
              transform: "translate(-50%, -50%)",
              pointerEvents: "none",
            }}
            data-testid="map-empty-state"
          >
            <span className="map-hud__title">{t("map.empty.title")}</span>
            <span className="map-hud__sub">{t("map.empty.description")}</span>
          </div>
        )}

        <div
          className="map-hud map-hud--bottom"
          role="list"
          aria-label={t("map.legend.label")}
        >
          <span className="map-legend-item" role="listitem">
            <span className="map-legend-dot map-legend-dot--store" /> {t("map.legend.store")}
          </span>
          <span className="map-legend-item" role="listitem">
            <span className="map-legend-dot map-legend-dot--order" /> {t("map.legend.order")}
          </span>
          <span className="map-legend-item" role="listitem">
            <span className="map-legend-dot map-legend-dot--rider" /> {t("map.legend.rider")}
          </span>
          <span className="map-legend-item" role="listitem">
            <span className="map-legend-line" /> {t("map.legend.route")}
          </span>
          <span className="map-legend-item" role="listitem">
            <span
              className="map-legend-dot"
              style={{ background: CLUSTER_COLOR }}
              aria-hidden="true"
            />{" "}
            {t("map.legend.cluster")}
          </span>
        </div>

        <div
          style={{
            position: "absolute",
            right: 12,
            bottom: 10,
            padding: "3px 8px",
            borderRadius: 8,
            background: "var(--glass, rgba(8, 13, 23, 0.72))",
            border: "1px solid var(--border, rgba(148, 163, 184, 0.2))",
            color: "var(--text-dim, #64748b)",
            fontSize: 9.5,
            pointerEvents: "none",
          }}
          data-testid="map-attribution"
        >
          {t("map.legend.attribution")}
        </div>
      </div>

      <div
        className="map-toolbar"
        role="group"
        aria-label={t("map.layers.label")}
        data-testid="map-toolbar"
        style={{
          display: "flex",
          flexWrap: "wrap",
          alignItems: "center",
          gap: 8,
          padding: "10px 12px",
          borderBottom: "1px solid var(--border)",
        }}
      >
        <span className="eyebrow" style={{ margin: 0 }}>
          {t("map.layers.label")}
        </span>
        {LAYER_IDS.map((layerId) => {
          const visible = layers[layerId];
          return (
            <button
              key={layerId}
              type="button"
              className="chip"
              aria-pressed={visible}
              data-testid={`map-layer-toggle-${layerId}`}
              data-layer={layerId}
              onClick={() =>
                setLayers((previous) => ({
                  ...previous,
                  [layerId]: !previous[layerId],
                }))
              }
              style={{
                cursor: "pointer",
                opacity: visible ? 1 : 0.55,
                borderStyle: visible ? "solid" : "dashed",
              }}
            >
              {t(LAYER_LABEL_KEYS[layerId])}
            </button>
          );
        })}
        <span
          className="chip chip--small mono"
          data-testid="map-cluster-summary"
          data-cluster-count={clusterCount}
          data-rendered-order-primitives={renderedOrderPrimitives}
        >
          {t("map.clusterSummary", {
            rendered: renderedOrderPrimitives,
            orders: orderCount,
            clusters: clusterCount,
          })}
        </span>
      </div>

      <div className="map-selection" data-testid="map-selection">
        {selectedOrder ? (
          <>
            <div>
              <p className="eyebrow">{t("map.selection.orderEyebrow")}</p>
              <strong>...{shortId(selectedOrder.id, 3)}</strong>
              <span className="muted-copy">
                {t("map.selection.orderStatus", {
                  status: selectedOrder.order.status.replaceAll("_", " "),
                  priority: selectedOrder.order.priority,
                })}
              </span>
            </div>
            <div>
              <p className="eyebrow">{t("map.selection.basket")}</p>
              <strong>{formatGrams(selectedOrder.order.weight_g)}</strong>
              <span className="muted-copy">
                {t("map.selection.items", { count: selectedOrder.order.items.length })}
              </span>
            </div>
            <div>
              <p className="eyebrow">{t("map.selection.promise")}</p>
              <strong>
                {formatCairoTime(selectedOrder.order.promised_by)} {t("map.selection.cairo")}
              </strong>
              <span className="muted-copy">
                {selectedOrder.hasAssignment
                  ? t("map.selection.inPlan")
                  : t("map.selection.awaitingAssignment")}
              </span>
            </div>
          </>
        ) : selectedRider ? (
          <>
            <div>
              <p className="eyebrow">{t("map.selection.riderEyebrow")}</p>
              <strong>
                {selectedRiderEntity
                  ? t("map.selection.riderIdentity", {
                      label: selectedRiderLabel,
                      id: shortId(selectedRiderEntity.id, 3),
                    })
                  : selectedRiderLabel}
              </strong>
              <span className="muted-copy">
                {selectedRiderEntity
                  ? selectedRiderEntity.vehicle_type
                  : t("map.selection.derivedRider")}
              </span>
            </div>
            <div>
              <p className="eyebrow">{t("map.selection.availability")}</p>
              <strong>{selectedRider.status}</strong>
              <span className="muted-copy">
                {selectedRider.rider.isBusy
                  ? t("map.selection.onRoute")
                  : t("map.selection.idle")}
              </span>
            </div>
            <div>
              <p className="eyebrow">{t("map.selection.load")}</p>
              <strong>
                {t("map.selection.plannedOrders", {
                  count: selectedRider.rider.assignmentCount,
                })}
              </strong>
              <span className="muted-copy">
                {selectedRiderEntity
                  ? t("map.selection.riderCapacity", {
                      active: selectedRiderEntity.active_orders_count,
                      capacity: selectedRiderEntity.capacity.max_orders,
                      weight: formatGrams(selectedRiderEntity.active_weight_g),
                      maxWeight: formatGrams(selectedRiderEntity.capacity.max_weight_g),
                    })
                  : t("map.selection.noRiderSnapshot")}
              </span>
            </div>
          </>
        ) : found.store && activeSelection?.kind === "store" ? (
          <>
            <div>
              <p className="eyebrow">{t("map.selection.storeEyebrow")}</p>
              <strong>{storeLabel}</strong>
              <span className="muted-copy">{t("map.selection.storeAnchor")}</span>
            </div>
            <div>
              <p className="eyebrow">{t("map.selection.activeQueue")}</p>
              <strong>
                {t("map.selection.newOrders", {
                  count: geometry.orders.filter((order) => order.status === "created").length,
                })}
              </strong>
              <span className="muted-copy">
                {t("map.selection.totalDataset", { count: orderCount })}
              </span>
            </div>
            <div>
              <p className="eyebrow">{t("map.selection.routes")}</p>
              <strong>{t("map.selection.riderRoutes", { count: routeCount })}</strong>
              <span className="muted-copy">
                {t("map.selection.plannedStops", { count: assignments.length })}
              </span>
            </div>
          </>
        ) : (
          <p className="muted-copy map-hint">{t("map.selection.hint")}</p>
        )}
      </div>
    </div>
  );
}
