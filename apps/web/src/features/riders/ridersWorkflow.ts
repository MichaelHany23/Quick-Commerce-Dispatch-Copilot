import { buildCsv } from "../../api/csv";
import type {
  RiderResponse,
  RiderStatus,
  VehicleType,
} from "../../api/types";

export type RiderStatusFilter = "all" | RiderStatus;
export type RiderVehicleFilter = "all" | VehicleType;
export type RiderSortKey =
  | "id"
  | "status"
  | "vehicle_type"
  | "active_orders_count"
  | "active_weight_g"
  | "shift_start";
export type SortDirection = "asc" | "desc";

export interface RiderFilters {
  query: string;
  status: RiderStatusFilter;
  vehicle: RiderVehicleFilter;
}

export interface RiderSortState {
  key: RiderSortKey;
  direction: SortDirection;
}

export const DEFAULT_RIDER_SORT: RiderSortState = {
  key: "id",
  direction: "asc",
};

const STATUS_RANK: Record<RiderStatus, number> = {
  available: 0,
  unavailable: 1,
  offline: 2,
};

export function filterRiders(
  riders: readonly RiderResponse[],
  filters: RiderFilters
): RiderResponse[] {
  const query = filters.query.trim().toLowerCase();
  return riders.filter((rider) => {
    if (filters.status !== "all" && rider.status !== filters.status) return false;
    if (filters.vehicle !== "all" && rider.vehicle_type !== filters.vehicle) return false;
    if (!query) return true;
    const haystack = [
      rider.id,
      rider.store_id,
      rider.status,
      rider.vehicle_type,
      rider.is_busy ? "on active route busy" : "no active route idle",
      `${rider.active_orders_count}/${rider.capacity.max_orders}`,
      `${rider.active_weight_g}/${rider.capacity.max_weight_g}`,
    ]
      .join(" ")
      .toLowerCase();
    return haystack.includes(query);
  });
}

function compareRiders(a: RiderResponse, b: RiderResponse, key: RiderSortKey): number {
  switch (key) {
    case "status":
      return STATUS_RANK[a.status] - STATUS_RANK[b.status];
    case "vehicle_type":
      return a.vehicle_type.localeCompare(b.vehicle_type);
    case "active_orders_count":
      return a.active_orders_count - b.active_orders_count;
    case "active_weight_g":
      return a.active_weight_g - b.active_weight_g;
    case "shift_start": {
      const left = Date.parse(a.shift_start);
      const right = Date.parse(b.shift_start);
      return (Number.isFinite(left) ? left : 0) - (Number.isFinite(right) ? right : 0);
    }
    case "id":
    default:
      return a.id.localeCompare(b.id);
  }
}

export function sortRiders(
  riders: readonly RiderResponse[],
  sort: RiderSortState
): RiderResponse[] {
  const multiplier = sort.direction === "desc" ? -1 : 1;
  return [...riders].sort((a, b) => {
    const primary = compareRiders(a, b, sort.key) * multiplier;
    if (primary !== 0) return primary;
    return a.id.localeCompare(b.id);
  });
}

export function exportRidersToCsv(riders: readonly RiderResponse[]): string {
  const rows: unknown[][] = [
    [
      "id",
      "store_id",
      "status",
      "vehicle_type",
      "is_busy",
      "active_orders_count",
      "max_orders",
      "active_weight_g",
      "max_weight_g",
      "shift_start",
      "shift_end",
      "location_updated_at",
    ],
  ];

  for (const rider of riders) {
    rows.push([
      rider.id,
      rider.store_id,
      rider.status,
      rider.vehicle_type,
      rider.is_busy,
      rider.active_orders_count,
      rider.capacity.max_orders,
      rider.active_weight_g,
      rider.capacity.max_weight_g,
      rider.shift_start,
      rider.shift_end,
      rider.location_updated_at ?? "",
    ]);
  }

  return buildCsv(rows);
}
