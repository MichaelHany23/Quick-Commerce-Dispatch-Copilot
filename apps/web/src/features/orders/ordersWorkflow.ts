import { buildCsv } from "../../api/csv";
import type {
  AssignmentDTO,
  OrderResponse,
  OrderStatus,
  UUID,
} from "../../api/types";
import { computeOrderRisk } from "../overview/overviewModel";

export type OrderStatusFilter = "all" | OrderStatus;
export type OrderPriorityFilter = "all" | "high" | "standard";
export type OrderRiskFilter = "all" | "high" | "medium" | "low";
export type OrderRiskLevel = "high" | "medium" | "low";
export type OrderSortKey = "promised_by" | "priority" | "weight_g" | "status";
export type SortDirection = "asc" | "desc";

export const ORDERS_PAGE_SIZE = 25;
export const HIGH_RISK_THRESHOLD = 0.6;
export const MEDIUM_RISK_THRESHOLD = 0.3;

export interface OrderFilters {
  query: string;
  status: OrderStatusFilter;
  priority: OrderPriorityFilter;
  risk?: OrderRiskFilter;
}

export interface OrderSortState {
  key: OrderSortKey;
  direction: SortDirection;
}

export const DEFAULT_ORDER_SORT: OrderSortState = {
  key: "promised_by",
  direction: "asc",
};

export interface OrderRiskContext {
  assignments?: readonly AssignmentDTO[];
  riskByOrderId?: Record<UUID, number>;
}

const STATUS_RANK: Record<OrderStatus, number> = {
  created: 0,
  accepted: 1,
  picked_up: 2,
  delivered: 3,
  cancelled: 4,
};

export function orderRiskScore(
  order: OrderResponse,
  assignment: AssignmentDTO | null | undefined,
  riskByOrderId?: Record<UUID, number>
): number {
  const fixed = riskByOrderId?.[order.id];
  if (typeof fixed === "number" && Number.isFinite(fixed)) {
    return Math.min(1, Math.max(0, fixed));
  }
  return computeOrderRisk(order, assignment);
}

export function riskLevel(score: number): OrderRiskLevel {
  if (score >= HIGH_RISK_THRESHOLD) return "high";
  if (score >= MEDIUM_RISK_THRESHOLD) return "medium";
  return "low";
}

function assignmentIndex(
  assignments: readonly AssignmentDTO[] | undefined
): Map<UUID, AssignmentDTO> {
  const map = new Map<UUID, AssignmentDTO>();
  for (const assignment of assignments ?? []) {
    if (!map.has(assignment.order_id)) map.set(assignment.order_id, assignment);
  }
  return map;
}

export function filterOrders(
  orders: readonly OrderResponse[],
  filters: OrderFilters,
  context: OrderRiskContext = {}
): OrderResponse[] {
  const query = filters.query.trim().toLowerCase();
  const assignments = assignmentIndex(context.assignments);

  return orders.filter((order) => {
    if (filters.status !== "all" && order.status !== filters.status) return false;
    if (filters.priority === "high" && order.priority < 3) return false;
    if (filters.priority === "standard" && order.priority >= 3) return false;

    if (filters.risk && filters.risk !== "all") {
      const score = orderRiskScore(
        order,
        assignments.get(order.id),
        context.riskByOrderId
      );
      if (riskLevel(score) !== filters.risk) return false;
    }

    if (!query) return true;
    const haystack = [
      order.id,
      order.store_id,
      order.status,
      order.status.replace("_", " "),
      `priority ${order.priority}`,
      `p${order.priority}`,
      order.items.map((item) => `${item.sku} ${item.name}`).join(" "),
      String(order.weight_g),
    ]
      .join(" ")
      .toLowerCase();
    return haystack.includes(query);
  });
}

function compareOrders(a: OrderResponse, b: OrderResponse, key: OrderSortKey): number {
  switch (key) {
    case "priority":
      return a.priority - b.priority;
    case "weight_g":
      return a.weight_g - b.weight_g;
    case "status":
      return STATUS_RANK[a.status] - STATUS_RANK[b.status];
    case "promised_by": {
      const left = Date.parse(a.promised_by);
      const right = Date.parse(b.promised_by);
      const safeLeft = Number.isFinite(left) ? left : 0;
      const safeRight = Number.isFinite(right) ? right : 0;
      return safeLeft - safeRight;
    }
    default:
      return 0;
  }
}

export function sortOrders(
  orders: readonly OrderResponse[],
  sort: OrderSortState
): OrderResponse[] {
  const multiplier = sort.direction === "desc" ? -1 : 1;
  return [...orders].sort((a, b) => {
    const primary = compareOrders(a, b, sort.key) * multiplier;
    if (primary !== 0) return primary;
    return a.id.localeCompare(b.id);
  });
}

export interface OrderPage {
  items: OrderResponse[];
  page: number;
  totalPages: number;
  start: number;
  end: number;
  total: number;
}

export function paginateOrders(
  orders: readonly OrderResponse[],
  requestedPage: number,
  pageSize: number = ORDERS_PAGE_SIZE
): OrderPage {
  const safeSize = Math.max(1, Math.floor(pageSize));
  const total = orders.length;
  const totalPages = Math.max(1, Math.ceil(total / safeSize));
  const page = Math.min(Math.max(1, Math.floor(requestedPage) || 1), totalPages);
  const startIndex = (page - 1) * safeSize;
  const items = orders.slice(startIndex, startIndex + safeSize);
  return {
    items,
    page,
    totalPages,
    start: total === 0 ? 0 : startIndex + 1,
    end: Math.min(total, startIndex + items.length),
    total,
  };
}

export type OrdersCsvOptions = OrderRiskContext;

export function exportOrdersToCsv(
  orders: readonly OrderResponse[],
  options: OrdersCsvOptions = {}
): string {
  const assignments = assignmentIndex(options.assignments);
  const rows: unknown[][] = [
    [
      "id",
      "store_id",
      "status",
      "priority",
      "weight_g",
      "promised_by",
      "ready_at",
      "created_at",
      "late_risk_percent",
      "items",
    ],
  ];

  for (const order of orders) {
    const risk = orderRiskScore(order, assignments.get(order.id), options.riskByOrderId);
    const items = order.items
      .map((item) => `${item.sku} x${item.quantity} (${item.name})`)
      .join(" | ");
    rows.push([
      order.id,
      order.store_id,
      order.status,
      order.priority,
      order.weight_g,
      order.promised_by,
      order.ready_at,
      order.created_at,
      Math.round(risk * 100),
      items,
    ]);
  }

  return buildCsv(rows);
}
