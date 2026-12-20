import type { AssignmentDTO, OrderResponse } from "../../api/types";
import { Icon } from "../../components/Icon";
import { formatCairoTime, formatGrams, shortId } from "../../lib/format";

interface OrdersTableProps {
  orders: OrderResponse[];
  assignments: AssignmentDTO[];
  selectedOrderId: string | null;
  onSelect: (orderId: string) => void;
}

const STATUS_TONE: Record<OrderResponse["status"], string> = {
  created: "info",
  accepted: "primary",
  picked_up: "warning",
  delivered: "success",
  cancelled: "neutral",
};

export function OrdersTable({
  orders,
  assignments,
  selectedOrderId,
  onSelect,
}: OrdersTableProps) {
  const assignmentByOrder = new Map(
    assignments.map((assignment) => [assignment.order_id, assignment])
  );

  return (
    <div className="table-wrap">
      <table className="data-table orders-table" data-testid="orders-table">
        <thead>
          <tr>
            <th>Order</th>
            <th>Destination</th>
            <th>Status</th>
            <th>Priority</th>
            <th>Weight</th>
            <th>Promised</th>
            <th>Assignment</th>
            <th aria-label="Actions" />
          </tr>
        </thead>
        <tbody>
          {orders.map((order) => {
            const assignment = assignmentByOrder.get(order.id);
            const isSelected = selectedOrderId === order.id;
            return (
              <tr
                key={order.id}
                className={isSelected ? "is-selected" : ""}
                onClick={() => onSelect(order.id)}
              >
                <td>
                  <span className="mono order-id">...{shortId(order.id, 3)}</span>
                  <span className="muted-copy order-items-count">
                    {order.items.length} items
                  </span>
                </td>
                <td>
                  <span className="coordinate">
                    {order.customer_location.coordinates[1].toFixed(3)},{" "}
                    {order.customer_location.coordinates[0].toFixed(3)}
                  </span>
                </td>
                <td>
                  <span className={`badge badge--${STATUS_TONE[order.status]}`}>
                    {order.status.replace("_", " ")}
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
                <td>{formatGrams(order.weight_g)}</td>
                <td>{formatCairoTime(order.promised_by)}</td>
                <td>
                  {assignment ? (
                    <span className="assignment-chip">
                      <Icon name="riders" size={13} /> R-{shortId(assignment.rider_id, 3)}
                    </span>
                  ) : (
                    <span className="muted-copy">Awaiting plan</span>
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
                    aria-label={`Inspect order ${shortId(order.id)}`}
                    data-testid={`inspect-order-${shortId(order.id)}`}
                  >
                    Inspect <Icon name="chevronRight" size={13} />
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
