import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { MouseEvent as ReactMouseEvent } from "react";
import type { AssignmentDTO, OrderResponse, RiderResponse } from "../../api/types";
import { formatCairoTime, formatGrams, shortId } from "../../lib/format";
import {
  buildMapGeometry,
  hitTestMapGeometry,
  MAP_HEIGHT,
  MAP_WIDTH,
  ORDER_STATUS_COLORS,
  RIDER_STATUS_COLORS,
  type MapGeometry,
  type MapSelection,
  type MapStoreInput,
  type ProjectedOrder,
  type ProjectedRider,
} from "./mapGeometry";

export interface MapCanvasProps {
  orders: readonly OrderResponse[];
  riders: readonly RiderResponse[];
  assignments: readonly AssignmentDTO[];
  store?: MapStoreInput;
  /** Overrides the map element test id (defaults to `cairo-map`). */
  testId?: string;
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
  geometry: MapGeometry,
  selection: MapSelection
): void {
  const highlighted = (riderId: string, orderIds: readonly string[]): boolean => {
    if (!selection) return false;
    if (selection.kind === "rider") return selection.id === riderId;
    if (selection.kind === "order") return orderIds.includes(selection.id);
    return false;
  };

  const drawOne = (route: MapGeometry["routes"][number], emphasis: boolean) => {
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

function drawOrderLayer(
  ctx: CanvasRenderingContext2D,
  geometry: MapGeometry,
  selection: MapSelection
): void {
  const groups = new Map<string, ProjectedOrder[]>();
  for (const order of geometry.orders) {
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

  const priorityOrders = geometry.orders.filter((order) => order.priority >= 3);
  if (priorityOrders.length > 0) {
    ctx.beginPath();
    for (const order of priorityOrders) {
      ctx.moveTo(order.x + 11.5, order.y - 8);
      ctx.arc(order.x + 9, order.y - 8, 2.6, 0, Math.PI * 2);
    }
    ctx.fillStyle = "#fb7185";
    ctx.fill();
  }

  if (geometry.orders.length <= 40) {
    ctx.fillStyle = "#ffffff";
    ctx.font = '700 8px "JetBrains Mono", Consolas, monospace';
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    for (const order of geometry.orders) {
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

function orderStatusKey(status: string): keyof typeof ORDER_STATUS_COLORS {
  return status === "created" ||
    status === "accepted" ||
    status === "picked_up" ||
    status === "delivered" ||
    status === "cancelled"
    ? status
    : "created";
}

function drawRiderLayer(
  ctx: CanvasRenderingContext2D,
  geometry: MapGeometry,
  selection: MapSelection
): void {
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
    ctx.fillStyle = rider.status === "available" || rider.status === "planned" ? "#03231f" : "#1c1300";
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
  geometry: MapGeometry,
  selection: MapSelection
): void {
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
  geometry: MapGeometry,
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
  drawRouteLayer(ctx, geometry, selection);
  drawOrderLayer(ctx, geometry, selection);
  drawRiderLayer(ctx, geometry, selection);
  drawStoreLayer(ctx, geometry, selection);
}

function findSelection(
  geometry: MapGeometry,
  selection: MapSelection
): { order?: ProjectedOrder; rider?: ProjectedRider; store: boolean } {
  if (!selection) return { store: true };
  if (selection.kind === "order") {
    return { order: geometry.orders.find((order) => order.id === selection.id), store: false };
  }
  if (selection.kind === "rider") {
    return { rider: geometry.riders.find((rider) => rider.id === selection.id), store: false };
  }
  return { store: true };
}

export function MapCanvas({
  orders,
  riders,
  assignments,
  store,
  testId = "cairo-map",
}: MapCanvasProps) {
  const [selection, setSelection] = useState<MapSelection>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  const geometry = useMemo(
    () => buildMapGeometry({ orders, riders, assignments, store }),
    [orders, riders, assignments, store]
  );

  const found = findSelection(geometry, selection);
  const hasSelection =
    selection === null || Boolean(found.order) || Boolean(found.rider) || found.store;
  const effectiveSelection: MapSelection = hasSelection ? selection : null;

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    drawGeometry(canvas, geometry, effectiveSelection);
  }, [geometry, effectiveSelection]);

  useEffect(() => {
    if (!canvasRef.current) return;
    const observer = new MutationObserver(() => {
      const canvas = canvasRef.current;
      if (canvas) drawGeometry(canvas, geometry, effectiveSelection);
    });
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["data-theme", "class"],
    });
    return () => observer.disconnect();
  }, [geometry, effectiveSelection]);

  const handleCanvasClick = useCallback(
    (event: ReactMouseEvent<HTMLCanvasElement>) => {
      const canvas = canvasRef.current;
      if (!canvas) return;
      const rect = canvas.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) return;
      const x = ((event.clientX - rect.left) / rect.width) * geometry.width;
      const y = ((event.clientY - rect.top) / rect.height) * geometry.height;
      if (!Number.isFinite(x) || !Number.isFinite(y)) return;
      setSelection(hitTestMapGeometry(geometry, x, y));
    },
    [geometry]
  );

  const selectedOrder = found.order;
  const selectedRider = found.rider;
  const selectedRiderEntity = selectedRider?.rider.rider ?? null;
  const selectedRiderLabel = selectedRider?.label ?? "";
  const storeLabel = geometry.store.label;

  const orderCount = geometry.orders.length;
  const riderCount = geometry.riders.length;
  const routeCount = geometry.routes.length;
  const isEmpty = orderCount === 0 && routeCount === 0 && riderCount === 0;

  return (
    <div className="map-shell">
      <div className="map-canvas">
        <canvas
          ref={canvasRef}
          width={MAP_WIDTH}
          height={MAP_HEIGHT}
          className="cairo-map"
          role="img"
          tabIndex={0}
          aria-label={`Schematic Cairo dispatch map: ${orderCount} orders, ${riderCount} riders, ${routeCount} planned routes, dark store ${storeLabel}`}
          data-testid={testId}
          data-order-count={orderCount}
          data-rider-count={riderCount}
          data-route-count={routeCount}
          onClick={handleCanvasClick}
          onKeyDown={(event) => {
            if (event.key === "Escape") setSelection(null);
          }}
        />

        <div className="map-hud map-hud--top">
          <span className="map-hud__title">Cairo operations map</span>
          <span className="map-hud__sub" data-testid="map-tile-fallback">
            Map tiles unavailable — schematic fallback
          </span>
        </div>

        {isEmpty && (
          <div
            className="map-hud"
            style={{ top: "50%", left: "50%", transform: "translate(-50%, -50%)", pointerEvents: "none" }}
            data-testid="map-empty-state"
          >
            <span className="map-hud__title">No orders in this window</span>
            <span className="map-hud__sub">Showing the dark store only — no routes or markers yet.</span>
          </div>
        )}

        <div className="map-hud map-hud--bottom">
          <span className="map-legend-item">
            <span className="map-legend-dot map-legend-dot--store" /> Store
          </span>
          <span className="map-legend-item">
            <span className="map-legend-dot map-legend-dot--order" /> Order
          </span>
          <span className="map-legend-item">
            <span className="map-legend-dot map-legend-dot--rider" /> Rider
          </span>
          <span className="map-legend-item">
            <span className="map-legend-line" /> Planned route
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
          © OpenStreetMap contributors · schematic geometry, not for navigation
        </div>
      </div>

      <div className="map-selection" data-testid="map-selection">
        {selectedOrder ? (
          <>
            <div>
              <p className="eyebrow">Selected order</p>
              <strong>...{shortId(selectedOrder.id, 3)}</strong>
              <span className="muted-copy">
                {selectedOrder.order.status.replaceAll("_", " ")} · priority{" "}
                {selectedOrder.order.priority}
              </span>
            </div>
            <div>
              <p className="eyebrow">Basket</p>
              <strong>{formatGrams(selectedOrder.order.weight_g)}</strong>
              <span className="muted-copy">{selectedOrder.order.items.length} line items</span>
            </div>
            <div>
              <p className="eyebrow">Promise</p>
              <strong>{formatCairoTime(selectedOrder.order.promised_by)} Cairo</strong>
              <span className="muted-copy">
                {selectedOrder.hasAssignment ? "In current plan" : "Awaiting assignment"}
              </span>
            </div>
          </>
        ) : selectedRider ? (
          <>
            <div>
              <p className="eyebrow">Selected rider</p>
              <strong>
                {selectedRiderLabel}
                {selectedRiderEntity ? ` · ...${shortId(selectedRiderEntity.id, 3)}` : ""}
              </strong>
              <span className="muted-copy">
                {selectedRiderEntity
                  ? selectedRiderEntity.vehicle_type
                  : "Derived from the current plan"}
              </span>
            </div>
            <div>
              <p className="eyebrow">Availability</p>
              <strong>{selectedRider.status}</strong>
              <span className="muted-copy">
                {selectedRider.rider.isBusy ? "On active route" : "Idle"}
              </span>
            </div>
            <div>
              <p className="eyebrow">Load</p>
              <strong>{selectedRider.rider.assignmentCount} planned orders</strong>
              <span className="muted-copy">
                {selectedRiderEntity
                  ? `${selectedRiderEntity.active_orders_count}/${selectedRiderEntity.capacity.max_orders} active · ${formatGrams(selectedRiderEntity.active_weight_g)}/${formatGrams(selectedRiderEntity.capacity.max_weight_g)}`
                  : "No rider snapshot available"}
              </span>
            </div>
          </>
        ) : found.store && selection?.kind === "store" ? (
          <>
            <div>
              <p className="eyebrow">Selected node</p>
              <strong>{storeLabel}</strong>
              <span className="muted-copy">Dark store anchor</span>
            </div>
            <div>
              <p className="eyebrow">Active queue</p>
              <strong>
                {geometry.orders.filter((order) => order.status === "created").length} new orders
              </strong>
              <span className="muted-copy">{orderCount} total in current dataset</span>
            </div>
            <div>
              <p className="eyebrow">Routes</p>
              <strong>{routeCount} rider routes</strong>
              <span className="muted-copy">{assignments.length} planned stops</span>
            </div>
          </>
        ) : (
          <p className="muted-copy map-hint">
            Click an order, rider, or store marker on the schematic map to inspect it.
          </p>
        )}
      </div>
    </div>
  );
}
