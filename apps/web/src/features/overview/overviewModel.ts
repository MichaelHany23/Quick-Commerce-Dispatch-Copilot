import type {
  AssignmentDTO,
  OrderResponse,
  RiderResponse,
  UUID,
} from "../../api/types";
import type { TranslationKey } from "../../i18n";

export type OrderFilter = "all" | "unassigned" | "high-risk" | "active";
export type RiderFilter = "all" | "active" | "available" | "busy" | "unavailable";

export interface OverviewFilterState {
  order: OrderFilter;
  rider: RiderFilter;
}

export const DEFAULT_OVERVIEW_FILTERS: OverviewFilterState = {
  order: "all",
  rider: "all",
};

export const HIGH_RISK_THRESHOLD = 0.6;

/**
 * Deterministic client-side late-risk heuristic for overview filtering.
 * The API exposes a calibrated score on order detail; the overview list view
 * only has order priority, status, promise window, and assignment explanation,
 * so this score stays explicit and reproducible for fixture tests.
 */
export function computeOrderRisk(
  order: OrderResponse,
  assignment: AssignmentDTO | null | undefined
): number {
  if (order.status === "delivered" || order.status === "cancelled") return 0;

  let score = 0.15;
  if (order.priority >= 3) score += 0.45;
  else if (order.priority >= 2) score += 0.18;

  if (!assignment) {
    score += 0.35 + (order.priority >= 3 ? 0.05 : order.priority >= 2 ? 0.02 : 0);
  } else {
    const slack = assignment.explanation.slack_s;
    if (Number.isFinite(slack)) {
      if (slack < 0) score += 0.3;
      else if (slack < 60) score += 0.15;
    }
  }

  return Math.min(1, Math.max(0, score));
}

export function isHighRiskOrder(
  order: OrderResponse,
  assignment: AssignmentDTO | null | undefined
): boolean {
  return computeOrderRisk(order, assignment) >= HIGH_RISK_THRESHOLD;
}

function assignmentByOrder(
  assignments: readonly AssignmentDTO[]
): Map<UUID, AssignmentDTO> {
  const map = new Map<UUID, AssignmentDTO>();
  for (const assignment of assignments) {
    if (!map.has(assignment.order_id)) {
      map.set(assignment.order_id, assignment);
    }
  }
  return map;
}

export function filterOrdersForMap(
  orders: readonly OrderResponse[],
  assignments: readonly AssignmentDTO[],
  filter: OrderFilter
): OrderResponse[] {
  if (filter === "all") return [...orders];

  const assigned = assignmentByOrder(assignments);
  switch (filter) {
    case "unassigned":
      return orders.filter((order) => !assigned.has(order.id));
    case "high-risk":
      return orders.filter((order) => isHighRiskOrder(order, assigned.get(order.id)));
    case "active":
      return orders.filter(
        (order) => order.status !== "delivered" && order.status !== "cancelled"
      );
    default:
      return [...orders];
  }
}

export function filterRidersForMap(
  riders: readonly RiderResponse[],
  assignments: readonly AssignmentDTO[],
  filter: RiderFilter
): RiderResponse[] {
  if (filter === "all") return [...riders];

  const assignedRiders = new Set(assignments.map((assignment) => assignment.rider_id));
  switch (filter) {
    case "active":
      return riders.filter(
        (rider) =>
          assignedRiders.has(rider.id) ||
          rider.is_busy ||
          rider.active_orders_count > 0
      );
    case "available":
      return riders.filter((rider) => rider.status === "available");
    case "busy":
      return riders.filter(
        (rider) => rider.is_busy || rider.active_orders_count > 0 || assignedRiders.has(rider.id)
      );
    case "unavailable":
      return riders.filter((rider) => rider.status !== "available");
    default:
      return [...riders];
  }
}

export interface FilteredOverviewMapData {
  orders: OrderResponse[];
  riders: RiderResponse[];
  assignments: AssignmentDTO[];
}

export function applyOverviewFilters({
  orders,
  riders,
  assignments,
  filters,
}: {
  orders: readonly OrderResponse[];
  riders: readonly RiderResponse[];
  assignments: readonly AssignmentDTO[];
  filters: OverviewFilterState;
}): FilteredOverviewMapData {
  const filteredOrders = filterOrdersForMap(orders, assignments, filters.order);
  const filteredRiders = filterRidersForMap(riders, assignments, filters.rider);
  const visibleOrderIds = new Set(filteredOrders.map((order) => order.id));

  let allowedRiderIds: Set<UUID> | null = null;
  if (filters.rider !== "all") {
    if (riders.length === 0) {
      // Live snapshots derive riders from plan assignments. Treat those
      // derived riders as active while rejecting unavailable/offline filters.
      allowedRiderIds =
        filters.rider === "active" ||
        filters.rider === "available" ||
        filters.rider === "busy"
          ? null
          : new Set<UUID>();
    } else {
      allowedRiderIds = new Set(filteredRiders.map((rider) => rider.id));
    }
  }

  const filteredAssignments = assignments.filter(
    (assignment) =>
      visibleOrderIds.has(assignment.order_id) &&
      (allowedRiderIds === null || allowedRiderIds.has(assignment.rider_id))
  );

  return {
    orders: filteredOrders,
    riders: filteredRiders,
    assignments: filteredAssignments,
  };
}

export interface ReplayStep {
  index: number;
  orderId: UUID;
  riderId: UUID;
  sequence: number;
  plannedPickupAt: string;
  plannedDeliveryAt: string;
  timestamp: number;
}

function parseTimestamp(value: string): number {
  const parsed = Date.parse(value);
  return Number.isFinite(parsed) ? parsed : 0;
}

export function buildReplaySteps(assignments: readonly AssignmentDTO[]): ReplayStep[] {
  return [...assignments]
    .sort((a, b) => {
      const timeA = parseTimestamp(a.planned_delivery_at);
      const timeB = parseTimestamp(b.planned_delivery_at);
      if (timeA !== timeB) return timeA - timeB;
      const pickupA = parseTimestamp(a.planned_pickup_at);
      const pickupB = parseTimestamp(b.planned_pickup_at);
      if (pickupA !== pickupB) return pickupA - pickupB;
      if (a.rider_id !== b.rider_id) return a.rider_id.localeCompare(b.rider_id);
      if (a.sequence !== b.sequence) return a.sequence - b.sequence;
      return a.order_id.localeCompare(b.order_id);
    })
    .map((assignment, index) => ({
      index,
      orderId: assignment.order_id,
      riderId: assignment.rider_id,
      sequence: assignment.sequence,
      plannedPickupAt: assignment.planned_pickup_at,
      plannedDeliveryAt: assignment.planned_delivery_at,
      timestamp: parseTimestamp(assignment.planned_delivery_at),
    }));
}

const KNOWN_DEGRADED_REASONS = new Set([
  "timeout_incumbent",
  "heuristic_fallback",
  "prior_plan_retained",
  "travel_time_fallback",
]);

export function degradedReasonKey(reason: string | null | undefined): TranslationKey {
  if (reason === "timeout_incumbent") return "plan.degraded.reason.timeout_incumbent";
  if (reason === "heuristic_fallback") return "plan.degraded.reason.heuristic_fallback";
  if (reason === "prior_plan_retained") return "plan.degraded.reason.prior_plan_retained";
  if (reason === "travel_time_fallback") return "plan.degraded.reason.travel_time_fallback";
  return "plan.degraded.reason.unknown";
}

export function isKnownDegradedReason(reason: string | null | undefined): boolean {
  return typeof reason === "string" && KNOWN_DEGRADED_REASONS.has(reason);
}

const PLAN_STATUS_KEYS: Record<string, TranslationKey> = {
  queued: "plan.status.queued",
  running: "plan.status.running",
  succeeded: "plan.status.succeeded",
  degraded: "plan.status.degraded",
  failed: "plan.status.failed",
  no_plan: "plan.status.no_plan",
};

export function planStatusKey(status: string): TranslationKey {
  return PLAN_STATUS_KEYS[status] ?? "plan.status.no_plan";
}
