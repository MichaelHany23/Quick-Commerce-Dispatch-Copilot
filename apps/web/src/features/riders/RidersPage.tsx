import {
  useContext,
  useMemo,
  useRef,
  useState,
  type FormEvent,
  type ReactNode,
} from "react";
import { QueryClientContext, useQueryClient } from "@tanstack/react-query";
import { PrototypeBoundary, usePrototype } from "../../app/PrototypeProvider";
import { apiClient } from "../../api/client";
import { triggerCsvDownload } from "../../api/csv";
import { classifyActionError, type ClassifiedActionError } from "../../api/errors";
import { IdempotencyKeyTracker } from "../../api/idempotency";
import type { RiderResponse, UserRole, UUID } from "../../api/types";
import {
  resolvePlanVersion,
  useAuthRoles,
  useCurrentPlan,
  useScopedStoreId,
} from "../../api/workflowHooks";
import {
  EmptyRidersState,
  ErrorState,
  Icon,
  InlineError,
  LoadingSkeleton,
} from "../../components";
import type { TranslationKey } from "../../i18n";
import { formatGrams, shortId } from "../../lib/format";
import { useLocalizedText, type LocalizedText } from "../overview/useLocalizedText";
import { RiderDetailDrawer } from "./RiderDetailDrawer";
import {
  DEFAULT_RIDER_SORT,
  exportRidersToCsv,
  filterRiders,
  sortRiders,
  type RiderSortKey,
  type RiderSortState,
  type RiderStatusFilter,
  type RiderVehicleFilter,
} from "./ridersWorkflow";
import { RidersTable } from "./RidersTable";
import { ridersQueryKey, useLiveRiders } from "./useLiveRiders";
import { useRiders } from "./useRiders";

export type RidersMode = "prototype" | "live";

export interface RidersPageProps {
  /**
   * Explicit mode. When omitted, a surrounding TanStack Query client selects
   * the live API workflow (as mounted by App), while bare standalone renders
   * keep the offline prototype fixtures used by legacy tests.
   */
  mode?: RidersMode;
  storeId?: UUID;
  roles?: readonly UserRole[];
}

export function RidersPage({ mode, storeId, roles }: RidersPageProps = {}) {
  const queryClient = useContext(QueryClientContext);
  const resolvedStoreId = useScopedStoreId(storeId);
  const resolvedMode: RidersMode = mode ?? (queryClient ? "live" : "prototype");

  if (resolvedMode === "live") {
    return <LiveRidersContent storeId={resolvedStoreId} roles={roles} />;
  }

  return (
    <PrototypeBoundary>
      <PrototypeRidersContent />
    </PrototypeBoundary>
  );
}

const STATUS_FILTERS: { value: RiderStatusFilter; labelKey: TranslationKey }[] = [
  { value: "all", labelKey: "riders.filter.status.all" },
  { value: "available", labelKey: "riders.filter.status.available" },
  { value: "unavailable", labelKey: "riders.filter.status.unavailable" },
  { value: "offline", labelKey: "riders.filter.status.offline" },
];

const VEHICLE_FILTERS: { value: RiderVehicleFilter; labelKey: TranslationKey }[] = [
  { value: "all", labelKey: "riders.filter.vehicle.all" },
  { value: "scooter", labelKey: "riders.filter.vehicle.scooter" },
  { value: "motorbike", labelKey: "riders.filter.vehicle.motorbike" },
  { value: "bicycle", labelKey: "riders.filter.vehicle.bicycle" },
  { value: "car", labelKey: "riders.filter.vehicle.car" },
];

const STATUS_LABEL_KEYS: Record<
  RiderResponse["status"],
  "riders.status.available" | "riders.status.unavailable" | "riders.status.offline"
> = {
  available: "riders.status.available",
  unavailable: "riders.status.unavailable",
  offline: "riders.status.offline",
};

interface RidersToolbarProps {
  t: LocalizedText;
  query: string;
  onQueryChange: (value: string) => void;
  status: RiderStatusFilter;
  onStatusChange: (value: RiderStatusFilter) => void;
  vehicle: RiderVehicleFilter;
  onVehicleChange: (value: RiderVehicleFilter) => void;
  onReset: () => void;
  onExport: () => void;
  onRefresh: () => void;
  refreshing?: boolean;
}

function RidersToolbar({
  t,
  query,
  onQueryChange,
  status,
  onStatusChange,
  vehicle,
  onVehicleChange,
  onReset,
  onExport,
  onRefresh,
  refreshing = false,
}: RidersToolbarProps) {
  return (
    <div className="table-toolbar">
      <div className="search-field">
        <Icon name="search" size={16} />
        <label className="sr-only" htmlFor="riders-search">
          {t("riders.search.label")}
        </label>
        <input
          id="riders-search"
          type="search"
          placeholder={t("riders.search.placeholder")}
          value={query}
          onChange={(event) => onQueryChange(event.target.value)}
          data-testid="riders-search"
        />
      </div>
      <div className="filter-group">
        <label className="select-field">
          <span className="sr-only">{t("riders.filter.status.label")}</span>
          <Icon name="filter" size={15} />
          <select
            value={status}
            onChange={(event) => onStatusChange(event.target.value as RiderStatusFilter)}
            className="select"
            data-testid="riders-status-filter"
          >
            {STATUS_FILTERS.map((option) => (
              <option key={option.value} value={option.value}>
                {t(option.labelKey)}
              </option>
            ))}
          </select>
        </label>
        <label className="select-field">
          <span className="sr-only">{t("riders.filter.vehicle.label")}</span>
          <Icon name="activity" size={15} />
          <select
            value={vehicle}
            onChange={(event) => onVehicleChange(event.target.value as RiderVehicleFilter)}
            className="select"
            data-testid="riders-vehicle-filter"
          >
            {VEHICLE_FILTERS.map((option) => (
              <option key={option.value} value={option.value}>
                {t(option.labelKey)}
              </option>
            ))}
          </select>
        </label>
        <button
          type="button"
          className="button button--ghost"
          onClick={onReset}
          data-testid="riders-reset-filters"
        >
          {t("riders.filter.reset")}
        </button>
        <button
          type="button"
          className="button button--secondary"
          onClick={onExport}
          aria-label={t("riders.export.aria")}
          data-testid="riders-export-csv"
        >
          <Icon name="layers" size={14} />
          {t("riders.export.button")}
        </button>
        <button
          type="button"
          className="button button--secondary"
          onClick={onRefresh}
          disabled={refreshing}
          data-testid="riders-refresh"
        >
          <Icon name="refresh" size={14} />
          {t("riders.refresh")}
        </button>
      </div>
    </div>
  );
}

function RidersStats({ riders, t }: { riders: RiderResponse[]; t: LocalizedText }) {
  const availableCount = riders.filter((rider) => rider.status === "available").length;
  const busyCount = riders.filter(
    (rider) => rider.status === "available" && rider.is_busy
  ).length;
  const unavailableCount = riders.filter((rider) => rider.status === "unavailable").length;
  const offlineCount = riders.filter((rider) => rider.status === "offline").length;
  const activeOrders = riders.reduce(
    (total, rider) => total + rider.active_orders_count,
    0
  );
  const maxOrders = riders.reduce(
    (total, rider) => total + rider.capacity.max_orders,
    0
  );
  const maxWeight = riders.reduce(
    (total, rider) => total + rider.capacity.max_weight_g,
    0
  );

  return (
    <div className="stat-strip" aria-label={t("riders.summary.label")}>
      <div className="stat-tile">
        <span className="stat-tile__label">{t("riders.stat.available")}</span>
        <strong className="stat-tile__value" data-testid="riders-stat-available">
          {availableCount}
        </strong>
        <span className="stat-tile__sub">
          {t("riders.stat.availableSub", { count: busyCount })}
        </span>
      </div>
      <div className="stat-tile">
        <span className="stat-tile__label">{t("riders.stat.unavailable")}</span>
        <strong className="stat-tile__value">{unavailableCount}</strong>
        <span className="stat-tile__sub">{t("riders.stat.unavailableSub")}</span>
      </div>
      <div className="stat-tile">
        <span className="stat-tile__label">{t("riders.stat.offline")}</span>
        <strong className="stat-tile__value">{offlineCount}</strong>
        <span className="stat-tile__sub">{t("riders.stat.offlineSub")}</span>
      </div>
      <div className="stat-tile">
        <span className="stat-tile__label">{t("riders.stat.activeOrders")}</span>
        <strong className="stat-tile__value">
          {activeOrders}/{maxOrders}
        </strong>
        <span className="stat-tile__sub">{t("riders.stat.activeOrdersSub")}</span>
      </div>
      <div className="stat-tile">
        <span className="stat-tile__label">{t("riders.stat.maxWeight")}</span>
        <strong className="stat-tile__value">{formatGrams(maxWeight)}</strong>
        <span className="stat-tile__sub">{t("riders.stat.maxWeightSub")}</span>
      </div>
    </div>
  );
}

function PrototypeRidersContent() {
  const t = useLocalizedText();
  const { setRiderAvailability } = usePrototype();
  const { riders, isLoading, isError, isEmptyScenario, retry } = useRiders();
  const [query, setQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState<RiderStatusFilter>("all");
  const [vehicleFilter, setVehicleFilter] = useState<RiderVehicleFilter>("all");
  const [sort, setSort] = useState<RiderSortState>(DEFAULT_RIDER_SORT);
  const [editingRider, setEditingRider] = useState<RiderResponse | null>(null);
  const [detailRiderId, setDetailRiderId] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const filtered = useMemo(
    () =>
      filterRiders(riders, {
        query,
        status: statusFilter,
        vehicle: vehicleFilter,
      }),
    [riders, query, statusFilter, vehicleFilter]
  );
  const sorted = useMemo(() => sortRiders(filtered, sort), [filtered, sort]);

  const resetFilters = () => {
    setQuery("");
    setStatusFilter("all");
    setVehicleFilter("all");
  };

  const toggleSort = (key: RiderSortKey) => {
    setSort((previous) =>
      previous.key === key
        ? { key, direction: previous.direction === "asc" ? "desc" : "asc" }
        : { key, direction: "asc" }
    );
  };

  const handleToggle = (rider: RiderResponse) => {
    if (rider.status === "offline") return;
    const targetStatus = rider.status === "available" ? "unavailable" : "available";
    const result = setRiderAvailability(rider.id, targetStatus);
    setActionError(
      result.ok ? null : (result.error ?? t("riders.availability.error.fallback"))
    );
  };

  const handleExport = () => {
    triggerCsvDownload("dispatchiq-riders.csv", exportRidersToCsv(sorted));
  };

  const currentEditingRider = editingRider
    ? (riders.find((rider) => rider.id === editingRider.id) ?? null)
    : null;
  const detailRider = detailRiderId
    ? (riders.find((rider) => rider.id === detailRiderId) ?? null)
    : null;

  return (
    <div className="page riders-page" data-testid="riders-page" data-mode="prototype">
      <header className="page-header">
        <div>
          <p className="eyebrow">
            <Icon name="riders" size={14} /> {t("riders.eyebrow")}
          </p>
          <h1 className="page-title">{t("riders.title")}</h1>
          <p className="page-subtitle">{t("riders.subtitle")}</p>
        </div>
        <div className="page-actions">
          <span className="prototype-pill">{t("riders.pill.prototype")}</span>
        </div>
      </header>

      <RidersStats riders={riders} t={t} />

      <section className="panel">
        <div className="panel-header">
          <div>
            <p className="eyebrow">{t("riders.panel.eyebrow")}</p>
            <h2>{t("riders.panel.title")}</h2>
            <p className="panel-subtitle">{t("riders.panel.subtitle.prototype")}</p>
          </div>
          <span className="chip">
            <Icon name="shield" size={13} /> {t("riders.panel.offlineChip")}
          </span>
        </div>

        <RidersToolbar
          t={t}
          query={query}
          onQueryChange={setQuery}
          status={statusFilter}
          onStatusChange={setStatusFilter}
          vehicle={vehicleFilter}
          onVehicleChange={setVehicleFilter}
          onReset={resetFilters}
          onExport={handleExport}
          onRefresh={retry}
        />

        {actionError && (
          <div className="panel-body panel-body--tight">
            <InlineError message={actionError} />
          </div>
        )}

        {isLoading ? (
          <div className="panel-body">
            <LoadingSkeleton variant="table-row" count={5} />
          </div>
        ) : isError ? (
          <ErrorState
            error={t("riders.error.mock")}
            onRetry={retry}
            testId="riders-error"
          />
        ) : isEmptyScenario || riders.length === 0 ? (
          <EmptyRidersState />
        ) : sorted.length === 0 ? (
          <div className="empty-filter-state" data-testid="riders-filter-empty">
            <p>{t("riders.filter.empty")}</p>
            <button
              type="button"
              className="button button--secondary button--sm"
              onClick={resetFilters}
            >
              {t("riders.filter.clear")}
            </button>
          </div>
        ) : (
          <RidersTable
            riders={sorted}
            onToggleAvailability={handleToggle}
            onEditCapacity={setEditingRider}
            onViewDetails={(rider) => setDetailRiderId(rider.id)}
            sort={sort}
            onSortChange={toggleSort}
            selectedRiderId={detailRiderId}
          />
        )}
      </section>

      <p className="panel-footnote page-footnote">
        <Icon name="shield" size={13} /> {t("riders.footnote")}
      </p>

      {currentEditingRider && (
        <CapacityEditor
          key={currentEditingRider.id}
          rider={currentEditingRider}
          onClose={() => setEditingRider(null)}
        />
      )}

      {detailRider && (
        <RiderDetailDrawer
          rider={detailRider}
          onClose={() => setDetailRiderId(null)}
        />
      )}
    </div>
  );
}

function LiveRidersContent({
  storeId,
  roles: explicitRoles,
}: {
  storeId?: UUID;
  roles?: readonly UserRole[];
}) {
  const t = useLocalizedText();
  const queryClient = useQueryClient();
  const ridersQuery = useLiveRiders(storeId);
  const planQuery = useCurrentPlan(storeId);
  const { canDispatch } = useAuthRoles(explicitRoles);

  const [query, setQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState<RiderStatusFilter>("all");
  const [vehicleFilter, setVehicleFilter] = useState<RiderVehicleFilter>("all");
  const [sort, setSort] = useState<RiderSortState>(DEFAULT_RIDER_SORT);
  const [availabilityTarget, setAvailabilityTarget] = useState<{
    riderId: UUID;
    targetStatus: "available" | "unavailable";
  } | null>(null);
  const [editingRiderId, setEditingRiderId] = useState<UUID | null>(null);
  const [detailRiderId, setDetailRiderId] = useState<UUID | null>(null);

  const riders = ridersQuery.data ?? [];
  const planVersion = resolvePlanVersion(planQuery.data);

  const filtered = useMemo(
    () =>
      filterRiders(riders, {
        query,
        status: statusFilter,
        vehicle: vehicleFilter,
      }),
    [riders, query, statusFilter, vehicleFilter]
  );
  const sorted = useMemo(() => sortRiders(filtered, sort), [filtered, sort]);

  const resetFilters = () => {
    setQuery("");
    setStatusFilter("all");
    setVehicleFilter("all");
  };

  const toggleSort = (key: RiderSortKey) => {
    setSort((previous) =>
      previous.key === key
        ? { key, direction: previous.direction === "asc" ? "desc" : "asc" }
        : { key, direction: "asc" }
    );
  };

  const handleToggle = (rider: RiderResponse) => {
    if (!canDispatch || rider.status === "offline") return;
    setAvailabilityTarget({
      riderId: rider.id,
      targetStatus: rider.status === "available" ? "unavailable" : "available",
    });
  };

  const handleRiderUpdated = (updated: RiderResponse) => {
    queryClient.setQueryData<RiderResponse[]>(ridersQueryKey(storeId), (previous) => {
      if (!previous) return previous;
      return previous.map((rider) => (rider.id === updated.id ? updated : rider));
    });
  };

  const reloadPlanAndRiders = async () => {
    await Promise.all([planQuery.refetch(), ridersQuery.refetch()]);
  };

  const handleExport = () => {
    triggerCsvDownload("dispatchiq-riders.csv", exportRidersToCsv(sorted));
  };

  const availabilityRider = availabilityTarget
    ? (riders.find((rider) => rider.id === availabilityTarget.riderId) ?? null)
    : null;
  const editingRider = editingRiderId
    ? (riders.find((rider) => rider.id === editingRiderId) ?? null)
    : null;
  const detailRider = detailRiderId
    ? (riders.find((rider) => rider.id === detailRiderId) ?? null)
    : null;

  return (
    <div className="page riders-page" data-testid="riders-page" data-mode="live" dir="auto">
      <header className="page-header">
        <div>
          <p className="eyebrow">
            <Icon name="riders" size={14} /> {t("riders.eyebrow")}
          </p>
          <h1 className="page-title">{t("riders.title")}</h1>
          <p className="page-subtitle">{t("riders.subtitle")}</p>
        </div>
        <div className="page-actions">
          <span
            className="prototype-pill"
            data-testid="riders-role-pill"
            data-can-dispatch={canDispatch ? "true" : "false"}
          >
            {canDispatch ? t("riders.pill.liveDispatcher") : t("riders.pill.liveViewer")}
          </span>
        </div>
      </header>

      <RidersStats riders={riders} t={t} />

      <section className="panel">
        <div className="panel-header">
          <div>
            <p className="eyebrow">{t("riders.panel.eyebrow")}</p>
            <h2>{t("riders.panel.title")}</h2>
            <p className="panel-subtitle">
              {canDispatch
                ? t("riders.panel.subtitle.live")
                : t("riders.panel.readOnlyNote")}
            </p>
          </div>
          <div className="row-actions">
            <span className="chip">
              <Icon name="shield" size={13} /> {t("riders.panel.offlineChip")}
            </span>
            {!canDispatch && (
              <span className="chip" data-testid="riders-readonly-chip">
                <Icon name="shield" size={13} /> {t("riders.panel.readOnlyChip")}
              </span>
            )}
          </div>
        </div>

        <RidersToolbar
          t={t}
          query={query}
          onQueryChange={setQuery}
          status={statusFilter}
          onStatusChange={setStatusFilter}
          vehicle={vehicleFilter}
          onVehicleChange={setVehicleFilter}
          onReset={resetFilters}
          onExport={handleExport}
          onRefresh={() => {
            void ridersQuery.refetch();
            void planQuery.refetch();
          }}
          refreshing={ridersQuery.isFetching}
        />

        {ridersQuery.isLoading ? (
          <div className="panel-body">
            <LoadingSkeleton variant="table-row" count={5} />
          </div>
        ) : ridersQuery.isError ? (
          <ErrorState
            error={
              ridersQuery.error instanceof Error
                ? ridersQuery.error
                : t("riders.error.mock")
            }
            onRetry={() => void ridersQuery.refetch()}
            testId="riders-error"
          />
        ) : riders.length === 0 ? (
          <EmptyRidersState />
        ) : sorted.length === 0 ? (
          <div className="empty-filter-state" data-testid="riders-filter-empty">
            <p>{t("riders.filter.empty")}</p>
            <button
              type="button"
              className="button button--secondary button--sm"
              onClick={resetFilters}
            >
              {t("riders.filter.clear")}
            </button>
          </div>
        ) : (
          <RidersTable
            riders={sorted}
            onToggleAvailability={handleToggle}
            onEditCapacity={(rider) => setEditingRiderId(rider.id)}
            canDispatch={canDispatch}
            onViewDetails={(rider) => setDetailRiderId(rider.id)}
            sort={sort}
            onSortChange={toggleSort}
            selectedRiderId={detailRiderId}
          />
        )}
      </section>

      <p className="panel-footnote page-footnote">
        <Icon name="shield" size={13} /> {t("riders.footnote")}
      </p>

      {canDispatch && availabilityRider && availabilityTarget && (
        <AvailabilityModal
          key={`${availabilityRider.id}:${availabilityTarget.targetStatus}`}
          rider={availabilityRider}
          targetStatus={availabilityTarget.targetStatus}
          planVersion={planVersion}
          planReady={planQuery.isSuccess}
          planError={planQuery.isError}
          onConfirmed={handleRiderUpdated}
          onReload={reloadPlanAndRiders}
          onClose={() => setAvailabilityTarget(null)}
        />
      )}

      {canDispatch && editingRider && (
        <CapacityEditor
          key={editingRider.id}
          mode="live"
          rider={editingRider}
          planVersion={planVersion}
          planReady={planQuery.isSuccess}
          planError={planQuery.isError}
          onConfirmed={handleRiderUpdated}
          onReload={reloadPlanAndRiders}
          onClose={() => setEditingRiderId(null)}
        />
      )}

      {detailRider && (
        <RiderDetailDrawer
          rider={detailRider}
          onClose={() => setDetailRiderId(null)}
        />
      )}
    </div>
  );
}

type RiderActionPhase =
  | { kind: "idle" }
  | { kind: "pending" }
  | { kind: "confirmed" }
  | { kind: "error"; error: ClassifiedActionError };

function riderErrorTitleKey(kind: ClassifiedActionError["kind"]): TranslationKey {
  switch (kind) {
    case "stale_plan_version":
      return "riders.error.stalePlan.title";
    case "capacity_exceeded":
      return "riders.capacity.error.exceedsTitle";
    case "forbidden":
      return "riders.error.forbidden.title";
    case "validation_error":
      return "riders.error.validation.title";
    default:
      return "riders.error.generic.title";
  }
}

function riderErrorGuidanceKey(kind: ClassifiedActionError["kind"]): TranslationKey | null {
  switch (kind) {
    case "stale_plan_version":
      return "riders.error.stalePlan.message";
    case "capacity_exceeded":
      return "riders.capacity.error.exceedsMessage";
    case "forbidden":
      return "riders.error.forbidden.message";
    case "validation_error":
      return "riders.error.validation.message";
    default:
      return null;
  }
}

function RiderFieldErrors({ error, t }: { error: ClassifiedActionError; t: LocalizedText }) {
  if (error.fieldErrors.length === 0 && !error.requestId) return null;
  return (
    <>
      {error.fieldErrors.length > 0 && (
        <ul style={{ margin: "6px 0 0", paddingInlineStart: 18 }}>
          {error.fieldErrors.map((fieldError) => (
            <li key={`${fieldError.field}:${fieldError.code}`}>
              {t("riders.error.rejectedField", {
                field: fieldError.field,
                message: fieldError.message,
              })}
            </li>
          ))}
        </ul>
      )}
      {error.requestId && (
        <p className="muted-copy" style={{ marginTop: 4 }}>
          {t("riders.error.requestId", { requestId: error.requestId })}
        </p>
      )}
    </>
  );
}

interface AvailabilityModalProps {
  rider: RiderResponse;
  targetStatus: "available" | "unavailable";
  planVersion: number;
  planReady: boolean;
  planError: boolean;
  onConfirmed: (rider: RiderResponse) => void;
  onReload: () => Promise<void> | void;
  onClose: () => void;
}

function AvailabilityModal({
  rider,
  targetStatus,
  planVersion,
  planReady,
  planError,
  onConfirmed,
  onReload,
  onClose,
}: AvailabilityModalProps) {
  const t = useLocalizedText();
  const trackerRef = useRef(new IdempotencyKeyTracker());
  const [reason, setReason] = useState("");
  const [phase, setPhase] = useState<RiderActionPhase>({ kind: "idle" });
  const [reloading, setReloading] = useState(false);
  const short = shortId(rider.id, 3);

  const isPending = phase.kind === "pending";
  const staleBlocked =
    phase.kind === "error" && phase.error.kind === "stale_plan_version";
  const alreadyInTarget = rider.status === targetStatus;
  const canConfirm =
    planReady &&
    !isPending &&
    !staleBlocked &&
    !alreadyInTarget &&
    phase.kind !== "confirmed";

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!canConfirm) return;
    const trimmedReason = reason.trim();
    const scope = "rider-availability";
    const signature = `${rider.id}|${planVersion}|${targetStatus}|${trimmedReason}`;
    const idempotencyKey = trackerRef.current.nextKey(
      scope,
      `rider-${short}`,
      signature
    );
    setPhase({ kind: "pending" });
    try {
      const updated = await apiClient.updateRiderAvailability(
        rider.id,
        {
          expected_plan_version: planVersion,
          status: targetStatus,
          ...(trimmedReason ? { reason: trimmedReason } : {}),
        },
        idempotencyKey
      );
      trackerRef.current.confirmSuccess(scope, signature);
      onConfirmed(updated);
      setPhase({ kind: "confirmed" });
    } catch (error) {
      setPhase({ kind: "error", error: classifyActionError(error) });
    }
  };

  const reloadPlan = async () => {
    setReloading(true);
    try {
      await onReload();
      setPhase({ kind: "idle" });
    } finally {
      setReloading(false);
    }
  };

  const errorTitleKey =
    phase.kind === "error" ? riderErrorTitleKey(phase.error.kind) : null;
  const errorGuidanceKey =
    phase.kind === "error" ? riderErrorGuidanceKey(phase.error.kind) : null;

  return (
    <div
      className="modal-backdrop"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget && !isPending) onClose();
      }}
    >
      <form
        className="modal-card"
        role="dialog"
        aria-modal="true"
        aria-labelledby="availability-modal-title"
        onSubmit={(event) => void handleSubmit(event)}
        data-testid="riders-availability-modal"
      >
        <header className="modal-card__header">
          <div>
            <p className="eyebrow">{t("riders.availability.eyebrow")}</p>
            <h2 id="availability-modal-title">{t("riders.availability.title")}</h2>
            <p className="muted-copy">
              {t("riders.availability.target", {
                status: t(
                  targetStatus === "available"
                    ? "riders.filter.status.available"
                    : "riders.filter.status.unavailable"
                ),
              })}
            </p>
          </div>
          <button
            type="button"
            className="icon-button"
            onClick={onClose}
            disabled={isPending}
            aria-label={t("riders.availability.close")}
            data-testid="rider-availability-close"
          >
            <Icon name="close" size={18} />
          </button>
        </header>

        <div className="target-rider-row">
          <span className="mono">R-{short}</span>
          <span className="muted-copy">
            {t(STATUS_LABEL_KEYS[rider.status])}
          </span>
        </div>

        <label className="form-field">
          <span>{t("riders.availability.reason")}</span>
          <input
            type="text"
            value={reason}
            placeholder={t("riders.availability.reasonPlaceholder")}
            onChange={(event) => {
              setReason(event.target.value);
              if (phase.kind === "error" && !staleBlocked) {
                setPhase({ kind: "idle" });
              }
            }}
            disabled={isPending || phase.kind === "confirmed"}
            data-testid="rider-availability-reason"
          />
        </label>

        {!planReady && (
          <p className="muted-copy" data-testid="rider-plan-not-ready">
            {planError ? t("riders.plan.unavailable") : t("riders.plan.pending")}
          </p>
        )}

        {phase.kind === "pending" && (
          <div
            role="status"
            className="badge badge--info"
            data-testid="rider-availability-status"
            data-state="pending"
            style={{ alignSelf: "flex-start" }}
          >
            {t("riders.availability.pending")}
          </div>
        )}

        {phase.kind === "confirmed" && (
          <div
            role="status"
            className="badge badge--success"
            data-testid="rider-availability-status"
            data-state="confirmed"
            style={{ alignSelf: "flex-start" }}
          >
            {t("riders.availability.confirmed")}
          </div>
        )}

        {phase.kind === "error" && errorTitleKey && (
          <div
            className="inline-error"
            role="alert"
            data-testid="rider-availability-error"
          >
            <Icon name="alert" size={16} />
            <div>
              <strong>{t(errorTitleKey)}</strong>
              <div data-testid="rider-availability-status" data-state="error">
                {phase.error.message || t("riders.availability.error.fallback")}
              </div>
              {errorGuidanceKey && (
                <p style={{ marginTop: 4 }}>{t(errorGuidanceKey)}</p>
              )}
              <RiderFieldErrors error={phase.error} t={t} />
            </div>
          </div>
        )}

        {phase.kind === "error" && phase.error.kind === "stale_plan_version" && (
          <div className="callout" role="alert" data-testid="rider-stale-plan-banner">
            <Icon name="alert" size={16} />
            <div>
              <strong>{t("riders.error.stalePlan.title")}</strong>
              <p>{t("riders.error.stalePlan.message")}</p>
              <button
                type="button"
                className="button button--secondary button--sm"
                onClick={() => void reloadPlan()}
                disabled={reloading}
                data-testid="rider-reload-plan-button"
              >
                <Icon name="refresh" size={14} />
                {t("riders.error.stalePlan.reload")}
              </button>
            </div>
          </div>
        )}

        <div className="modal-card__actions">
          <button
            type="button"
            className="button button--secondary"
            onClick={onClose}
            disabled={isPending}
            data-testid="rider-availability-cancel"
          >
            {phase.kind === "confirmed"
              ? t("riders.availability.close")
              : t("riders.availability.cancel")}
          </button>
          <button
            type="submit"
            className="button button--primary"
            disabled={!canConfirm}
            data-testid="rider-availability-confirm"
          >
            <Icon name="check" size={15} />
            {t("riders.availability.confirm")}
          </button>
        </div>
      </form>
    </div>
  );
}

export interface CapacityEditorProps {
  rider: RiderResponse;
  onClose: () => void;
  mode?: "prototype" | "live";
  planVersion?: number;
  planReady?: boolean;
  planError?: boolean;
  onConfirmed?: (rider: RiderResponse) => void;
  onReload?: () => Promise<void> | void;
}

export function CapacityEditor(props: CapacityEditorProps) {
  if (props.mode === "live") {
    return <LiveCapacityEditor {...props} />;
  }
  return <PrototypeCapacityEditor {...props} />;
}

function PrototypeCapacityEditor({ rider, onClose }: CapacityEditorProps) {
  const t = useLocalizedText();
  const { updateRiderCapacity } = usePrototype();
  const [maxOrders, setMaxOrders] = useState(String(rider.capacity.max_orders));
  const [maxWeight, setMaxWeight] = useState(String(rider.capacity.max_weight_g));
  const [error, setError] = useState<string | null>(null);
  const short = shortId(rider.id, 3);

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const parsedOrders = Number(maxOrders);
    const parsedWeight = Number(maxWeight);
    if (!Number.isInteger(parsedOrders) || parsedOrders <= 0) {
      setError(t("riders.capacity.error.maxOrdersPositive"));
      return;
    }
    if (!Number.isInteger(parsedWeight) || parsedWeight <= 0) {
      setError(t("riders.capacity.error.maxWeightPositive"));
      return;
    }
    if (parsedOrders < rider.active_orders_count) {
      setError(
        t("riders.capacity.error.belowOrders", { count: rider.active_orders_count })
      );
      return;
    }
    if (parsedWeight < rider.active_weight_g) {
      setError(t("riders.capacity.error.belowWeight"));
      return;
    }
    const result = updateRiderCapacity(rider.id, {
      max_orders: parsedOrders,
      max_weight_g: parsedWeight,
    });
    if (!result.ok) {
      setError(result.error ?? t("riders.capacity.error.fallback"));
      return;
    }
    onClose();
  };

  return (
    <div
      className="modal-backdrop"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <form
        className="modal-card"
        role="dialog"
        aria-modal="true"
        aria-labelledby="capacity-modal-title"
        onSubmit={handleSubmit}
        data-testid="capacity-modal"
      >
        <header className="modal-card__header">
          <div>
            <p className="eyebrow">{t("riders.capacity.eyebrow")}</p>
            <h2 id="capacity-modal-title" className="mono">
              {t("riders.capacity.title", { id: short })}
            </h2>
          </div>
          <button
            type="button"
            className="icon-button"
            onClick={onClose}
            aria-label={t("riders.capacity.close")}
            data-testid="capacity-close-button"
          >
            <Icon name="close" size={18} />
          </button>
        </header>

        <p className="muted-copy">
          {t("riders.capacity.loadSummary", {
            orders: rider.active_orders_count,
            weight: formatGrams(rider.active_weight_g),
          })}
        </p>

        <CapacityInputs
          t={t}
          maxOrders={maxOrders}
          maxWeight={maxWeight}
          onMaxOrdersChange={(value) => {
            setMaxOrders(value);
            setError(null);
          }}
          onMaxWeightChange={(value) => {
            setMaxWeight(value);
            setError(null);
          }}
        />

        {error && (
          <div data-testid="capacity-error">
            <InlineError message={error} />
          </div>
        )}

        <div className="modal-card__actions">
          <button
            type="button"
            className="button button--secondary"
            onClick={onClose}
            data-testid="capacity-cancel-button"
          >
            {t("riders.capacity.cancel")}
          </button>
          <button
            type="submit"
            className="button button--primary"
            data-testid="capacity-save-button"
          >
            <Icon name="check" size={15} />
            {t("riders.capacity.save")}
          </button>
        </div>
      </form>
    </div>
  );
}

function CapacityInputs({
  t,
  maxOrders,
  maxWeight,
  onMaxOrdersChange,
  onMaxWeightChange,
  disabled = false,
}: {
  t: LocalizedText;
  maxOrders: string;
  maxWeight: string;
  onMaxOrdersChange: (value: string) => void;
  onMaxWeightChange: (value: string) => void;
  disabled?: boolean;
}) {
  return (
    <div className="form-grid">
      <label className="form-field">
        <span>{t("riders.capacity.maxOrders")}</span>
        <input
          type="number"
          min={1}
          step={1}
          value={maxOrders}
          onChange={(event) => onMaxOrdersChange(event.target.value)}
          disabled={disabled}
          data-testid="capacity-orders-input"
        />
      </label>
      <label className="form-field">
        <span>{t("riders.capacity.maxWeight")}</span>
        <input
          type="number"
          min={1}
          step={1}
          value={maxWeight}
          onChange={(event) => onMaxWeightChange(event.target.value)}
          disabled={disabled}
          data-testid="capacity-weight-input"
        />
      </label>
    </div>
  );
}

function LiveCapacityEditor({
  rider,
  onClose,
  planVersion = 0,
  planReady = true,
  planError = false,
  onConfirmed,
  onReload,
}: CapacityEditorProps) {
  const t = useLocalizedText();
  const trackerRef = useRef(new IdempotencyKeyTracker());
  const [maxOrders, setMaxOrders] = useState(String(rider.capacity.max_orders));
  const [maxWeight, setMaxWeight] = useState(String(rider.capacity.max_weight_g));
  const [validationError, setValidationError] = useState<string | null>(null);
  const [phase, setPhase] = useState<RiderActionPhase>({ kind: "idle" });
  const [reloading, setReloading] = useState(false);
  const short = shortId(rider.id, 3);

  const isPending = phase.kind === "pending";
  const staleBlocked =
    phase.kind === "error" && phase.error.kind === "stale_plan_version";
  const canSubmit =
    planReady &&
    !isPending &&
    !staleBlocked &&
    phase.kind !== "confirmed";

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!planReady || isPending || staleBlocked) return;

    const parsedOrders = Number(maxOrders);
    const parsedWeight = Number(maxWeight);
    if (!Number.isInteger(parsedOrders) || parsedOrders <= 0) {
      setValidationError(t("riders.capacity.error.maxOrdersPositive"));
      return;
    }
    if (!Number.isInteger(parsedWeight) || parsedWeight <= 0) {
      setValidationError(t("riders.capacity.error.maxWeightPositive"));
      return;
    }
    if (parsedOrders < rider.active_orders_count) {
      setValidationError(
        t("riders.capacity.error.belowOrders", { count: rider.active_orders_count })
      );
      return;
    }
    if (parsedWeight < rider.active_weight_g) {
      setValidationError(t("riders.capacity.error.belowWeight"));
      return;
    }
    setValidationError(null);

    const scope = "rider-capacity";
    const signature = `${rider.id}|${planVersion}|${parsedOrders}|${parsedWeight}`;
    const idempotencyKey = trackerRef.current.nextKey(
      scope,
      `rider-${short}`,
      signature
    );
    setPhase({ kind: "pending" });
    try {
      const updated = await apiClient.updateRiderCapacity(
        rider.id,
        {
          expected_plan_version: planVersion,
          capacity: {
            max_orders: parsedOrders,
            max_weight_g: parsedWeight,
          },
        },
        idempotencyKey
      );
      trackerRef.current.confirmSuccess(scope, signature);
      onConfirmed?.(updated);
      setPhase({ kind: "confirmed" });
    } catch (error) {
      setPhase({ kind: "error", error: classifyActionError(error) });
    }
  };

  const reloadPlan = async () => {
    if (!onReload) return;
    setReloading(true);
    try {
      await onReload();
      setPhase({ kind: "idle" });
    } finally {
      setReloading(false);
    }
  };

  const errorTitleKey =
    phase.kind === "error" ? riderErrorTitleKey(phase.error.kind) : null;
  const errorGuidanceKey =
    phase.kind === "error" ? riderErrorGuidanceKey(phase.error.kind) : null;

  let errorContent: ReactNode = null;
  if (phase.kind === "error" && errorTitleKey) {
    const isCapacityConflict = phase.error.kind === "capacity_exceeded";
    errorContent = (
      <div data-testid="capacity-error">
        <div
          role="alert"
          className={isCapacityConflict ? "callout callout--warning" : "inline-error"}
          data-testid={
            isCapacityConflict ? "capacity-conflict-banner" : "capacity-action-error"
          }
        >
          <Icon name="alert" size={16} />
          <div>
            <strong>{t(errorTitleKey)}</strong>
            <div data-testid="capacity-status" data-state="error">
              {phase.error.message || t("riders.capacity.error.fallback")}
            </div>
            {errorGuidanceKey && (
              <p style={{ marginTop: 4 }}>{t(errorGuidanceKey)}</p>
            )}
            <RiderFieldErrors error={phase.error} t={t} />
          </div>
        </div>
      </div>
    );
  }

  return (
    <div
      className="modal-backdrop"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget && !isPending) onClose();
      }}
    >
      <form
        className="modal-card"
        role="dialog"
        aria-modal="true"
        aria-labelledby="capacity-modal-title"
        onSubmit={(event) => void handleSubmit(event)}
        data-testid="capacity-modal"
      >
        <header className="modal-card__header">
          <div>
            <p className="eyebrow">{t("riders.capacity.eyebrow")}</p>
            <h2 id="capacity-modal-title" className="mono">
              {t("riders.capacity.title", { id: short })}
            </h2>
          </div>
          <button
            type="button"
            className="icon-button"
            onClick={onClose}
            disabled={isPending}
            aria-label={t("riders.capacity.close")}
            data-testid="capacity-close-button"
          >
            <Icon name="close" size={18} />
          </button>
        </header>

        <p className="muted-copy">
          {t("riders.capacity.loadSummary", {
            orders: rider.active_orders_count,
            weight: formatGrams(rider.active_weight_g),
          })}
        </p>

        <CapacityInputs
          t={t}
          maxOrders={maxOrders}
          maxWeight={maxWeight}
          onMaxOrdersChange={(value) => {
            setMaxOrders(value);
            setValidationError(null);
            if (phase.kind !== "pending" && !staleBlocked) setPhase({ kind: "idle" });
          }}
          onMaxWeightChange={(value) => {
            setMaxWeight(value);
            setValidationError(null);
            if (phase.kind !== "pending" && !staleBlocked) setPhase({ kind: "idle" });
          }}
          disabled={isPending || phase.kind === "confirmed"}
        />

        {!planReady && (
          <p className="muted-copy" data-testid="capacity-plan-not-ready">
            {planError ? t("riders.plan.unavailable") : t("riders.plan.pending")}
          </p>
        )}

        {validationError && (
          <div data-testid="capacity-error">
            <InlineError message={validationError} />
          </div>
        )}

        {phase.kind === "pending" && (
          <div
            role="status"
            className="badge badge--info"
            data-testid="capacity-status"
            data-state="pending"
            style={{ alignSelf: "flex-start" }}
          >
            {t("riders.capacity.pending")}
          </div>
        )}

        {phase.kind === "confirmed" && (
          <div
            role="status"
            className="badge badge--success"
            data-testid="capacity-status"
            data-state="confirmed"
            style={{ alignSelf: "flex-start" }}
          >
            {t("riders.capacity.confirmed")}
          </div>
        )}

        {errorContent}

        {phase.kind === "error" && phase.error.kind === "stale_plan_version" && (
          <div
            className="callout"
            role="alert"
            data-testid="rider-capacity-stale-plan-banner"
          >
            <Icon name="alert" size={16} />
            <div>
              <strong>{t("riders.error.stalePlan.title")}</strong>
              <p>{t("riders.error.stalePlan.message")}</p>
              <button
                type="button"
                className="button button--secondary button--sm"
                onClick={() => void reloadPlan()}
                disabled={reloading || !onReload}
                data-testid="rider-capacity-reload-plan-button"
              >
                <Icon name="refresh" size={14} />
                {t("riders.error.stalePlan.reload")}
              </button>
            </div>
          </div>
        )}

        <div className="modal-card__actions">
          <button
            type="button"
            className="button button--secondary"
            onClick={onClose}
            disabled={isPending}
            data-testid="capacity-cancel-button"
          >
            {phase.kind === "confirmed"
              ? t("riders.capacity.closeButton")
              : t("riders.capacity.cancel")}
          </button>
          <button
            type="submit"
            className="button button--primary"
            disabled={!canSubmit}
            data-testid="capacity-save-button"
          >
            <Icon name="check" size={15} />
            {isPending ? t("riders.capacity.pending") : t("riders.capacity.save")}
          </button>
        </div>
      </form>
    </div>
  );
}
