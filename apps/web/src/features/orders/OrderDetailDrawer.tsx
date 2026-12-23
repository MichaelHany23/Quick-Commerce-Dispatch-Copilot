import { useEffect, useRef, useState, type ReactNode } from "react";
import { usePrototype } from "../../app/PrototypeProvider";
import { apiClient } from "../../api/client";
import { classifyActionError, type ClassifiedActionError } from "../../api/errors";
import { IdempotencyKeyTracker } from "../../api/idempotency";
import { mockData } from "../../api/mock-adapter";
import type { AssignmentDTO, OrderResponse } from "../../api/types";
import { Icon } from "../../components/Icon";
import type { TranslationKey } from "../../i18n";
import {
  formatCairoDateTime,
  formatCairoTime,
  formatGrams,
  shortId,
} from "../../lib/format";
import { computeOrderRisk } from "../overview/overviewModel";
import { useLocalizedText, type LocalizedText } from "../overview/useLocalizedText";

interface OrderDetailDrawerBaseProps {
  order: OrderResponse;
  assignment: AssignmentDTO | null;
  onClose: () => void;
  riskScore?: number;
}

export interface OrderDetailDrawerProps extends OrderDetailDrawerBaseProps {
  mode?: "prototype" | "live";
  canDispatch?: boolean;
  planVersion?: number;
  planReady?: boolean;
  planError?: boolean;
  onOrderConfirmed?: (order: OrderResponse) => void;
  onReload?: () => Promise<void> | void;
}

export function OrderDetailDrawer(props: OrderDetailDrawerProps) {
  if (props.mode === "live") {
    return <LiveOrderDetailDrawer {...props} />;
  }
  return <PrototypeOrderDetailDrawer {...props} />;
}

function statusTone(order: OrderResponse): string {
  if (order.status === "cancelled") return "neutral";
  if (order.status === "delivered") return "success";
  if (order.status === "picked_up") return "warning";
  return "info";
}

function resolvedRisk(
  order: OrderResponse,
  assignment: AssignmentDTO | null,
  riskScore: number | undefined,
  fallbackToMock: boolean
): number {
  if (typeof riskScore === "number" && Number.isFinite(riskScore)) {
    return Math.min(1, Math.max(0, riskScore));
  }
  if (fallbackToMock) {
    return mockData.orderRisk[order.id] ?? 0.2;
  }
  return computeOrderRisk(order, assignment);
}

interface OrderDrawerShellProps {
  order: OrderResponse;
  assignment: AssignmentDTO | null;
  riskPercent: number;
  t: LocalizedText;
  onClose: () => void;
  prioritySection: ReactNode;
}

function OrderDrawerShell({
  order,
  assignment,
  riskPercent,
  t,
  onClose,
  prioritySection,
}: OrderDrawerShellProps) {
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
          <div style={{ minWidth: 0 }}>
            <p className="eyebrow">{t("orders.drawer.eyebrow")}</p>
            <h2 id="order-detail-title" className="mono">
              ...{shortId(order.id, 3)}
            </h2>
          </div>
          <button
            type="button"
            className="icon-button"
            onClick={onClose}
            aria-label={t("orders.drawer.close")}
            data-testid="order-detail-close"
          >
            <Icon name="close" size={18} />
          </button>
        </header>

        <div className="detail-drawer__body">
          <div className="detail-drawer__status-row">
            <span className={`badge badge--${statusTone(order)}`}>
              {order.status.replace("_", " ")}
            </span>
            <span className="muted-copy">{t("orders.drawer.statusContext")}</span>
          </div>

          {prioritySection}

          <section className="drawer-section">
            <h3>{t("orders.drawer.deliveryWindow")}</h3>
            <dl className="detail-grid detail-grid--two">
              <div className="detail-item">
                <dt>{t("orders.drawer.customerLocation")}</dt>
                <dd className="mono">
                  {order.customer_location.coordinates[1].toFixed(4)},{" "}
                  {order.customer_location.coordinates[0].toFixed(4)}
                </dd>
              </div>
              <div className="detail-item">
                <dt>{t("orders.drawer.totalWeight")}</dt>
                <dd>{formatGrams(order.weight_g)}</dd>
              </div>
              <div className="detail-item">
                <dt>{t("orders.drawer.created")}</dt>
                <dd>{formatCairoDateTime(order.created_at)}</dd>
              </div>
              <div className="detail-item">
                <dt>{t("orders.drawer.ready")}</dt>
                <dd>{formatCairoTime(order.ready_at)} EET</dd>
              </div>
              <div className="detail-item">
                <dt>{t("orders.drawer.promisedBy")}</dt>
                <dd>{formatCairoTime(order.promised_by)} EET</dd>
              </div>
              <div className="detail-item">
                <dt>{t("orders.drawer.lateRisk")}</dt>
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
            <h3>{t("orders.drawer.basket")}</h3>
            <div className="table-wrap">
              <table className="data-table data-table--compact">
                <thead>
                  <tr>
                    <th>{t("orders.drawer.sku")}</th>
                    <th>{t("orders.drawer.item")}</th>
                    <th>{t("orders.drawer.qty")}</th>
                    <th>{t("orders.drawer.weight")}</th>
                  </tr>
                </thead>
                <tbody>
                  {order.items.map((item) => (
                    <tr key={item.sku}>
                      <td className="mono">{item.sku}</td>
                      <td
                        dir="auto"
                        title={item.name}
                        data-testid={`order-item-name-${item.sku}`}
                        style={{
                          maxWidth: 220,
                          overflow: "hidden",
                          textOverflow: "ellipsis",
                          whiteSpace: "nowrap",
                        }}
                      >
                        {item.name}
                      </td>
                      <td>{item.quantity}</td>
                      <td>{formatGrams(item.quantity * item.unit_weight_g)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          <section className="drawer-section">
            <h3>{t("orders.drawer.assignment")}</h3>
            {assignment ? (
              <div className="assignment-card">
                <div className="assignment-card__head">
                  <span className="avatar avatar--small" aria-hidden="true">
                    <Icon name="riders" size={14} />
                  </span>
                  <div style={{ minWidth: 0 }}>
                    <strong>
                      {t("orders.drawer.rider", { id: shortId(assignment.rider_id, 3) })}
                    </strong>
                    <span className="muted-copy">
                      {t("orders.drawer.sequence", { sequence: assignment.sequence })}
                    </span>
                  </div>
                </div>
                <dl className="detail-grid detail-grid--two">
                  <div className="detail-item">
                    <dt>{t("orders.drawer.plannedPickup")}</dt>
                    <dd>{formatCairoTime(assignment.planned_pickup_at)} EET</dd>
                  </div>
                  <div className="detail-item">
                    <dt>{t("orders.drawer.plannedDelivery")}</dt>
                    <dd>{formatCairoTime(assignment.planned_delivery_at)} EET</dd>
                  </div>
                  <div className="detail-item">
                    <dt>{t("orders.drawer.marginalCost")}</dt>
                    <dd>{assignment.explanation.marginal_cost_s}s</dd>
                  </div>
                  <div className="detail-item">
                    <dt>{t("orders.drawer.slack")}</dt>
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
              <p className="muted-copy">{t("orders.drawer.noAssignment")}</p>
            )}
          </section>
        </div>
      </aside>
    </div>
  );
}

function PrototypeOrderDetailDrawer({
  order,
  assignment,
  onClose,
  riskScore,
}: OrderDetailDrawerBaseProps) {
  const t = useLocalizedText();
  const { updateOrderPriority } = usePrototype();
  const [error, setError] = useState<string | null>(null);
  const closed = order.status === "delivered" || order.status === "cancelled";
  const risk = resolvedRisk(order, assignment, riskScore, true);
  const riskPercent = Math.round(risk * 100);

  const changePriority = (next: number) => {
    const result = updateOrderPriority(order.id, next);
    setError(
      result.ok ? null : (result.error ?? t("orders.drawer.errorFallback"))
    );
  };

  return (
    <OrderDrawerShell
      order={order}
      assignment={assignment}
      riskPercent={riskPercent}
      t={t}
      onClose={onClose}
      prioritySection={
        <section className="drawer-section">
          <h3>{t("orders.drawer.priority")}</h3>
          <div className="priority-control">
            <button
              type="button"
              className="icon-button"
              aria-label={t("orders.drawer.decreasePriority")}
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
              aria-label={t("orders.drawer.increasePriority")}
              disabled={order.priority >= 10 || closed}
              onClick={() => changePriority(order.priority + 1)}
              data-testid="order-priority-increase"
            >
              <Icon name="plus" size={16} />
            </button>
            <span className="muted-copy">
              {closed
                ? t("orders.drawer.closedLocked")
                : t("orders.drawer.prototypeNote")}
            </span>
          </div>
          {error && (
            <div className="inline-error" role="alert" data-testid="order-priority-error">
              <Icon name="alert" size={16} />
              <span>{error}</span>
            </div>
          )}
        </section>
      }
    />
  );
}

type PriorityPhase =
  | { kind: "idle" }
  | { kind: "pending"; target: number }
  | { kind: "confirmed"; target: number }
  | { kind: "error"; target: number; error: ClassifiedActionError };

function orderErrorTitleKey(kind: ClassifiedActionError["kind"]): TranslationKey {
  switch (kind) {
    case "stale_plan_version":
      return "orders.error.stalePlan.title";
    case "forbidden":
      return "orders.error.forbidden.title";
    case "validation_error":
      return "orders.error.validation.title";
    default:
      return "orders.error.generic.title";
  }
}

function orderErrorGuidanceKey(kind: ClassifiedActionError["kind"]): TranslationKey | null {
  switch (kind) {
    case "stale_plan_version":
      return "orders.error.stalePlan.message";
    case "forbidden":
      return "orders.error.forbidden.message";
    case "validation_error":
      return "orders.error.validation.message";
    default:
      return null;
  }
}

function LiveOrderDetailDrawer({
  order,
  assignment,
  onClose,
  riskScore,
  canDispatch = false,
  planVersion = 0,
  planReady = true,
  planError = false,
  onOrderConfirmed,
  onReload,
}: OrderDetailDrawerProps) {
  const t = useLocalizedText();
  const trackerRef = useRef(new IdempotencyKeyTracker());
  const latestPriorityRef = useRef(order.priority);
  const [draftPriority, setDraftPriority] = useState(order.priority);
  const [phase, setPhase] = useState<PriorityPhase>({ kind: "idle" });
  const [reloading, setReloading] = useState(false);

  latestPriorityRef.current = order.priority;

  useEffect(() => {
    setDraftPriority(order.priority);
  }, [order.priority]);

  const closed = order.status === "delivered" || order.status === "cancelled";
  const risk = resolvedRisk(order, assignment, riskScore, false);
  const riskPercent = Math.round(risk * 100);
  const isPending = phase.kind === "pending";
  const staleBlocked =
    phase.kind === "error" && phase.error.kind === "stale_plan_version";
  const canConfirm =
    canDispatch &&
    !closed &&
    planReady &&
    !isPending &&
    !staleBlocked &&
    draftPriority >= 1 &&
    draftPriority <= 10 &&
    draftPriority !== order.priority;

  const changeDraft = (next: number) => {
    if (!canDispatch || closed || isPending) return;
    if (next < 1 || next > 10) return;
    setPhase({ kind: "idle" });
    setDraftPriority(next);
  };

  const confirmPriority = async () => {
    if (!canConfirm) return;
    const target = draftPriority;
    const scope = "order-priority";
    const signature = `${order.id}|${planVersion}|${target}`;
    const idempotencyKey = trackerRef.current.nextKey(
      scope,
      `order-${shortId(order.id, 3)}`,
      signature
    );
    setPhase({ kind: "pending", target });
    try {
      const updated = await apiClient.updateOrderPriority(
        order.id,
        { expected_plan_version: planVersion, priority: target },
        idempotencyKey
      );
      trackerRef.current.confirmSuccess(scope, signature);
      onOrderConfirmed?.(updated);
      setDraftPriority(updated.priority);
      setPhase({ kind: "confirmed", target: updated.priority });
    } catch (error) {
      setPhase({ kind: "error", target, error: classifyActionError(error) });
    }
  };

  const reloadPlan = async () => {
    setReloading(true);
    try {
      await onReload?.();
      setPhase({ kind: "idle" });
      setDraftPriority(latestPriorityRef.current);
    } finally {
      setReloading(false);
    }
  };

  const errorTitleKey = phase.kind === "error" ? orderErrorTitleKey(phase.error.kind) : null;
  const errorGuidanceKey =
    phase.kind === "error" ? orderErrorGuidanceKey(phase.error.kind) : null;

  return (
    <OrderDrawerShell
      order={order}
      assignment={assignment}
      riskPercent={riskPercent}
      t={t}
      onClose={onClose}
      prioritySection={
        <section className="drawer-section">
          <h3>{t("orders.drawer.priority")}</h3>
          <div className="priority-control">
            {canDispatch && (
              <button
                type="button"
                className="icon-button"
                aria-label={t("orders.drawer.decreasePriority")}
                disabled={closed || isPending || draftPriority <= 1}
                onClick={() => changeDraft(draftPriority - 1)}
                data-testid="order-priority-decrease"
              >
                <Icon name="minus" size={16} />
              </button>
            )}
            <span className="priority-control__value" data-testid="order-priority-value">
              P{order.priority}
            </span>
            {canDispatch && (
              <button
                type="button"
                className="icon-button"
                aria-label={t("orders.drawer.increasePriority")}
                disabled={closed || isPending || draftPriority >= 10}
                onClick={() => changeDraft(draftPriority + 1)}
                data-testid="order-priority-increase"
              >
                <Icon name="plus" size={16} />
              </button>
            )}
            {!canDispatch && (
              <span className="muted-copy" data-testid="order-priority-readonly">
                {t("orders.drawer.readonlyNote")}
              </span>
            )}
            {canDispatch && draftPriority !== order.priority && (
              <span className="muted-copy" data-testid="order-priority-draft">
                {t("orders.drawer.proposed", { priority: draftPriority })}
              </span>
            )}
            {canDispatch && closed && (
              <span className="muted-copy">{t("orders.drawer.closedLocked")}</span>
            )}
            {canDispatch && !closed && planReady && (
              <span className="muted-copy">{t("orders.drawer.liveNote")}</span>
            )}
            {canDispatch && !planReady && (
              <span className="muted-copy" data-testid="order-plan-not-ready">
                {planError
                  ? t("orders.drawer.planUnavailable")
                  : t("orders.drawer.planReadyPending")}
              </span>
            )}
          </div>

          {canDispatch && (
            <div className="row-actions">
              <button
                type="button"
                className="button button--primary button--sm"
                onClick={() => void confirmPriority()}
                disabled={!canConfirm}
                data-testid="order-priority-confirm"
              >
                <Icon name="check" size={14} />
                {t("orders.drawer.confirmPriority", { priority: draftPriority })}
              </button>
              {draftPriority !== order.priority && !isPending && (
                <button
                  type="button"
                  className="button button--ghost button--sm"
                  onClick={() => {
                    setDraftPriority(order.priority);
                    setPhase({ kind: "idle" });
                  }}
                  data-testid="order-priority-cancel"
                >
                  {t("orders.drawer.cancel")}
                </button>
              )}
            </div>
          )}

          {phase.kind === "pending" && (
            <div
              role="status"
              className="badge badge--info"
              data-testid="order-priority-status"
              data-state="pending"
              style={{ alignSelf: "flex-start" }}
            >
              {t("orders.drawer.pending")}
            </div>
          )}
          {phase.kind === "confirmed" && (
            <div
              role="status"
              className="badge badge--success"
              data-testid="order-priority-status"
              data-state="confirmed"
              style={{ alignSelf: "flex-start" }}
            >
              {t("orders.drawer.confirmed", { priority: phase.target })}
            </div>
          )}
          {phase.kind === "error" && errorTitleKey && (
            <div className="inline-error" role="alert" data-testid="order-priority-error">
              <Icon name="alert" size={16} />
              <div>
                <strong>{t(errorTitleKey)}</strong>
                <div data-testid="order-priority-status" data-state="error">
                  {phase.error.message || t("orders.drawer.errorFallback")}
                </div>
                {errorGuidanceKey && (
                  <p style={{ marginTop: 4 }}>{t(errorGuidanceKey)}</p>
                )}
                {phase.error.fieldErrors.length > 0 && (
                  <ul style={{ margin: "6px 0 0", paddingInlineStart: 18 }}>
                    {phase.error.fieldErrors.map((fieldError) => (
                      <li key={`${fieldError.field}:${fieldError.code}`}>
                        {t("orders.error.rejectedField", {
                          field: fieldError.field,
                          message: fieldError.message,
                        })}
                      </li>
                    ))}
                  </ul>
                )}
                {phase.error.requestId && (
                  <p className="muted-copy" style={{ marginTop: 4 }}>
                    {t("orders.error.requestId", { requestId: phase.error.requestId })}
                  </p>
                )}
              </div>
            </div>
          )}
          {phase.kind === "error" && phase.error.kind === "stale_plan_version" && (
            <div className="callout" role="alert" data-testid="order-stale-plan-banner">
              <Icon name="alert" size={16} />
              <div>
                <strong>{t("orders.error.stalePlan.title")}</strong>
                <p>{t("orders.error.stalePlan.message")}</p>
                <button
                  type="button"
                  className="button button--secondary button--sm"
                  onClick={() => void reloadPlan()}
                  disabled={reloading}
                  data-testid="order-reload-plan-button"
                >
                  <Icon name="refresh" size={14} />
                  {t("orders.error.stalePlan.reload")}
                </button>
              </div>
            </div>
          )}
        </section>
      }
    />
  );
}
