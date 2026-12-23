import { useCallback, useMemo, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { usePrototype, PrototypeBoundary } from "../../app/PrototypeProvider";
import { SCENARIO_OPTIONS } from "../../app/prototype-options";
import type { MockScenario } from "../../api/mock-adapter";
import type {
  AssignmentDTO,
  ForecastResponse,
  KPIResponse,
  OrderResponse,
  RiderResponse,
  UUID,
} from "../../api/types";
import {
  EmptyForecastState,
  ErrorState,
  EventFeed,
  Icon,
  LoadingSkeleton,
} from "../../components";
import { CairoMap } from "../map/CairoMap";
import type { MapSelection } from "../map/mapGeometry";
import { formatCairoClock, formatCairoTime, shortId } from "../../lib/format";
import { EntityDetailDrawer } from "./EntityDetailDrawer";
import { KPICard, PlanCard } from "./OverviewCards";
import { OverviewFilters } from "./OverviewFilters";
import { RouteReplayControls } from "./RouteReplayControls";
import {
  applyOverviewFilters,
  DEFAULT_OVERVIEW_FILTERS,
  degradedReasonKey,
  type OverviewFilterState,
} from "./overviewModel";
import {
  fetchLiveOverviewSnapshot,
  useCurrentPlan,
  useForecast,
  useKPIs,
  useLiveOverview,
  useOverview,
} from "./useOverview";
import {
  useLiveUpdates,
  type LiveUpdateOptions,
  type LiveUpdatesController,
} from "./useLiveUpdates";
import { useLocalizedText, type LocalizedText } from "./useLocalizedText";

export type OverviewMode = "prototype" | "live";

export interface OverviewPageProps {
  /**
   * Explicit overview mode. When omitted, `VITE_OVERVIEW_MODE=live` or the
   * `?mode=live` query parameter selects live API/SSE mode; otherwise the
   * offline prototype fixtures remain the default.
   */
  mode?: OverviewMode;
  storeId?: UUID;
  liveOptions?: LiveUpdateOptions;
}

export function resolveOverviewMode(): OverviewMode {
  const env = import.meta.env as Record<string, string | undefined>;
  if (env.VITE_OVERVIEW_MODE === "live") return "live";
  try {
    const params = new URLSearchParams(window.location.search);
    if (params.get("mode") === "live") return "live";
  } catch {
    // Non-browser or restricted environments keep the prototype default.
  }
  return "prototype";
}

const UUID_PATTERN =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

export function resolveOverviewStoreId(explicitStoreId?: UUID): UUID | undefined {
  if (explicitStoreId) return explicitStoreId;
  try {
    const raw = new URLSearchParams(window.location.search).get("store_id")?.trim();
    if (raw && UUID_PATTERN.test(raw)) {
      return raw;
    }
  } catch {
    // Non-browser or restricted environments omit query store scoping.
  }
  return undefined;
}

export function OverviewPage({ mode, storeId, liveOptions }: OverviewPageProps = {}) {
  const resolvedMode = mode ?? resolveOverviewMode();
  const resolvedStoreId = resolveOverviewStoreId(storeId);
  if (resolvedMode === "live") {
    return <LiveOverviewContent storeId={resolvedStoreId} liveOptions={liveOptions} />;
  }
  return (
    <PrototypeBoundary>
      <PrototypeOverviewContent />
    </PrototypeBoundary>
  );
}

function PrototypeOverviewContent() {
  const {
    scenario,
    setScenario: setPrototypeScenario,
    orders,
    riders,
    assignments,
    planVersion,
    activeJob,
    triggerReplan,
  } = usePrototype();

  const { isError, error: overviewError, refetch } = useOverview(scenario);
  const {
    data: kpis,
    isLoading: kpisLoading,
    error: kpisError,
    refetch: refetchKpis,
  } = useKPIs(scenario);
  const {
    data: forecast,
    isLoading: forecastLoading,
    error: forecastError,
    refetch: refetchForecast,
  } = useForecast(scenario);
  const {
    data: plan,
    isLoading: planLoading,
    error: planError,
    refetch: refetchPlan,
  } = useCurrentPlan(scenario);

  const delay = scenario === "loading" ? 2000 : 0;
  const visibleOrders = scenario === "empty" ? [] : orders;
  const visibleRiders = scenario === "empty" ? [] : riders;
  const visibleAssignments =
    scenario === "empty" || scenario === "no_plan" ? [] : assignments;
  const availableRiders = visibleRiders.filter((rider) => rider.status === "available").length;

  const handleScenarioChange = (newScenario: MockScenario) => {
    setPrototypeScenario(newScenario);
  };

  const handleRetry = () => {
    void refetch();
    void refetchKpis();
    void refetchForecast();
    void refetchPlan();
  };

  return (
    <div className="page overview-page" data-testid="overview-page" data-mode="prototype">
      <header className="page-header">
        <div>
          <p className="eyebrow">
            <Icon name="activity" size={14} /> Operations pulse · Cairo
          </p>
          <h1 className="page-title">Dispatch Overview</h1>
          <p className="page-subtitle">
            Quick-Commerce Dispatch Copilot — live operations snapshot in prototype simulation mode.
          </p>
        </div>
        <div className="page-actions">
          <label className="field-inline">
            <span>Scenario:</span>
            <select
              value={scenario}
              onChange={(event) => handleScenarioChange(event.target.value as MockScenario)}
              className="select"
              data-testid="scenario-selector"
            >
              {SCENARIO_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>
          {delay > 0 && (
            <span className="delay-pill" data-testid="loading-indicator">
              Simulating {delay}ms delay...
            </span>
          )}
          <button
            type="button"
            onClick={handleRetry}
            disabled={kpisLoading || planLoading || forecastLoading}
            className="button button--secondary"
            data-testid="refresh-button"
          >
            <Icon name="refresh" size={15} />
            Refresh
          </button>
        </div>
      </header>

      {isError && overviewError && (
        <ErrorState error={overviewError} onRetry={handleRetry} testId="overview-error" />
      )}

      {plan?.plan?.degraded && (
        <DegradedPlanBanner degradedReason={plan.plan.degraded_reason} />
      )}

      <OverviewKpiSection
        kpis={kpis}
        loading={kpisLoading}
        error={kpisError ?? null}
        availableRiders={availableRiders}
        freshnessOverride={liveFreshnessOverride(null)}
        onRetry={handleRetry}
      />

      <div className="overview-grid">
        <OverviewMapSection
          orders={visibleOrders}
          riders={visibleRiders}
          assignments={visibleAssignments}
          metaChips={[]}
        />

        <div className="overview-span-4 overview-side">
          <PlanCard
            plan={plan}
            loading={planLoading}
            error={planError ?? null}
            onRetry={handleRetry}
            testId="plan-card"
            simulatedVersion={planVersion}
          />
          <ReplanPanel
            activeJob={activeJob}
            planVersion={planVersion}
            onTrigger={() => triggerReplan("manual_replan")}
          />
        </div>

        <section className="panel overview-span-8 forecast-panel" data-testid="forecast-card">
          <div className="panel-header">
            <div>
              <p className="eyebrow">Prediction</p>
              <h2>Demand Forecast (Next 60 min)</h2>
              <p className="panel-subtitle">
                H3 demand buckets with prediction intervals · times in Africa/Cairo.
              </p>
            </div>
            {forecast?.model_version && (
              <span className="chip">
                <Icon name="forecast" size={13} /> {forecast.model_version}
              </span>
            )}
          </div>
          <ForecastContent
            forecast={forecast}
            loading={forecastLoading}
            error={forecastError ?? null}
            onRetry={handleRetry}
          />
        </section>

        <section className="panel overview-span-4 events-panel">
          <div className="panel-header">
            <div>
              <p className="eyebrow">Event stream</p>
              <h2>Live Event Feed</h2>
            </div>
            <span className="live-pill">
              <span className="live-pill__dot" /> simulated
            </span>
          </div>
          <EventFeed limit={8} />
        </section>
      </div>

      <footer className="overview-footer">
        <span>
          <Icon name="shield" size={14} /> Prototype mode: KPI, plan, forecast, and event data
          are simulated. No live service is contacted.
        </span>
        <span className="mono">scenario:{scenario}</span>
      </footer>
    </div>
  );
}

function DegradedPlanBanner({
  degradedReason,
}: {
  degradedReason: string | null;
}) {
  const t = useLocalizedText();
  return (
    <div
      role="alert"
      className="badge badge--warning"
      data-testid="degraded-plan-banner"
      data-degraded-reason={degradedReason ?? "unknown"}
      style={{ alignSelf: "flex-start", whiteSpace: "normal" }}
    >
      <Icon name="alert" size={13} />{" "}
      {t("plan.degraded.banner", {
        reason: t(degradedReasonKey(degradedReason)),
      })}{" "}
      {t("plan.degraded.description")}
    </div>
  );
}

function OverviewMapSection({
  orders,
  riders,
  assignments,
  metaChips,
}: {
  orders: readonly OrderResponse[];
  riders: readonly RiderResponse[];
  assignments: readonly AssignmentDTO[];
  metaChips: string[];
}) {
  const [filters, setFilters] = useState<OverviewFilterState>({
    ...DEFAULT_OVERVIEW_FILTERS,
  });
  const [selection, setSelection] = useState<MapSelection>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);

  const filtered = useMemo(
    () =>
      applyOverviewFilters({
        orders,
        riders,
        assignments,
        filters,
      }),
    [orders, riders, assignments, filters]
  );

  const totalRiderCount =
    riders.length > 0
      ? riders.length
      : new Set(assignments.map((assignment) => assignment.rider_id)).size;
  const filteredRiderCount =
    riders.length > 0
      ? filtered.riders.length
      : new Set(filtered.assignments.map((assignment) => assignment.rider_id)).size;
  const filteredAvailableRiders =
    riders.length > 0
      ? filtered.riders.filter((rider) => rider.status === "available").length
      : new Set(filtered.assignments.map((assignment) => assignment.rider_id)).size;

  const handleFiltersChange = useCallback((next: OverviewFilterState) => {
    setFilters(next);
    setSelection(null);
    setDrawerOpen(false);
  }, []);

  const handleSelectionChange = useCallback((next: MapSelection) => {
    setSelection(next);
    setDrawerOpen(next !== null);
  }, []);

  const handleReplayOrder = useCallback((orderId: UUID) => {
    setSelection({ kind: "order", id: orderId });
  }, []);

  const handleCloseDrawer = useCallback(() => {
    setDrawerOpen(false);
    setSelection(null);
  }, []);

  return (
    <section className="panel overview-span-8 map-panel">
      <MapPanelHeader
        availableRiders={filteredAvailableRiders}
        orderCount={filtered.orders.length}
        metaChips={metaChips}
      />
      <OverviewFilters
        filters={filters}
        onChange={handleFiltersChange}
        filteredOrders={filtered.orders.length}
        totalOrders={orders.length}
        filteredRiders={filteredRiderCount}
        totalRiders={totalRiderCount}
      />
      <CairoMap
        orders={filtered.orders}
        riders={filtered.riders}
        assignments={filtered.assignments}
        selection={selection}
        onSelectionChange={handleSelectionChange}
      />
      <RouteReplayControls
        assignments={filtered.assignments}
        onStepOrder={handleReplayOrder}
      />
      <EntityDetailDrawer
        selection={drawerOpen ? selection : null}
        orders={filtered.orders}
        riders={filtered.riders}
        assignments={filtered.assignments}
        onClose={handleCloseDrawer}
      />
    </section>
  );
}

function liveFreshnessOverride(live: LiveUpdatesController | null): string | null {
  if (!live) return null;
  if (live.connection === "disconnected") return "disconnected";
  if (live.connection === "reconnecting") return "reconnecting";
  if (live.connection === "polling") return "polling";
  if (live.stale) return "stale";
  return null;
}

interface LiveOverviewContentProps {
  storeId?: UUID;
  liveOptions?: LiveUpdateOptions;
}

function LiveOverviewContent({ storeId, liveOptions }: LiveOverviewContentProps) {
  const t = useLocalizedText();
  const queryClient = useQueryClient();
  const queryKey = useMemo(
    () => ["overview", "live", storeId ?? "all"] as const,
    [storeId]
  );

  const snapshotQuery = useLiveOverview(storeId, true);

  const refreshSnapshot = useCallback(async () => {
    const snapshot = await fetchLiveOverviewSnapshot(storeId);
    queryClient.setQueryData(queryKey, snapshot);
  }, [queryClient, queryKey, storeId]);

  const live = useLiveUpdates({
    enabled: true,
    storeId,
    onRefresh: refreshSnapshot,
    options: liveOptions,
  });

  const snapshot = snapshotQuery.data;
  const orders = snapshot?.orders ?? [];
  const plan = snapshot?.plan;
  const kpis = snapshot?.kpis;
  const assignments = plan?.plan?.assignments ?? [];
  const availableRiders = new Set(assignments.map((assignment) => assignment.rider_id)).size;
  const snapshotError = snapshotQuery.error instanceof Error ? snapshotQuery.error : null;
  const isLoading = snapshotQuery.isLoading && !snapshot;

  const handleRetry = () => {
    void snapshotQuery.refetch();
    live.retry();
  };

  const freshnessOverride = liveFreshnessOverride(live);
  const liveStale = live.stale || live.connection === "disconnected";

  return (
    <div
      className="page overview-page"
      data-testid="overview-page"
      data-mode="live"
      data-stale={liveStale ? "true" : "false"}
    >
      <header className="page-header">
        <div>
          <p className="eyebrow">
            <Icon name="activity" size={14} /> Operations pulse · Cairo
          </p>
          <h1 className="page-title">Dispatch Overview</h1>
          <p className="page-subtitle">
            Live operations snapshot from the API and SSE stream.
            {storeId ? ` Store ${shortId(storeId)}.` : " All permitted stores."}
          </p>
        </div>
        <div className="page-actions">
          <LiveConnectionBadge live={live} />
          <button
            type="button"
            onClick={handleRetry}
            disabled={snapshotQuery.isFetching}
            className="button button--secondary"
            data-testid="refresh-button"
          >
            <Icon name="refresh" size={15} />
            Refresh
          </button>
        </div>
      </header>

      {snapshotError && (
        <ErrorState
          error={snapshotError}
          onRetry={handleRetry}
          testId="overview-error"
        />
      )}

      {liveStale && (
        <div
          role="status"
          className="badge badge--warning"
          data-testid="live-stale-banner"
          style={{ alignSelf: "flex-start" }}
        >
          <Icon name="alert" size={13} />{" "}
          {live.connection === "disconnected"
            ? t("overview.stale.banner.disconnected")
            : t("overview.stale.banner.stale")}
        </div>
      )}

      {plan?.plan?.degraded && (
        <DegradedPlanBanner degradedReason={plan.plan.degraded_reason} />
      )}

      <OverviewKpiSection
        kpis={kpis}
        loading={isLoading}
        error={snapshotError}
        availableRiders={availableRiders}
        activeRidersSublabel="Assigned in current plan"
        freshnessOverride={freshnessOverride}
        onRetry={handleRetry}
      />

      <div className="overview-grid">
        <OverviewMapSection
          orders={orders}
          riders={[]}
          assignments={assignments}
          metaChips={[
            `${availableRiders} riders in plan`,
            "Rider layer derived from current plan",
          ]}
        />

        <div className="overview-span-4 overview-side">
          <PlanCard
            plan={plan}
            loading={isLoading}
            error={snapshotError}
            onRetry={handleRetry}
            testId="plan-card"
            simulatedVersion={0}
          />
          <LiveStreamPanel live={live} onRetry={handleRetry} />
        </div>

        <section className="panel overview-span-8 forecast-panel" data-testid="forecast-card">
          <div className="panel-header">
            <div>
              <p className="eyebrow">Prediction</p>
              <h2>Demand Forecast (Next 60 min)</h2>
              <p className="panel-subtitle">
                Forecast delivery is not part of the live thin slice yet.
              </p>
            </div>
          </div>
          <div className="panel-body" data-testid="forecast-card-unavailable">
            <EmptyForecastState testId="forecast-card-empty" />
            <p className="muted-copy">
              The baseline API exposes orders, plan, KPI, jobs, and the SSE stream. Forecast
              buckets will appear here once the forecasting endpoint is implemented.
            </p>
          </div>
        </section>

        <section className="panel overview-span-4 events-panel">
          <div className="panel-header">
            <div>
              <p className="eyebrow">Event stream</p>
              <h2>Live Event Feed</h2>
            </div>
            <LiveStreamPill live={live} />
          </div>
          <LiveEventFeed live={live} />
        </section>
      </div>

      <footer className="overview-footer">
        <span>
          <Icon name="shield" size={14} /> Live mode: REST snapshot from the API, refreshed by SSE
          with 5-second polling fallback after cursor expiry or repeated stream failure.
        </span>
        <span className="mono">
          {storeId ? `store:${shortId(storeId)}` : "store:all"} · last-event-id:
          {live.lastEventId ?? "none"}
        </span>
      </footer>
    </div>
  );
}

interface OverviewKpiSectionProps {
  kpis: KPIResponse | undefined;
  loading: boolean;
  error: Error | null;
  availableRiders: number;
  activeRidersSublabel?: string;
  freshnessOverride: string | null;
  onRetry: () => void;
}

function safeNonNegativeCount(value: number | null | undefined): number {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : 0;
}

function safeRatePercent(value: number | null | undefined, digits: number): string {
  return typeof value === "number" && Number.isFinite(value)
    ? `${(value * 100).toFixed(digits)}%`
    : "—";
}

function OverviewKpiSection({
  kpis,
  loading,
  error,
  availableRiders,
  activeRidersSublabel = "Available for assignment",
  freshnessOverride,
  onRetry,
}: OverviewKpiSectionProps) {
  const t = useLocalizedText();
  const freshnessStatus =
    kpis?.freshness_status ?? (loading ? "loading" : "unknown");
  const showFreshnessOverride =
    freshnessOverride !== null &&
    freshnessOverride !== "polling" &&
    freshnessOverride !== "reconnecting";
  const lateOrders = safeNonNegativeCount(kpis?.late_orders);
  const showStaleBadge =
    freshnessStatus === "stale" ||
    freshnessOverride === "stale" ||
    freshnessOverride === "disconnected";

  return (
    <section className="kpi-section" aria-label="Key performance indicators">
      <div className="section-heading">
        <div>
          <p className="eyebrow">Rolling 24 hours</p>
          <h2>Operations pulse</h2>
        </div>
        <div className="freshness-row">
          <span className="muted-copy">KPI freshness</span>
          <span
            className={`freshness-pill freshness-pill--${freshnessStatus}`}
            data-testid="kpi-freshness"
          >
            {freshnessStatus}
          </span>
          {showFreshnessOverride && (
            <span
              className="freshness-pill freshness-pill--stale"
              data-testid="live-freshness-override"
            >
              stream {freshnessOverride}
            </span>
          )}
          {showStaleBadge && (
            <span
              className="badge badge--warning"
              data-testid="kpi-stale-badge"
            >
              <Icon name="alert" size={12} />{" "}
              {freshnessOverride === "disconnected"
                ? t("overview.freshness.disconnected")
                : t("overview.freshness.stale")}
            </span>
          )}
        </div>
      </div>

      <div className="kpi-grid" data-testid="kpi-cards">
        <KPICard
          title="Total Orders"
          value={safeNonNegativeCount(kpis?.total_orders)}
          sublabel="Orders ingested in window"
          icon="orders"
          tone="primary"
          loading={loading}
          error={error}
          onRetry={onRetry}
          testId="kpi-total-orders"
        />
        <KPICard
          title="Delivered"
          value={safeNonNegativeCount(kpis?.delivered_orders)}
          sublabel="Completed deliveries"
          icon="check"
          tone="success"
          loading={loading}
          error={error}
          onRetry={onRetry}
          testId="kpi-delivered"
        />
        <KPICard
          title="Late Orders"
          value={lateOrders}
          sublabel="Outside promised window"
          icon="alert"
          tone={lateOrders > 0 ? "warning" : "neutral"}
          loading={loading}
          error={error}
          onRetry={onRetry}
          testId="kpi-late"
        />
        <KPICard
          title="On-Time Rate"
          value={safeRatePercent(kpis?.on_time_rate, 1)}
          sublabel="Against promise window"
          icon="activity"
          tone="info"
          loading={loading}
          error={error}
          onRetry={onRetry}
          testId="kpi-on-time"
        />
        <KPICard
          title="Active Riders"
          value={safeNonNegativeCount(availableRiders)}
          sublabel={activeRidersSublabel}
          icon="riders"
          tone="primary"
          loading={loading}
          error={error}
          onRetry={onRetry}
          testId="kpi-active-riders"
        />
        <KPICard
          title="Rider Utilization"
          value={safeRatePercent(kpis?.rider_utilization, 0)}
          sublabel="Fleet capacity in use"
          icon="capacity"
          tone="info"
          loading={loading}
          error={error}
          onRetry={onRetry}
          testId="kpi-utilization"
        />
      </div>
    </section>
  );
}

function MapPanelHeader({
  availableRiders,
  orderCount,
  metaChips,
}: {
  availableRiders: number;
  orderCount: number;
  metaChips: string[];
}) {
  return (
    <div className="panel-header">
      <div>
        <p className="eyebrow">Spatial view</p>
        <h2>Cairo Operations Map</h2>
        <p className="panel-subtitle">
          Dark store, live riders, customer orders, and the current planned routes.
        </p>
      </div>
      <div className="map-panel__meta">
        <span className="chip">
          <Icon name="riders" size={13} /> {availableRiders} available
        </span>
        <span className="chip">
          <Icon name="orders" size={13} /> {orderCount} orders
        </span>
        {metaChips.map((chip) => (
          <span key={chip} className="chip">
            {chip}
          </span>
        ))}
        <a href="/orders" className="text-link">
          Inspect orders <Icon name="chevronRight" size={13} />
        </a>
      </div>
    </div>
  );
}

type LiveDisplayState =
  | "live"
  | "stale"
  | "connecting"
  | "reconnecting"
  | "polling"
  | "disconnected";

function liveDisplayState(live: LiveUpdatesController): LiveDisplayState {
  if (live.connection === "disconnected") return "disconnected";
  if (live.connection === "reconnecting") return "reconnecting";
  if (live.connection === "connecting") return "connecting";
  if (live.connection === "polling") return live.stale ? "disconnected" : "polling";
  return live.stale ? "stale" : "live";
}

const LIVE_DISPLAY_TONE: Record<
  LiveDisplayState,
  "success" | "warning" | "danger" | "info"
> = {
  live: "success",
  stale: "warning",
  connecting: "info",
  reconnecting: "warning",
  polling: "warning",
  disconnected: "danger",
};

function liveDisplayLabel(state: LiveDisplayState, t: LocalizedText): string {
  switch (state) {
    case "live":
      return t("overview.connection.live.label");
    case "stale":
      return t("overview.connection.stale.label");
    case "connecting":
      return t("overview.connection.connecting.label");
    case "reconnecting":
      return t("overview.connection.reconnecting.label");
    case "polling":
      return t("overview.connection.polling.label");
    case "disconnected":
      return t("overview.connection.disconnected.label");
    default:
      return state;
  }
}

function liveStatusDetail(live: LiveUpdatesController, t: LocalizedText): string {
  if (live.streamError) return live.streamError;
  if (live.connection === "polling") {
    return live.fallbackReason ?? t("overview.connection.polling.fallback");
  }
  if (live.connection === "live") {
    return live.lastMessageAt
      ? t("overview.connection.live.lastMessage", {
          time: formatCairoClock(live.lastMessageAt),
        })
      : t("overview.connection.live.connected");
  }
  if (live.connection === "disconnected") {
    return t("overview.connection.disconnected.detail");
  }
  if (live.reconnectAttempts > 0) {
    return t("overview.connection.reconnectAttempt", {
      attempt: live.reconnectAttempts,
    });
  }
  return t("overview.connection.opening");
}

function LiveConnectionBadge({ live }: { live: LiveUpdatesController }) {
  const t = useLocalizedText();
  const displayState = liveDisplayState(live);
  const tone = LIVE_DISPLAY_TONE[displayState];
  const label = liveDisplayLabel(displayState, t);
  const detail = liveStatusDetail(live, t);
  return (
    <div
      className={`connection-status connection-status--${tone}`}
      data-testid="live-connection-status"
      data-state={displayState}
      title={`${label}: ${detail}`}
    >
      <span className="connection-status__dot" aria-hidden="true" />
      <span className="connection-status__copy">
        <span className="connection-status__label">{label}</span>
        <span className="connection-status__detail">{detail}</span>
      </span>
    </div>
  );
}

function LiveStreamPill({ live }: { live: LiveUpdatesController }) {
  const t = useLocalizedText();
  const displayState = liveDisplayState(live);
  return (
    <span
      className="live-pill"
      data-testid="live-stream-pill"
      data-state={displayState}
    >
      <span className="live-pill__dot" /> {liveDisplayLabel(displayState, t)}
    </span>
  );
}

function LiveStreamPanel({
  live,
  onRetry,
}: {
  live: LiveUpdatesController;
  onRetry: () => void;
}) {
  const t = useLocalizedText();
  const displayState = liveDisplayState(live);
  const tone = LIVE_DISPLAY_TONE[displayState];
  const label = liveDisplayLabel(displayState, t);

  return (
    <section className="panel" data-testid="live-stream-panel">
      <div className="panel-header">
        <div>
          <p className="eyebrow">Stream transport</p>
          <h2>{t("overview.live.title")}</h2>
        </div>
        <span className={`badge badge--${tone}`} data-testid="live-panel-state">
          {label}
        </span>
      </div>
      <div className="panel-body replan-panel__body">
        <dl className="detail-grid">
          <div className="detail-item">
            <dt>{t("overview.live.lastEventId")}</dt>
            <dd className="mono">{live.lastEventId ?? t("overview.live.none")}</dd>
          </div>
          <div className="detail-item">
            <dt>{t("overview.live.reconnectAttempts")}</dt>
            <dd>{live.reconnectAttempts}</dd>
          </div>
          <div className="detail-item">
            <dt>{t("overview.live.stale")}</dt>
            <dd>{live.stale ? t("overview.live.yes") : t("overview.live.no")}</dd>
          </div>
          <div className="detail-item">
            <dt>{t("overview.live.lastSnapshotRefresh")}</dt>
            <dd>
              {live.lastSnapshotRefreshAt
                ? t("overview.live.lastSnapshotRefreshValue", {
                    time: formatCairoClock(live.lastSnapshotRefreshAt),
                  })
                : "—"}
            </dd>
          </div>
        </dl>

        {live.fallbackReason && (
          <p className="muted-copy" data-testid="live-fallback-reason">
            {live.fallbackReason}
          </p>
        )}
        {live.streamError && (
          <p className="muted-copy" role="alert" data-testid="live-stream-error">
            {live.streamError}
          </p>
        )}

        <button
          type="button"
          className="button button--secondary button--full"
          onClick={onRetry}
          data-testid="live-retry-button"
        >
          <Icon name="refresh" size={15} /> {t("overview.live.retry")}
        </button>
        <p className="panel-footnote">
          <Icon name="shield" size={13} /> Reconnects with Last-Event-ID; cursor expiry reloads
          snapshots and falls back to 5-second polling.
        </p>
      </div>
    </section>
  );
}

function LiveEventFeed({ live }: { live: LiveUpdatesController }) {
  const t = useLocalizedText();
  if (live.events.length === 0) {
    return (
      <div className="panel-body" data-testid="live-event-feed">
        <p className="muted-copy">
          {live.connection === "live"
            ? t("overview.live.feedWaitingConnected")
            : t("overview.live.feedWaiting")}
        </p>
      </div>
    );
  }

  return (
    <div className="panel-body" data-testid="live-event-feed">
      <ul className="event-list">
        {live.events.map((entry) => (
          <li key={entry.key} className="event-item" data-testid="live-event">
            <div className="event-head">
              <span className="event-type">{entry.eventType}</span>
              <span className="event-time">
                {formatCairoClock(entry.occurredAt)} Cairo
              </span>
            </div>
            <div className="event-message">
              <span className="mono">{entry.eventName}</span>
              {entry.id ? ` · id ${entry.id}` : ""}
              {entry.planVersion != null ? ` · plan v${entry.planVersion}` : ""}
              {entry.jobId ? ` · job ${shortId(entry.jobId)}` : ""}
            </div>
          </li>
        ))}
      </ul>
    </div>
  );
}

function ReplanPanel({
  activeJob,
  planVersion,
  onTrigger,
}: {
  activeJob: ReturnType<typeof usePrototype>["activeJob"];
  planVersion: number;
  onTrigger: () => void;
}) {
  const steps = ["queued", "running", "succeeded"] as const;
  const currentStatus = activeJob?.status;
  const activeIndex =
    currentStatus === "queued"
      ? 0
      : currentStatus === "running"
        ? 1
        : currentStatus
          ? 2
          : -1;
  const isBusy = currentStatus === "queued" || currentStatus === "running";

  return (
    <section className="panel replan-panel" data-testid="replan-panel">
      <div className="panel-header">
        <div>
          <p className="eyebrow">Async worker</p>
          <h2>Active Re-plan</h2>
        </div>
        <span className="badge badge--neutral mono">plan v{planVersion}</span>
      </div>

      <div className="panel-body replan-panel__body">
        <ol className="replan-steps" aria-label="Re-plan job progress">
          {steps.map((step, index) => {
            const state =
              index < activeIndex
                ? "done"
                : index === activeIndex
                  ? currentStatus === "succeeded"
                    ? "done"
                    : "current"
                  : "todo";
            return (
              <li key={step} className={`replan-step replan-step--${state}`}>
                <span className="replan-step__dot" aria-hidden="true" />
                <span className="replan-step__label">{step}</span>
              </li>
            );
          })}
        </ol>

        {activeJob ? (
          <div className="job-summary" data-testid="active-job-summary">
            <div className="job-summary__top">
              <span className="mono">Job {shortId(activeJob.job_id)}</span>
              <span className={`job-chip job-chip--${activeJob.status}`}>{activeJob.status}</span>
            </div>
            <p className="muted-copy">
              Expected plan v{activeJob.expected_plan_version ?? "–"} · attempts{" "}
              {activeJob.attempts}
              {activeJob.result_plan_id ? ` · result ${shortId(activeJob.result_plan_id)}` : ""}
            </p>
          </div>
        ) : (
          <p className="muted-copy">
            No active job. Trigger a simulated re-plan to watch the queued → running → succeeded
            lifecycle.
          </p>
        )}

        <button
          type="button"
          className="button button--primary button--full"
          onClick={onTrigger}
          disabled={isBusy}
          data-testid="replan-button"
        >
          <Icon name={isBusy ? "clock" : "play"} size={15} />
          {isBusy ? "Re-plan in progress..." : "Trigger re-plan"}
        </button>
        <p className="panel-footnote">
          <Icon name="shield" size={13} /> Prototype simulation — no solver process runs in the
          browser.
        </p>
      </div>
    </section>
  );
}

function ForecastContent({
  forecast,
  loading,
  error,
  onRetry,
}: {
  forecast: ForecastResponse | undefined;
  loading: boolean;
  error: Error | null;
  onRetry: () => void;
}) {
  if (error) {
    return (
      <ErrorState error={error} onRetry={onRetry} retryLabel="Retry" testId="forecast-card-error" />
    );
  }
  if (loading) {
    return <LoadingSkeleton variant="table-row" count={4} />;
  }
  if (!forecast?.buckets?.length) {
    return <EmptyForecastState testId="forecast-card-empty" />;
  }

  const maxPrediction = Math.max(...forecast.buckets.map((bucket) => bucket.yhat), 1);

  return (
    <div className="forecast-content">
      <div className="overflow-x-auto">
        <table className="data-table" data-testid="forecast-table">
          <thead>
            <tr>
              <th>Zone</th>
              <th>Bucket</th>
              <th>Horizon</th>
              <th>Predicted</th>
              <th>Range</th>
            </tr>
          </thead>
          <tbody>
            {forecast.buckets.slice(0, 6).map((bucket, index) => (
              <tr key={`${bucket.zone_id}-${bucket.bucket_start}-${index}`}>
                <td className="mono">...{bucket.zone_id.slice(-6)}</td>
                <td>{formatCairoTime(bucket.bucket_start)}</td>
                <td>{bucket.horizon_minutes} min</td>
                <td>
                  <div className="forecast-cell">
                    <strong>{bucket.yhat.toFixed(1)}</strong>
                    <span className="forecast-bar" aria-hidden="true">
                      <span
                        className="forecast-bar__fill"
                        style={{ width: `${Math.min(100, (bucket.yhat / maxPrediction) * 100)}%` }}
                      />
                    </span>
                  </div>
                </td>
                <td className="muted-copy">
                  {bucket.yhat_lower?.toFixed(1) ?? "-"} – {bucket.yhat_upper?.toFixed(1) ?? "-"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="forecast-footer">
        <span className="muted-copy">
          Model: {forecast.model_version ?? "unknown"} · {forecast.buckets.length} buckets
        </span>
        <a href="/forecast" className="text-link">
          Open forecast <Icon name="chevronRight" size={13} />
        </a>
      </div>
    </div>
  );
}

export { EmptyKPIState } from "../../components/EmptyState";
