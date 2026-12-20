import { useState } from "react";
import type { AssignmentDTO, OrderResponse, RiderResponse } from "../../api/types";
import { formatGrams, shortId } from "../../lib/format";

const MAP_WIDTH = 820;
const MAP_HEIGHT = 470;
const PADDING = 46;
const LON_MIN = 31.14;
const LON_MAX = 31.53;
const LAT_MIN = 29.925;
const LAT_MAX = 30.135;

const STORE_COORDINATE: [number, number] = [31.343, 30.073];

interface CairoMapProps {
  orders: OrderResponse[];
  riders: RiderResponse[];
  assignments: AssignmentDTO[];
}

type Selection =
  | { kind: "order"; id: string }
  | { kind: "rider"; id: string }
  | { kind: "store"; id: string }
  | null;

function project(longitude: number, latitude: number): { x: number; y: number } {
  const x = PADDING + ((longitude - LON_MIN) / (LON_MAX - LON_MIN)) * (MAP_WIDTH - PADDING * 2);
  const y = PADDING + ((LAT_MAX - latitude) / (LAT_MAX - LAT_MIN)) * (MAP_HEIGHT - PADDING * 2);
  return {
    x: Math.max(22, Math.min(MAP_WIDTH - 22, x)),
    y: Math.max(22, Math.min(MAP_HEIGHT - 22, y)),
  };
}

function riderLabel(rider: RiderResponse, riders: RiderResponse[]): string {
  const index = riders.findIndex((item) => item.id === rider.id);
  return index >= 0 ? `R${index + 1}` : "R";
}

function orderNumber(order: OrderResponse): string {
  return order.id.slice(-2);
}

function assignmentLabel(status: OrderResponse["status"]): string {
  return status.replace("_", " ");
}

export function CairoMap({ orders, riders, assignments }: CairoMapProps) {
  const [selection, setSelection] = useState<Selection>(null);

  const ordersById = new Map(orders.map((order) => [order.id, order]));
  const ridersById = new Map(riders.map((rider) => [rider.id, rider]));
  const selectedOrder = selection?.kind === "order" ? ordersById.get(selection.id) : undefined;
  const selectedRider = selection?.kind === "rider" ? ridersById.get(selection.id) : undefined;

  const rideGroups = new Map<string, AssignmentDTO[]>();
  for (const assignment of assignments) {
    if (!ordersById.has(assignment.order_id) || !ridersById.has(assignment.rider_id)) continue;
    const existing = rideGroups.get(assignment.rider_id) ?? [];
    existing.push(assignment);
    rideGroups.set(assignment.rider_id, existing);
  }

  const routeEntries = Array.from(rideGroups.entries()).map(([riderId, list]) => ({
    riderId,
    assignments: [...list].sort((a, b) => a.sequence - b.sequence),
  }));

  const selectedStore = selection?.kind === "store";

  return (
    <div className="map-shell">
      <div className="map-canvas">
        <svg
          viewBox={`0 0 ${MAP_WIDTH} ${MAP_HEIGHT}`}
          className="cairo-map"
          role="img"
          aria-label="Schematic Cairo dispatch map with dark store, riders, orders, and planned routes"
          data-testid="cairo-map"
        >
          <defs>
            <pattern id="map-grid" width="40" height="40" patternUnits="userSpaceOnUse">
              <path d="M 40 0 L 0 0 0 40" className="map-grid-line" fill="none" />
            </pattern>
            <filter id="marker-glow" x="-60%" y="-60%" width="220%" height="220%">
              <feGaussianBlur stdDeviation="4" result="blur" />
              <feMerge>
                <feMergeNode in="blur" />
                <feMergeNode in="SourceGraphic" />
              </feMerge>
            </filter>
          </defs>

          <rect x="0" y="0" width={MAP_WIDTH} height={MAP_HEIGHT} className="map-land" rx="18" />
          <rect
            x="0"
            y="0"
            width={MAP_WIDTH}
            height={MAP_HEIGHT}
            fill="url(#map-grid)"
            rx="18"
            opacity="0.75"
          />

          <path
            d="M 122 18 C 190 118 112 210 166 314 C 202 388 178 432 168 470"
            className="map-road"
          />
          <path
            d="M 300 460 C 420 380 610 356 820 300"
            className="map-road"
          />
          <path
            d="M 0 235 C 150 250 260 196 390 238 C 560 294 690 222 820 268"
            className="map-road"
          />
          <path
            d="M 540 0 C 505 118 610 206 560 340 C 534 404 558 440 572 470"
            className="map-road"
          />
          <path
            d="M 0 390 C 150 350 225 412 355 390 C 510 362 615 418 820 360"
            className="map-road map-road--ring"
          />

          <path
            d="M 264 0 C 302 95 230 176 272 276 C 301 347 276 406 260 470"
            className="map-nile"
          />
          <path
            d="M 264 0 C 302 95 230 176 272 276 C 301 347 276 406 260 470"
            className="map-nile-highlight"
          />

          <text x="180" y="120" className="map-district">
            SHUBRA
          </text>
          <text x="590" y="116" className="map-district">
            HELIOPOLIS
          </text>
          <text x="612" y="182" className="map-district">
            NASR CITY
          </text>
          <text x="362" y="264" className="map-district">
            DOWNTOWN
          </text>
          <text x="320" y="324" className="map-district">
            ZAMALEK
          </text>
          <text x="122" y="344" className="map-district">
            GIZA
          </text>
          <text x="446" y="406" className="map-district">
            MAADI
          </text>
          <text x="678" y="392" className="map-district">
            NEW CAIRO
          </text>
          <text x="286" y="228" className="map-river-label" transform="rotate(76 286 228)">
            NILE
          </text>

          {routeEntries.map((entry, index) => {
            const rider = ridersById.get(entry.riderId);
            if (!rider) return null;
            const riderPoint = project(
              rider.current_location.coordinates[0],
              rider.current_location.coordinates[1]
            );
            const stopPoints = entry.assignments
              .map((assignment) => ordersById.get(assignment.order_id))
              .filter((order): order is OrderResponse => Boolean(order))
              .map((order) =>
                project(order.customer_location.coordinates[0], order.customer_location.coordinates[1])
              );
            const points = [riderPoint, ...stopPoints]
              .map((point) => `${point.x.toFixed(1)},${point.y.toFixed(1)}`)
              .join(" ");
            return (
              <g key={`route-${entry.riderId}`} className="map-route-group">
                <polyline
                  points={points}
                  className={`map-route map-route--${(index % 4) + 1}`}
                />
                {stopPoints.map((point, stopIndex) => (
                  <circle
                    key={`stop-${entry.riderId}-${stopIndex}`}
                    cx={point.x}
                    cy={point.y}
                    r={13}
                    className="map-stop-halo"
                  />
                ))}
              </g>
            );
          })}

          <g
            transform={`translate(${project(STORE_COORDINATE[0], STORE_COORDINATE[1]).x}, ${
              project(STORE_COORDINATE[0], STORE_COORDINATE[1]).y
            })`}
            role="button"
            tabIndex={0}
            aria-label="Dark store DS-01"
            className="map-marker map-marker--store"
            onClick={() => setSelection({ kind: "store", id: "DS-01" })}
            onKeyDown={(event) => {
              if (event.key === "Enter" || event.key === " ") {
                event.preventDefault();
                setSelection({ kind: "store", id: "DS-01" });
              }
            }}
          >
            {(selectedStore || selection === null) && <circle r="23" className="map-marker__ring" />}
            <rect x="-15" y="-15" width="30" height="30" rx="9" className="map-store-shape" />
            <path
              d="M -7 2 V -5 L 0 -9 L 7 -5 V 2 M -3 2 V -2 H 3 V 2"
              className="map-store-glyph"
              fill="none"
            />
          </g>

          {orders.map((order) => {
            const point = project(
              order.customer_location.coordinates[0],
              order.customer_location.coordinates[1]
            );
            const isSelected = selection?.kind === "order" && selection.id === order.id;
            return (
              <g
                key={order.id}
                transform={`translate(${point.x}, ${point.y})`}
                role="button"
                tabIndex={0}
                aria-label={`Order ${shortId(order.id)} ${assignmentLabel(order.status)} priority ${order.priority}`}
                className={`map-marker map-marker--order map-marker--${order.status} ${
                  isSelected ? "map-marker--selected" : ""
                }`}
                onClick={() => setSelection({ kind: "order", id: order.id })}
                onKeyDown={(event) => {
                  if (event.key === "Enter" || event.key === " ") {
                    event.preventDefault();
                    setSelection({ kind: "order", id: order.id });
                  }
                }}
              >
                <circle r="16" className="map-marker__hit" />
                {isSelected && <circle r="18" className="map-marker__ring" />}
                <circle r="11" className="map-order-shape" />
                <text textAnchor="middle" dominantBaseline="central" className="map-order-label">
                  {orderNumber(order)}
                </text>
                {order.priority >= 3 && (
                  <circle cx="10" cy="-10" r="4.5" className="map-priority-dot" />
                )}
              </g>
            );
          })}

          {riders.map((rider) => {
            const point = project(
              rider.current_location.coordinates[0],
              rider.current_location.coordinates[1]
            );
            const isSelected = selection?.kind === "rider" && selection.id === rider.id;
            return (
              <g
                key={rider.id}
                transform={`translate(${point.x}, ${point.y})`}
                role="button"
                tabIndex={0}
                aria-label={`Rider ${shortId(rider.id)} ${rider.status}`}
                className={`map-marker map-marker--rider map-marker--rider-${rider.status} ${
                  isSelected ? "map-marker--selected" : ""
                }`}
                onClick={() => setSelection({ kind: "rider", id: rider.id })}
                onKeyDown={(event) => {
                  if (event.key === "Enter" || event.key === " ") {
                    event.preventDefault();
                    setSelection({ kind: "rider", id: rider.id });
                  }
                }}
              >
                <circle r="18" className="map-marker__hit" />
                {rider.is_busy && rider.status === "available" && (
                  <circle r="18" className="map-rider-pulse" filter="url(#marker-glow)" />
                )}
                {isSelected && <circle r="20" className="map-marker__ring" />}
                <circle r="15" className="map-rider-shape" />
                <text textAnchor="middle" dominantBaseline="central" className="map-rider-label">
                  {riderLabel(rider, riders)}
                </text>
              </g>
            );
          })}
        </svg>

        <div className="map-hud map-hud--top">
          <span className="map-hud__title">Cairo operations schematic</span>
          <span className="map-hud__sub">Prototype geometry · no external tiles</span>
        </div>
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
      </div>

      <div className="map-selection" data-testid="map-selection">
        {selectedOrder ? (
          <>
            <div>
              <p className="eyebrow">Selected order</p>
              <strong>...{shortId(selectedOrder.id, 3)}</strong>
              <span className="muted-copy">
                {selectedOrder.status.replaceAll("_", " ")} · priority {selectedOrder.priority}
              </span>
            </div>
            <div>
              <p className="eyebrow">Basket</p>
              <strong>{formatGrams(selectedOrder.weight_g)}</strong>
              <span className="muted-copy">{selectedOrder.items.length} line items</span>
            </div>
            <div>
              <p className="eyebrow">Promise</p>
              <strong>{selectedOrder.promised_by.slice(11, 16)} UTC</strong>
              <span className="muted-copy">
                {assignments.some((assignment) => assignment.order_id === selectedOrder.id)
                  ? "In current plan"
                  : "Awaiting assignment"}
              </span>
            </div>
          </>
        ) : selectedRider ? (
          <>
            <div>
              <p className="eyebrow">Selected rider</p>
              <strong>...{shortId(selectedRider.id, 3)}</strong>
              <span className="muted-copy">{selectedRider.vehicle_type}</span>
            </div>
            <div>
              <p className="eyebrow">Availability</p>
              <strong>{selectedRider.status}</strong>
              <span className="muted-copy">{selectedRider.is_busy ? "On active route" : "Idle"}</span>
            </div>
            <div>
              <p className="eyebrow">Load</p>
              <strong>
                {selectedRider.active_orders_count}/{selectedRider.capacity.max_orders} orders
              </strong>
              <span className="muted-copy">
                {formatGrams(selectedRider.active_weight_g)} / {formatGrams(selectedRider.capacity.max_weight_g)}
              </span>
            </div>
          </>
        ) : selectedStore ? (
          <>
            <div>
              <p className="eyebrow">Selected node</p>
              <strong>DS-01 Dark Store</strong>
              <span className="muted-copy">Nasr City</span>
            </div>
            <div>
              <p className="eyebrow">Active queue</p>
              <strong>{orders.filter((order) => order.status === "created").length} new orders</strong>
              <span className="muted-copy">{orders.length} total in mock dataset</span>
            </div>
            <div>
              <p className="eyebrow">Routes</p>
              <strong>{routeEntries.length} rider routes</strong>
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
