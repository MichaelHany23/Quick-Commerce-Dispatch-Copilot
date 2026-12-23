import type { AssignmentDTO, OrderResponse, UUID } from "../../api/types";
import { Icon } from "../../components/Icon";
import { useLocalizedText } from "../overview/useLocalizedText";
import { formatCairoTime, formatGrams, shortId } from "../../lib/format";
import {
  orderRiskScore,
  riskLevel,
  type OrderSortKey,
  type OrderSortState,
} from "./ordersWorkflow";

interface OrdersTableProps {
  orders: OrderResponse[];
  assignments: AssignmentDTO[];
  riskByOrderId?: Record<UUID, number>;
  selectedOrderId: string | null;
  onSelect: (orderId: string) => void;
  sort?: OrderSortState;
  onSortChange?: (key: OrderSortKey) => void;
}

const STATUS_TONE: Record<OrderResponse["status"], string> = {
  created: "info",
  accepted: "primary",
  picked_up: "warning",
  delivered: "success",
  cancelled: "neutral",
};

const STATUS_LABEL_KEYS: Record<
  OrderResponse["status"],
  | "orders.filter.status.created"
  | "orders.filter.status.accepted"
  | "orders.filter.status.picked_up"
  | "orders.filter.status.delivered"
  | "orders.filter.status.cancelled"
> = {
  created: "orders.filter.status.created",
  accepted: "orders.filter.status.accepted",
  picked_up: "orders.filter.status.picked_up",
  delivered: "orders.filter.status.delivered",
  cancelled: "orders.filter.status.cancelled",
};

const RISK_TONE: Record<"high" | "medium" | "low", string> = {
  high: "danger",
  medium: "warning",
  low: "success",
};

export function OrdersTable({
  orders,
  assignments,
  riskByOrderId,
  selectedOrderId,
  onSelect,
  sort,
  onSortChange,
}: OrdersTableProps) {
  const t = useLocalizedText();
  const assignmentByOrder = new Map(
    assignments.map((assignment) => [assignment.order_id, assignment])
  );

  const sortableHeader = (key: OrderSortKey, label: string) => {
    const isActive = sort?.key === key;
    const ariaSort = isActive
      ? sort?.direction === "desc"
        ? "descending"
        : "ascending"
      : "none";
    return (
      <th aria-sort={ariaSort}>
        <button
          type="button"
          className="link-button"
          onClick={() => onSortChange?.(key)}
          aria-label={t("orders.sort.aria", { column: label })}
          data-testid={`orders-sort-${key}`}
        >
          {label}
          {isActive && (
            <Icon name={sort?.direction === "desc" ? "arrowDown" : "arrowUp"} size={12} />
          )}
        </button>
      </th>
    );
  };

  return (
    <div className="table-wrap">
      <table className="data-table orders-table" data-testid="orders-table">
        <thead>
          <tr>
            <th>{t("orders.table.order")}</th>
            <th>{t("orders.table.destination")}</th>
            {sortableHeader("status", t("orders.table.status"))}
            {sortableHeader("priority", t("orders.table.priority"))}
            {sortableHeader("weight_g", t("orders.table.weight"))}
            {sortableHeader("promised_by", t("orders.table.promised"))}
            <th>{t("orders.table.risk")}</th>
            <th>{t("orders.table.assignment")}</th>
            <th aria-label={t("orders.table.actions")} />
          </tr>
        </thead>
        <tbody>
          {orders.map((order) => {
            const assignment = assignmentByOrder.get(order.id);
            const short = shortId(order.id, 3);
            const isSelected = selectedOrderId === order.id;
            const riskScore = orderRiskScore(order, assignment, riskByOrderId);
            const risk = riskLevel(riskScore);
            const riskPercent = Math.round(riskScore * 100);
            return (
              <tr
                key={order.id}
                className={isSelected ? "is-selected" : ""}
                onClick={() => onSelect(order.id)}
                data-testid={`order-row-${shortId(order.id)}`}
                data-order-id={order.id}
              >
                <td>
                  <span
                    className="mono order-id"
                    style={{
                      display: "block",
                      maxWidth: 160,
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                      whiteSpace: "nowrap",
                    }}
                    title={order.id}
                  >
                    ...{short}
                  </span>
                  <span className="muted-copy order-items-count">
                    {t("orders.table.itemsCount", { count: order.items.length })}
                  </span>
                </td>
                <td>
                  <span className="coordinate" title={order.store_id} dir="auto">
                    {order.customer_location.coordinates[1].toFixed(3)},{" "}
                    {order.customer_location.coordinates[0].toFixed(3)}
                  </span>
                </td>
                <td>
                  <span className={`badge badge--${STATUS_TONE[order.status]}`}>
                    {t(STATUS_LABEL_KEYS[order.status])}
                  </span>
                </td>
                <td>
                  <span
                    className={`priority-badge ${
                      order.priority >= 3 ? "priority-badge--high" : ""
                    }`}
                  >
                    P{order.priority}
                  </span>
                </td>
                <td className="nowrap" title={formatGrams(order.weight_g)}>
                  {order.weight_g} g
                </td>
                <td className="nowrap" title={order.promised_by}>
                  {formatCairoTime(order.promised_by)}
                </td>
                <td>
                  <span
                    className={`badge badge--${RISK_TONE[risk]}`}
                    data-testid={`order-risk-${short}`}
                    data-risk-level={risk}
                  >
                    {t(`orders.risk.badge.${risk}`, { percent: riskPercent })}
                  </span>
                </td>
                <td>
                  {assignment ? (
                    <span className="assignment-chip">
                      <Icon name="riders" size={13} /> R-{shortId(assignment.rider_id, 3)}
                    </span>
                  ) : (
                    <span className="muted-copy">{t("orders.table.awaitingPlan")}</span>
                  )}
                </td>
                <td className="table-action-cell">
                  <button
                    type="button"
                    className="link-button"
                    onClick={(event) => {
                      event.stopPropagation();
                      onSelect(order.id);
                    }}
                    aria-label={t("orders.table.inspectAria", {
                      id: shortId(order.id),
                    })}
                    data-testid={`inspect-order-${shortId(order.id)}`}
                  >
                    {t("orders.table.inspect")} <Icon name="chevronRight" size={13} />
                  </button>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
