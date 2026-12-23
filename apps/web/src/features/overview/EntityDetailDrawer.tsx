import { useEffect, useMemo, useRef } from "react";
import type { AssignmentDTO, OrderResponse, RiderResponse } from "../../api/types";
import { formatCairoTime, formatGrams, formatSeconds, shortId } from "../../lib/format";
import type { MapSelection, MapStoreInput } from "../map/mapGeometry";
import { useLocalizedText } from "./useLocalizedText";

export interface EntityDetailDrawerProps {
  selection: MapSelection;
  orders: readonly OrderResponse[];
  riders: readonly RiderResponse[];
  assignments: readonly AssignmentDTO[];
  store?: MapStoreInput;
  onClose: () => void;
}

function orderTone(status: string): "success" | "warning" | "info" | "neutral" {
  if (status === "delivered") return "success";
  if (status === "picked_up") return "warning";
  if (status === "created" || status === "accepted") return "info";
  return "neutral";
}

function riderTone(status: string): "success" | "warning" | "neutral" {
  if (status === "available") return "success";
  if (status === "unavailable" || status === "planned") return "warning";
  return "neutral";
}

export function EntityDetailDrawer({
  selection,
  orders,
  riders,
  assignments,
  store,
  onClose,
}: EntityDetailDrawerProps) {
  const t = useLocalizedText();
  const closeButtonRef = useRef<HTMLButtonElement | null>(null);

  const selectedOrder = useMemo(
    () =>
      selection?.kind === "order"
        ? orders.find((order) => order.id === selection.id) ?? null
        : null,
    [orders, selection]
  );
  const selectedRider = useMemo(() => {
    if (selection?.kind !== "rider") return null;
    const entity = riders.find((rider) => rider.id === selection.id) ?? null;
    const riderAssignments = assignments
      .filter((assignment) => assignment.rider_id === selection.id)
      .sort((a, b) => {
        if (a.sequence !== b.sequence) return a.sequence - b.sequence;
        return a.order_id.localeCompare(b.order_id);
      });
    if (!entity && riderAssignments.length === 0) return null;
    return { id: selection.id, entity, riderAssignments };
  }, [assignments, riders, selection]);
  const selectedStore =
    selection?.kind === "store"
      ? {
          id: selection.id,
          label: store?.label ?? "Dark store",
        }
      : null;

  const isOpen = Boolean(selectedOrder || selectedRider || selectedStore);

  useEffect(() => {
    if (!isOpen) return;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onClose();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [isOpen, onClose]);

  useEffect(() => {
    if (!isOpen) return;
    const button = closeButtonRef.current;
    if (button && typeof button.focus === "function") {
      button.focus();
    }
  }, [isOpen, selection]);

  if (!isOpen) return null;

  const eyebrowKey = selectedOrder
    ? "drawer.entity.eyebrow.order"
    : selectedRider
      ? "drawer.entity.eyebrow.rider"
      : "drawer.entity.eyebrow.store";
  const title = selectedOrder
    ? selectedOrder.id
    : selectedRider
      ? selectedRider.id
      : selectedStore?.label ?? "";

  return (
    <div
      className="drawer-backdrop"
      data-testid="entity-detail-backdrop"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <aside
        className="detail-drawer"
        role="dialog"
        aria-modal="true"
        aria-labelledby="entity-detail-title"
        data-testid="entity-detail-drawer"
      >
        <header className="detail-drawer__header">
          <div>
            <p className="eyebrow">{t(eyebrowKey)}</p>
            <h2 id="entity-detail-title" className="mono" title={title}>
              {selectedOrder || selectedRider
                ? `...${shortId(title, 6)}`
                : selectedStore?.label}
            </h2>
          </div>
          <button
            ref={closeButtonRef}
            type="button"
            className="icon-button"
            onClick={onClose}
            aria-label={t("drawer.entity.close")}
            data-testid="entity-detail-close"
          >
            <span aria-hidden="true">×</span>
          </button>
        </header>

        <div className="detail-drawer__body">
          {selectedOrder && (
            <OrderEntityDetail
              order={selectedOrder}
              assignment={assignments.find((item) => item.order_id === selectedOrder.id) ?? null}
              riders={riders}
            />
          )}
          {selectedRider && (
            <RiderEntityDetail
              riderId={selectedRider.id}
              entity={selectedRider.entity}
              assignments={selectedRider.riderAssignments}
              orders={orders}
            />
          )}
          {selectedStore && (
            <section className="drawer-section" data-testid="entity-detail-store">
              <h3>{t("drawer.entity.eyebrow.store")}</h3>
              <dl className="detail-grid detail-grid--one">
                <div className="detail-item">
                  <dt>{t("map.selection.storeEyebrow")}</dt>
                  <dd>{selectedStore.label}</dd>
                </div>
                <div className="detail-item">
                  <dt>ID</dt>
                  <dd className="mono">{selectedStore.id}</dd>
                </div>
                <div className="detail-item">
                  <dt>{t("drawer.entity.status")}</dt>
                  <dd>{t("drawer.entity.storeAnchor")}</dd>
                </div>
              </dl>
            </section>
          )}
        </div>
      </aside>
    </div>
  );
}

function OrderEntityDetail({
  order,
  assignment,
  riders,
}: {
  order: OrderResponse;
  assignment: AssignmentDTO | null;
  riders: readonly RiderResponse[];
}) {
  const t = useLocalizedText();
  const assignedRiderIndex = assignment
    ? riders.findIndex((rider) => rider.id === assignment.rider_id)
    : -1;
  const assignedRiderLabel = assignment
    ? assignedRiderIndex >= 0
      ? `R${assignedRiderIndex + 1}`
      : `R-${shortId(assignment.rider_id, 3)}`
    : null;

  return (
    <section className="drawer-section" data-testid="entity-detail-order">
      <div className="detail-drawer__status-row">
        <span
          className={`badge badge--${orderTone(order.status)}`}
          data-testid="entity-detail-status"
          data-status={order.status}
        >
          {order.status}
        </span>
        <span className="badge badge--neutral" data-testid="entity-detail-priority">
          P{order.priority}
        </span>
      </div>

      <dl className="detail-grid detail-grid--two">
        <div className="detail-item">
          <dt>{t("drawer.entity.orderId")}</dt>
          <dd className="mono" data-testid="entity-detail-order-id">
            {order.id}
          </dd>
        </div>
        <div className="detail-item">
          <dt>{t("drawer.entity.promisedBy")}</dt>
          <dd>
            <time dateTime={order.promised_by} data-testid="entity-detail-promised-by">
              {formatCairoTime(order.promised_by)} Cairo
            </time>
          </dd>
        </div>
        <div className="detail-item">
          <dt>{t("drawer.entity.weight")}</dt>
          <dd>{formatGrams(order.weight_g)}</dd>
        </div>
        <div className="detail-item">
          <dt>{t("drawer.entity.basket")}</dt>
          <dd>{t("drawer.entity.items", { count: order.items.length })}</dd>
        </div>
        <div className="detail-item">
          <dt>{t("drawer.entity.created")}</dt>
          <dd>{formatCairoTime(order.created_at)} Cairo</dd>
        </div>
        <div className="detail-item">
          <dt>{t("drawer.entity.assignedRider")}</dt>
          <dd data-testid="entity-detail-assigned-rider">
            {assignment && assignedRiderLabel ? (
              <>
                <span>
                  {assignedRiderLabel} - ...{shortId(assignment.rider_id, 3)}
                </span>
                <span className="muted-copy mono" style={{ display: "block" }}>
                  {assignment.rider_id}
                </span>
              </>
            ) : (
              t("drawer.entity.unassigned")
            )}
          </dd>
        </div>
      </dl>

      <section className="drawer-section" data-testid="entity-detail-explanation">
        <h3>{t("drawer.entity.explanation")}</h3>
        {assignment ? (
          <>
            <dl className="detail-grid detail-grid--two">
              <div className="detail-item">
                <dt>{t("drawer.entity.sequence")}</dt>
                <dd>{assignment.sequence}</dd>
              </div>
              <div className="detail-item">
                <dt>{t("drawer.entity.slack")}</dt>
                <dd data-testid="entity-detail-slack">
                  {formatSeconds(assignment.explanation.slack_s)}
                </dd>
              </div>
              <div className="detail-item">
                <dt>{t("drawer.entity.plannedPickup")}</dt>
                <dd>{formatCairoTime(assignment.planned_pickup_at)} Cairo</dd>
              </div>
              <div className="detail-item">
                <dt>{t("drawer.entity.plannedDelivery")}</dt>
                <dd>{formatCairoTime(assignment.planned_delivery_at)} Cairo</dd>
              </div>
              <div className="detail-item">
                <dt>{t("drawer.entity.marginalCost")}</dt>
                <dd>{t("drawer.entity.seconds", { value: assignment.explanation.marginal_cost_s })}</dd>
              </div>
              <div className="detail-item">
                <dt>{t("drawer.entity.nextBestRider")}</dt>
                <dd className="mono">{assignment.explanation.next_best_rider_id ?? t("drawer.entity.none")}</dd>
              </div>
            </dl>
            <div className="tag-row">
              {assignment.explanation.binding_constraints.length > 0 ? (
                assignment.explanation.binding_constraints.map((constraint) => (
                  <span key={constraint} className="chip chip--small">
                    {constraint.replaceAll("_", " ")}
                  </span>
                ))
              ) : (
                <span className="muted-copy">{t("drawer.entity.none")}</span>
              )}
            </div>
          </>
        ) : (
          <p className="muted-copy">{t("drawer.entity.noAssignment")}</p>
        )}
      </section>
    </section>
  );
}

function RiderEntityDetail({
  riderId,
  entity,
  assignments,
  orders,
}: {
  riderId: string;
  entity: RiderResponse | null;
  assignments: readonly AssignmentDTO[];
  orders: readonly OrderResponse[];
}) {
  const t = useLocalizedText();
  const activeOrders = entity ? entity.active_orders_count : assignments.length;
  const activeWeight = entity
    ? entity.active_weight_g
    : assignments.reduce((sum, assignment) => {
        const order = orders.find((item) => item.id === assignment.order_id);
        return sum + (order?.weight_g ?? 0);
      }, 0);
  const maxOrders = entity?.capacity.max_orders;
  const maxWeight = entity?.capacity.max_weight_g;

  return (
    <section className="drawer-section" data-testid="entity-detail-rider">
      <div className="detail-drawer__status-row">
        <span
          className={`badge badge--${riderTone(entity?.status ?? "planned")}`}
          data-testid="entity-detail-rider-status"
          data-status={entity?.status ?? "planned"}
        >
          {entity?.status ?? "planned"}
        </span>
        <span className="muted-copy">
          {entity ? (entity.is_busy ? t("map.selection.onRoute") : t("map.selection.idle")) : t("drawer.entity.derivedFromPlan")}
        </span>
      </div>

      <dl className="detail-grid detail-grid--two">
        <div className="detail-item">
          <dt>{t("drawer.entity.riderId")}</dt>
          <dd className="mono" data-testid="entity-detail-rider-id">
            {riderId}
          </dd>
        </div>
        <div className="detail-item">
          <dt>{t("drawer.entity.vehicle")}</dt>
          <dd data-testid="entity-detail-vehicle">
            {entity ? entity.vehicle_type : t("drawer.entity.derivedFromPlan")}
          </dd>
        </div>
        <div className="detail-item">
          <dt>{t("drawer.entity.activeOrders")}</dt>
          <dd data-testid="entity-detail-active-orders">
            {maxOrders !== undefined
              ? t("drawer.entity.activeOrdersValue", { active: activeOrders, capacity: maxOrders })
              : String(activeOrders)}
          </dd>
        </div>
        <div className="detail-item">
          <dt>{t("drawer.entity.activeWeight")}</dt>
          <dd data-testid="entity-detail-active-weight">
            {maxWeight !== undefined
              ? t("drawer.entity.activeWeightValue", {
                  active: formatGrams(activeWeight),
                  capacity: formatGrams(maxWeight),
                })
              : formatGrams(activeWeight)}
          </dd>
        </div>
        <div className="detail-item">
          <dt>{t("drawer.entity.plannedOrders")}</dt>
          <dd data-testid="entity-detail-planned-orders">{assignments.length}</dd>
        </div>
        <div className="detail-item">
          <dt>{t("drawer.entity.availability")}</dt>
          <dd>{entity ? (entity.status === "available" ? "available" : entity.status) : "planned"}</dd>
        </div>
        {entity && (
          <div className="detail-item">
            <dt>{t("drawer.entity.shift")}</dt>
            <dd>
              {formatCairoTime(entity.shift_start)} - {formatCairoTime(entity.shift_end)} Cairo
            </dd>
          </div>
        )}
      </dl>

      {!entity && <p className="muted-copy">{t("drawer.entity.noCapacity")}</p>}
    </section>
  );
}
