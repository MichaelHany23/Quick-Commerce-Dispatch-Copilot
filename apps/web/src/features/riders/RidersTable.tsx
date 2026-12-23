import type { RiderResponse } from "../../api/types";
import { Icon } from "../../components/Icon";
import { formatCairoTime, formatGrams, shortId } from "../../lib/format";
import { useLocalizedText } from "../overview/useLocalizedText";
import type { RiderSortKey, RiderSortState } from "./ridersWorkflow";

interface RidersTableProps {
  riders: RiderResponse[];
  onToggleAvailability: (rider: RiderResponse) => void;
  onEditCapacity: (rider: RiderResponse) => void;
  canDispatch?: boolean;
  onViewDetails?: (rider: RiderResponse) => void;
  sort?: RiderSortState;
  onSortChange?: (key: RiderSortKey) => void;
  selectedRiderId?: string | null;
}

const STATUS_TONE: Record<RiderResponse["status"], string> = {
  available: "success",
  unavailable: "warning",
  offline: "neutral",
};

const STATUS_LABEL_KEYS: Record<
  RiderResponse["status"],
  "riders.status.available" | "riders.status.unavailable" | "riders.status.offline"
> = {
  available: "riders.status.available",
  unavailable: "riders.status.unavailable",
  offline: "riders.status.offline",
};

function capacityPercent(active: number, max: number): number {
  if (max <= 0) return 0;
  return Math.min(100, Math.round((active / max) * 100));
}

export function RidersTable({
  riders,
  onToggleAvailability,
  onEditCapacity,
  canDispatch = true,
  onViewDetails,
  sort,
  onSortChange,
  selectedRiderId,
}: RidersTableProps) {
  const t = useLocalizedText();

  const sortableHeader = (key: RiderSortKey, label: string) => {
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
          aria-label={t("riders.sort.aria", { column: label })}
          data-testid={`riders-sort-${key}`}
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
      <table className="data-table riders-table" data-testid="riders-table">
        <thead>
          <tr>
            {sortableHeader("id", t("riders.table.rider"))}
            {sortableHeader("status", t("riders.table.status"))}
            {sortableHeader("vehicle_type", t("riders.table.vehicle"))}
            {sortableHeader("active_orders_count", t("riders.table.orderLoad"))}
            {sortableHeader("active_weight_g", t("riders.table.weightLoad"))}
            {sortableHeader("shift_start", t("riders.table.shift"))}
            <th>{t("riders.table.freshness")}</th>
            <th aria-label={t("riders.table.actions")} />
          </tr>
        </thead>
        <tbody>
          {riders.map((rider) => {
            const short = shortId(rider.id, 3);
            const orderLoad = capacityPercent(
              rider.active_orders_count,
              rider.capacity.max_orders
            );
            const weightLoad = capacityPercent(
              rider.active_weight_g,
              rider.capacity.max_weight_g
            );
            const isOffline = rider.status === "offline";
            const isSelected = selectedRiderId === rider.id;
            return (
              <tr
                key={rider.id}
                className={isSelected ? "is-selected" : ""}
                data-testid={`rider-row-${short}`}
                data-rider-id={rider.id}
              >
                <td>
                  <div className="rider-identity">
                    <span className="avatar avatar--small" aria-hidden="true">
                      <Icon name="riders" size={15} />
                    </span>
                    <div style={{ minWidth: 0 }}>
                      <strong
                        className="mono"
                        title={rider.id}
                        style={{
                          display: "block",
                          maxWidth: 150,
                          overflow: "hidden",
                          textOverflow: "ellipsis",
                          whiteSpace: "nowrap",
                        }}
                      >
                        R-{short}
                      </strong>
                      <span className="muted-copy">
                        {rider.is_busy
                          ? t("riders.table.onRoute")
                          : t("riders.table.noRoute")}
                      </span>
                    </div>
                  </div>
                </td>
                <td>
                  <span className={`badge badge--${STATUS_TONE[rider.status]}`}>
                    {t(STATUS_LABEL_KEYS[rider.status])}
                  </span>
                </td>
                <td>{t(`riders.filter.vehicle.${rider.vehicle_type}`)}</td>
                <td>
                  <div className="load-cell">
                    <div className="load-cell__top">
                      <span>
                        {rider.active_orders_count}/{rider.capacity.max_orders}
                      </span>
                      <span className="muted-copy">{orderLoad}%</span>
                    </div>
                    <div className="meter" aria-hidden="true">
                      <span
                        className={`meter__fill ${orderLoad >= 85 ? "meter__fill--warning" : ""}`}
                        style={{ width: `${orderLoad}%` }}
                      />
                    </div>
                  </div>
                </td>
                <td>
                  <div className="load-cell">
                    <div className="load-cell__top">
                      <span>
                        {formatGrams(rider.active_weight_g)} /{" "}
                        {formatGrams(rider.capacity.max_weight_g)}
                      </span>
                      <span className="muted-copy">{weightLoad}%</span>
                    </div>
                    <div className="meter" aria-hidden="true">
                      <span
                        className={`meter__fill meter__fill--cyan ${
                          weightLoad >= 85 ? "meter__fill--warning" : ""
                        }`}
                        style={{ width: `${weightLoad}%` }}
                      />
                    </div>
                  </div>
                </td>
                <td className="nowrap">
                  {formatCairoTime(rider.shift_start)}–{formatCairoTime(rider.shift_end)}
                </td>
                <td className="nowrap">
                  {rider.location_updated_at
                    ? formatCairoTime(rider.location_updated_at)
                    : "-"}
                </td>
                <td>
                  <div className="row-actions">
                    {canDispatch && (
                      <>
                        <button
                          type="button"
                          className="button button--secondary button--xs"
                          onClick={() => onToggleAvailability(rider)}
                          disabled={isOffline}
                          title={
                            isOffline
                              ? t("riders.table.toggleOfflineTitle")
                              : undefined
                          }
                          data-testid={`rider-toggle-${short}`}
                        >
                          <Icon
                            name={rider.status === "available" ? "x" : "check"}
                            size={13}
                          />
                          {isOffline
                            ? t("riders.table.offlineLocked")
                            : rider.status === "available"
                              ? t("riders.table.toggleUnavailable")
                              : t("riders.table.toggleAvailable")}
                        </button>
                        <button
                          type="button"
                          className="button button--ghost button--xs"
                          onClick={() => onEditCapacity(rider)}
                          data-testid={`rider-edit-${short}`}
                        >
                          <Icon name="edit" size={13} />
                          {t("riders.table.capacity")}
                        </button>
                      </>
                    )}
                    {onViewDetails && (
                      <button
                        type="button"
                        className="button button--ghost button--xs"
                        onClick={() => onViewDetails(rider)}
                        aria-label={t("riders.table.detailsAria", { id: short })}
                        data-testid={`rider-details-${short}`}
                      >
                        <Icon name="chevronRight" size={13} />
                        {t("riders.table.details")}
                      </button>
                    )}
                  </div>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
