import { useState } from "react";
import { usePrototype } from "../../app/PrototypeProvider";
import { mockData } from "../../api/mock-adapter";
import type { AssignmentDTO, OrderResponse } from "../../api/types";
import { Icon } from "../../components/Icon";
import { formatCairoDateTime, formatCairoTime, formatGrams, shortId } from "../../lib/format";

interface OrderDetailDrawerProps {
  order: OrderResponse;
  assignment: AssignmentDTO | null;
  onClose: () => void;
}

export function OrderDetailDrawer({ order, assignment, onClose }: OrderDetailDrawerProps) {
  const { updateOrderPriority } = usePrototype();
  const [error, setError] = useState<string | null>(null);
  const closed = order.status === "delivered" || order.status === "cancelled";
  const risk = mockData.orderRisk[order.id] ?? 0.2;
  const riskPercent = Math.round(risk * 100);

  const changePriority = (next: number) => {
    const result = updateOrderPriority(order.id, next);
    setError(result.ok ? null : (result.error ?? "Priority update failed."));
  };

  return (
    <div
      className="drawer-backdrop"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <aside
        className="detail-drawer"
        role="dialog"
        aria-modal="true"
        aria-labelledby="order-detail-title"
        data-testid="order-detail-drawer"
      >
        <header className="detail-drawer__header">
          <div>
            <p className="eyebrow">Order detail</p>
            <h2 id="order-detail-title" className="mono">
              ...{shortId(order.id, 3)}
            </h2>
          </div>
          <button
            type="button"
            className="icon-button"
            onClick={onClose}
            aria-label="Close order detail"
            data-testid="order-detail-close"
          >
            <Icon name="close" size={18} />
          </button>
        </header>

        <div className="detail-drawer__body">
          <div className="detail-drawer__status-row">
            <span className={`badge badge--${order.status === "cancelled" ? "neutral" : order.status === "delivered" ? "success" : order.status === "picked_up" ? "warning" : "info"}`}>
              {order.status.replace("_", " ")}
            </span>
            <span className="muted-copy">Cairo · prototype dataset</span>
          </div>

          <section className="drawer-section">
            <h3>Priority</h3>
            <div className="priority-control">
              <button
                type="button"
                className="icon-button"
                aria-label="Decrease priority"
                disabled={order.priority <= 1 || closed}
                onClick={() => changePriority(order.priority - 1)}
                data-testid="order-priority-decrease"
              >
                <Icon name="minus" size={16} />
              </button>
              <span className="priority-control__value" data-testid="order-priority-value">
                P{order.priority}
              </span>
              <button
                type="button"
                className="icon-button"
                aria-label="Increase priority"
                disabled={order.priority >= 10 || closed}
                onClick={() => changePriority(order.priority + 1)}
                data-testid="order-priority-increase"
              >
                <Icon name="plus" size={16} />
              </button>
              <span className="muted-copy">
                {closed ? "Closed orders are locked" : "Simulated mutation · triggers audit event"}
              </span>
            </div>
            {error && (
              <div className="inline-error" role="alert" data-testid="order-priority-error">
                <Icon name="alert" size={16} />
                <span>{error}</span>
              </div>
            )}
          </section>

          <section className="drawer-section">
            <h3>Delivery window</h3>
            <dl className="detail-grid detail-grid--two">
              <div className="detail-item">
                <dt>Customer location</dt>
                <dd className="mono">
                  {order.customer_location.coordinates[1].toFixed(4)},{" "}
                  {order.customer_location.coordinates[0].toFixed(4)}
                </dd>
              </div>
              <div className="detail-item">
                <dt>Total weight</dt>
                <dd>{formatGrams(order.weight_g)}</dd>
              </div>
              <div className="detail-item">
                <dt>Created</dt>
                <dd>{formatCairoDateTime(order.created_at)}</dd>
              </div>
              <div className="detail-item">
                <dt>Ready</dt>
                <dd>{formatCairoTime(order.ready_at)} EET</dd>
              </div>
              <div className="detail-item">
                <dt>Promised by</dt>
                <dd>{formatCairoTime(order.promised_by)} EET</dd>
              </div>
              <div className="detail-item">
                <dt>Late risk score</dt>
                <dd>
                  <div className="risk-meter">
                    <span
                      className={`risk-meter__fill ${
                        riskPercent >= 70
                          ? "risk-meter__fill--high"
                          : riskPercent >= 40
                            ? "risk-meter__fill--medium"
                            : "risk-meter__fill--low"
                      }`}
                      style={{ width: `${riskPercent}%` }}
                    />
                  </div>
                  <span className="mono">{riskPercent}%</span>
                </dd>
              </div>
            </dl>
          </section>

          <section className="drawer-section">
            <h3>Basket</h3>
            <table className="data-table data-table--compact">
              <thead>
                <tr>
                  <th>SKU</th>
                  <th>Item</th>
                  <th>Qty</th>
                  <th>Weight</th>
                </tr>
              </thead>
              <tbody>
                {order.items.map((item) => (
                  <tr key={item.sku}>
                    <td className="mono">{item.sku}</td>
                    <td>{item.name}</td>
                    <td>{item.quantity}</td>
                    <td>{formatGrams(item.quantity * item.unit_weight_g)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>

          <section className="drawer-section">
            <h3>Current plan assignment</h3>
            {assignment ? (
              <div className="assignment-card">
                <div className="assignment-card__head">
                  <span className="avatar avatar--small" aria-hidden="true">
                    <Icon name="riders" size={14} />
                  </span>
                  <div>
                    <strong>Rider ...{shortId(assignment.rider_id, 3)}</strong>
                    <span className="muted-copy">Sequence #{assignment.sequence}</span>
                  </div>
                </div>
                <dl className="detail-grid detail-grid--two">
                  <div className="detail-item">
                    <dt>Planned pickup</dt>
                    <dd>{formatCairoTime(assignment.planned_pickup_at)} EET</dd>
                  </div>
                  <div className="detail-item">
                    <dt>Planned delivery</dt>
                    <dd>{formatCairoTime(assignment.planned_delivery_at)} EET</dd>
                  </div>
                  <div className="detail-item">
                    <dt>Marginal cost</dt>
                    <dd>{assignment.explanation.marginal_cost_s}s</dd>
                  </div>
                  <div className="detail-item">
                    <dt>Slack</dt>
                    <dd>{assignment.explanation.slack_s}s</dd>
                  </div>
                </dl>
                <div className="tag-row">
                  {assignment.explanation.binding_constraints.map((constraint) => (
                    <span key={constraint} className="chip chip--small">
                      {constraint.replace("_", " ")}
                    </span>
                  ))}
                </div>
              </div>
            ) : (
              <p className="muted-copy">
                No assignment in plan v1. This order is queued for the next re-plan unless its
                status is closed.
              </p>
            )}
          </section>
        </div>
      </aside>
    </div>
  );
}
