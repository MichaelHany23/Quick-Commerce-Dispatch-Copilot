import type { RiderResponse } from "../../api/types";
import { Icon } from "../../components/Icon";
import { formatCairoTime, formatGrams, shortId } from "../../lib/format";
import { useLocalizedText } from "../overview/useLocalizedText";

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

export interface RiderDetailDrawerProps {
  rider: RiderResponse;
  onClose: () => void;
}

export function RiderDetailDrawer({ rider, onClose }: RiderDetailDrawerProps) {
  const t = useLocalizedText();
  const short = shortId(rider.id, 3);
  const [longitude, latitude] = rider.current_location.coordinates;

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
        aria-labelledby="rider-detail-title"
        data-testid="rider-detail-drawer"
      >
        <header className="detail-drawer__header">
          <div style={{ minWidth: 0 }}>
            <p className="eyebrow">{t("riders.detail.eyebrow")}</p>
            <h2 id="rider-detail-title" className="mono" title={rider.id}>
              R-{short}
            </h2>
          </div>
          <button
            type="button"
            className="icon-button"
            onClick={onClose}
            aria-label={t("riders.detail.close")}
            data-testid="rider-detail-close"
          >
            <Icon name="close" size={18} />
          </button>
        </header>

        <div className="detail-drawer__body">
          <div className="detail-drawer__status-row">
            <span className={`badge badge--${STATUS_TONE[rider.status]}`}>
              {t(STATUS_LABEL_KEYS[rider.status])}
            </span>
            <span className="muted-copy">
              {rider.is_busy ? t("riders.detail.busy") : t("riders.detail.idle")}
            </span>
          </div>

          <section className="drawer-section">
            <h3>{t("riders.detail.identity")}</h3>
            <dl className="detail-grid detail-grid--two">
              <div className="detail-item">
                <dt>{t("riders.detail.identity")}</dt>
                <dd
                  className="mono"
                  dir="ltr"
                  title={rider.id}
                  style={{
                    maxWidth: 260,
                    overflow: "hidden",
                    textOverflow: "ellipsis",
                    whiteSpace: "nowrap",
                  }}
                >
                  R-{short}
                </dd>
              </div>
              <div className="detail-item">
                <dt>{t("riders.detail.status")}</dt>
                <dd>{t(STATUS_LABEL_KEYS[rider.status])}</dd>
              </div>
              <div className="detail-item">
                <dt>{t("riders.detail.vehicle")}</dt>
                <dd>{t(`riders.filter.vehicle.${rider.vehicle_type}`)}</dd>
              </div>
              <div className="detail-item">
                <dt>{t("riders.detail.shift")}</dt>
                <dd>
                  {formatCairoTime(rider.shift_start)}–{formatCairoTime(rider.shift_end)}
                </dd>
              </div>
            </dl>
          </section>

          <section className="drawer-section">
            <h3>{t("riders.table.orderLoad")}</h3>
            <dl className="detail-grid detail-grid--two">
              <div className="detail-item">
                <dt>{t("riders.detail.orderLoad")}</dt>
                <dd>
                  {t("riders.detail.orderLoadValue", {
                    active: rider.active_orders_count,
                    max: rider.capacity.max_orders,
                  })}
                </dd>
              </div>
              <div className="detail-item">
                <dt>{t("riders.detail.weightLoad")}</dt>
                <dd>
                  {t("riders.detail.weightLoadValue", {
                    active: formatGrams(rider.active_weight_g),
                    max: formatGrams(rider.capacity.max_weight_g),
                  })}
                </dd>
              </div>
            </dl>
          </section>

          <section className="drawer-section">
            <h3>{t("riders.detail.location")}</h3>
            <dl className="detail-grid detail-grid--two">
              <div className="detail-item">
                <dt>{t("riders.detail.location")}</dt>
                <dd className="mono" dir="ltr">
                  {latitude.toFixed(4)}, {longitude.toFixed(4)}
                </dd>
              </div>
              <div className="detail-item">
                <dt>{t("riders.detail.locationFreshness")}</dt>
                <dd>
                  {rider.location_updated_at
                    ? formatCairoTime(rider.location_updated_at)
                    : t("riders.detail.none")}
                </dd>
              </div>
              <div className="detail-item">
                <dt>{t("riders.detail.activePlan")}</dt>
                <dd className="mono" dir="ltr" title={rider.active_plan_id ?? undefined}>
                  {rider.active_plan_id
                    ? `...${shortId(rider.active_plan_id, 3)}`
                    : t("riders.detail.none")}
                </dd>
              </div>
            </dl>
          </section>
        </div>
      </aside>
    </div>
  );
}
