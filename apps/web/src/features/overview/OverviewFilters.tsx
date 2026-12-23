import type { TranslationKey } from "../../i18n";
import {
  DEFAULT_OVERVIEW_FILTERS,
  type OrderFilter,
  type OverviewFilterState,
  type RiderFilter,
} from "./overviewModel";
import { useLocalizedText } from "./useLocalizedText";

const ORDER_FILTERS: readonly { value: OrderFilter; key: TranslationKey }[] = [
  { value: "all", key: "overview.filters.order.all" },
  { value: "unassigned", key: "overview.filters.order.unassigned" },
  { value: "high-risk", key: "overview.filters.order.highRisk" },
  { value: "active", key: "overview.filters.order.active" },
];

const RIDER_FILTERS: readonly { value: RiderFilter; key: TranslationKey }[] = [
  { value: "all", key: "overview.filters.rider.all" },
  { value: "active", key: "overview.filters.rider.active" },
  { value: "available", key: "overview.filters.rider.available" },
  { value: "busy", key: "overview.filters.rider.busy" },
  { value: "unavailable", key: "overview.filters.rider.unavailable" },
];

export interface OverviewFiltersProps {
  filters: OverviewFilterState;
  onChange: (next: OverviewFilterState) => void;
  filteredOrders: number;
  totalOrders: number;
  filteredRiders: number;
  totalRiders: number;
}

export function OverviewFilters({
  filters,
  onChange,
  filteredOrders,
  totalOrders,
  filteredRiders,
  totalRiders,
}: OverviewFiltersProps) {
  const t = useLocalizedText();
  const isDefault =
    filters.order === DEFAULT_OVERVIEW_FILTERS.order &&
    filters.rider === DEFAULT_OVERVIEW_FILTERS.rider;

  return (
    <div
      className="map-filters"
      role="group"
      aria-label={t("overview.filters.label")}
      data-testid="overview-filters"
      style={{
        display: "flex",
        flexWrap: "wrap",
        alignItems: "center",
        gap: 10,
        padding: "12px 16px",
        borderBottom: "1px solid var(--border)",
      }}
    >
      <label className="field-inline" htmlFor="overview-order-filter">
        <span>{t("overview.filters.orderLabel")}</span>
        <select
          id="overview-order-filter"
          className="select"
          value={filters.order}
          data-testid="order-filter"
          onChange={(event) =>
            onChange({ ...filters, order: event.target.value as OrderFilter })
          }
        >
          {ORDER_FILTERS.map((option) => (
            <option key={option.value} value={option.value}>
              {t(option.key)}
            </option>
          ))}
        </select>
      </label>

      <label className="field-inline" htmlFor="overview-rider-filter">
        <span>{t("overview.filters.riderLabel")}</span>
        <select
          id="overview-rider-filter"
          className="select"
          value={filters.rider}
          data-testid="rider-filter"
          onChange={(event) =>
            onChange({ ...filters, rider: event.target.value as RiderFilter })
          }
        >
          {RIDER_FILTERS.map((option) => (
            <option key={option.value} value={option.value}>
              {t(option.key)}
            </option>
          ))}
        </select>
      </label>

      <span className="chip chip--small" data-testid="filter-summary">
        {t("overview.filters.summary", {
          orders: filteredOrders,
          riders: filteredRiders,
        })}
      </span>
      <span className="chip chip--small mono" data-testid="filter-active-count">
        {t("overview.filters.activeCount", {
          filtered: filteredOrders + filteredRiders,
          total: totalOrders + totalRiders,
        })}
      </span>
      <button
        type="button"
        className="button button--ghost button--sm"
        onClick={() => onChange({ ...DEFAULT_OVERVIEW_FILTERS })}
        disabled={isDefault}
        data-testid="filter-reset"
      >
        {t("overview.filters.reset")}
      </button>
    </div>
  );
}
