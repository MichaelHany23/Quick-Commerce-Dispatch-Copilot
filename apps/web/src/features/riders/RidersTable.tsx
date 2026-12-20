import type { RiderResponse } from "../../api/types";
import { Icon } from "../../components/Icon";
import { formatCairoTime, formatGrams, shortId } from "../../lib/format";

interface RidersTableProps {
  riders: RiderResponse[];
  onToggleAvailability: (rider: RiderResponse) => void;
  onEditCapacity: (rider: RiderResponse) => void;
}

const STATUS_TONE: Record<RiderResponse["status"], string> = {
  available: "success",
  unavailable: "warning",
  offline: "neutral",
};

function capacityPercent(active: number, max: number): number {
  if (max <= 0) return 0;
  return Math.min(100, Math.round((active / max) * 100));
}

export function RidersTable({
  riders,
  onToggleAvailability,
  onEditCapacity,
}: RidersTableProps) {
  return (
    <div className="table-wrap">
      <table className="data-table riders-table" data-testid="riders-table">
        <thead>
          <tr>
            <th>Rider</th>
            <th>Status</th>
            <th>Vehicle</th>
            <th>Order load</th>
            <th>Weight load</th>
            <th>Shift</th>
            <th>Location freshness</th>
            <th aria-label="Actions" />
          </tr>
        </thead>
        <tbody>
          {riders.map((rider) => {
            const short = shortId(rider.id, 3);
            const orderLoad = capacityPercent(
              rider.active_orders_count,
              rider.capacity.max_orders
            );
            const weightLoad = capacityPercent(rider.active_weight_g, rider.capacity.max_weight_g);
            const isOffline = rider.status === "offline";
            return (
              <tr key={rider.id} data-testid={`rider-row-${short}`}>
                <td>
                  <div className="rider-identity">
                    <span className="avatar avatar--small" aria-hidden="true">
                      <Icon name="riders" size={15} />
                    </span>
                    <div>
                      <strong className="mono">R-{short}</strong>
                      <span className="muted-copy">
                        {rider.is_busy ? "On active route" : "No active route"}
                      </span>
                    </div>
                  </div>
                </td>
                <td>
                  <span className={`badge badge--${STATUS_TONE[rider.status]}`}>
                    {rider.status}
                  </span>
                </td>
                <td>{rider.vehicle_type}</td>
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
                  {rider.location_updated_at ? formatCairoTime(rider.location_updated_at) : "-"}
                </td>
                <td>
                  <div className="row-actions">
                    <button
                      type="button"
                      className="button button--secondary button--xs"
                      onClick={() => onToggleAvailability(rider)}
                      disabled={isOffline}
                      title={
                        isOffline
                          ? "Offline is telemetry-controlled and cannot be toggled manually"
                          : undefined
                      }
                      data-testid={`rider-toggle-${short}`}
                    >
                      <Icon
                        name={rider.status === "available" ? "x" : "check"}
                        size={13}
                      />
                      {isOffline
                        ? "Telemetry offline"
                        : rider.status === "available"
                          ? "Mark unavailable"
                          : "Mark available"}
                    </button>
                    <button
                      type="button"
                      className="button button--ghost button--xs"
                      onClick={() => onEditCapacity(rider)}
                      data-testid={`rider-edit-${short}`}
                    >
                      <Icon name="edit" size={13} />
                      Capacity
                    </button>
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
