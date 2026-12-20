import { PrototypeBoundary, usePrototype } from "../../app/PrototypeProvider";
import { SCENARIO_OPTIONS } from "../../app/prototype-options";
import type { MockScenario } from "../../api/mock-adapter";
import type { ForecastResponse, PlanCurrentResponse } from "../../api/types";
import {
  EmptyForecastState,
  EmptyPlanState,
  ErrorState,
  EventFeed,
  Icon,
  LoadingSkeleton,
  type IconName,
} from "../../components";
import { CairoMap } from "../map/CairoMap";
import { formatCairoTime, formatSeconds, shortId } from "../../lib/format";
import { useCurrentPlan, useForecast, useKPIs, useOverview } from "./useOverview";

export function OverviewPage() {
  return (
    <PrototypeBoundary>
      <OverviewContent />
    </PrototypeBoundary>
  );
}

function OverviewContent() {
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
    void refetchPlan();
    void refetchForecast();
  };

  return (
    <div className="page overview-page" data-testid="overview-page">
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

      <section className="kpi-section" aria-label="Key performance indicators">
        <div className="section-heading">
          <div>
            <p className="eyebrow">Rolling 24 hours</p>
            <h2>Operations pulse</h2>
          </div>
          <div className="freshness-row">
            <span className="muted-copy">KPI freshness</span>
            <span
              className={`freshness-pill freshness-pill--${kpis?.freshness_status ?? "unknown"}`}
              data-testid="kpi-freshness"
            >
              {kpis?.freshness_status ?? "unknown"}
            </span>
          </div>
        </div>

        <div className="kpi-grid" data-testid="kpi-cards">
          <KPICard
            title="Total Orders"
            value={kpis?.total_orders ?? 0}
            sublabel="Orders ingested in window"
            icon="orders"
            tone="primary"
            loading={kpisLoading}
            error={kpisError ?? null}
            onRetry={handleRetry}
            testId="kpi-total-orders"
          />
          <KPICard
            title="Delivered"
            value={kpis?.delivered_orders ?? 0}
            sublabel="Completed deliveries"
            icon="check"
            tone="success"
            loading={kpisLoading}
            error={kpisError ?? null}
            onRetry={handleRetry}
            testId="kpi-delivered"
          />
          <KPICard
            title="Late Orders"
            value={kpis?.late_orders ?? 0}
            sublabel="Outside promised window"
            icon="alert"
            tone={kpis && kpis.late_orders > 0 ? "warning" : "neutral"}
            loading={kpisLoading}
            error={kpisError ?? null}
            onRetry={handleRetry}
            testId="kpi-late"
          />
          <KPICard
            title="On-Time Rate"
            value={
              kpis?.on_time_rate != null ? `${(kpis.on_time_rate * 100).toFixed(1)}%` : "—"
            }
            sublabel="Against promise window"
            icon="activity"
            tone="info"
            loading={kpisLoading}
            error={kpisError ?? null}
            onRetry={handleRetry}
            testId="kpi-on-time"
          />
          <KPICard
            title="Active Riders"
            value={availableRiders}
            sublabel="Available for assignment"
            icon="riders"
            tone="primary"
            loading={kpisLoading}
            error={kpisError ?? null}
            onRetry={handleRetry}
            testId="kpi-active-riders"
          />
          <KPICard
            title="Rider Utilization"
            value={
              kpis?.rider_utilization != null
                ? `${(kpis.rider_utilization * 100).toFixed(0)}%`
                : "—"
            }
            sublabel="Fleet capacity in use"
            icon="capacity"
            tone="info"
            loading={kpisLoading}
            error={kpisError ?? null}
            onRetry={handleRetry}
            testId="kpi-utilization"
          />
        </div>
      </section>

      <div className="overview-grid">
        <section className="panel overview-span-8 map-panel">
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
                <Icon name="orders" size={13} /> {visibleOrders.length} orders
              </span>
              <a href="/orders" className="text-link">
                Inspect orders <Icon name="chevronRight" size={13} />
              </a>
            </div>
          </div>
          <CairoMap
            orders={visibleOrders}
            riders={visibleRiders}
            assignments={visibleAssignments}
          />
        </section>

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
            testId="forecast-card"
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

interface KPICardProps {
  title: string;
  value: string | number;
  sublabel: string;
  icon: IconName;
  tone: "primary" | "success" | "warning" | "info" | "neutral";
  loading: boolean;
  error: Error | null;
  onRetry: () => void;
  testId: string;
}

function KPICard({
  title,
  value,
  sublabel,
  icon,
  tone,
  loading,
  error,
  onRetry,
  testId,
}: KPICardProps) {
  return (
    <article className={`kpi-card kpi-card--${tone}`} data-testid={testId}>
      {error ? (
        <ErrorState error={error} onRetry={onRetry} retryLabel="Retry" testId={`${testId}-error`} />
      ) : loading ? (
        <LoadingSkeleton variant="kpi" count={1} />
      ) : (
        <>
          <div className="kpi-card__top">
            <span className="kpi-card__icon" aria-hidden="true">
              <Icon name={icon} size={17} />
            </span>
            <span className="kpi-card__label">{title}</span>
          </div>
          <div className="kpi-card__value">{value}</div>
          <div className="kpi-card__sub">{sublabel}</div>
        </>
      )}
    </article>
  );
}

interface PlanCardProps {
  plan: PlanCurrentResponse | undefined;
  loading: boolean;
  error: Error | null;
  onRetry: () => void;
  testId: string;
  simulatedVersion: number;
}

function PlanCard({ plan, loading, error, onRetry, testId, simulatedVersion }: PlanCardProps) {
  const assignmentPreview = plan?.plan?.assignments.slice(0, 4) ?? [];
  const objective = plan?.plan?.objective;

  return (
    <section className="panel plan-card" data-testid={testId}>
      <div className="panel-header">
        <div>
          <p className="eyebrow">Dispatch state</p>
          <h2>Current Dispatch Plan</h2>
        </div>
        {plan?.plan && (
          <span className="chip mono">
            v{Math.max(plan.plan.version, simulatedVersion)} · {plan.plan.solver_name.slice(0, 14)}
          </span>
        )}
      </div>

      {error ? (
        <ErrorState error={error} onRetry={onRetry} retryLabel="Retry" testId={`${testId}-error`} />
      ) : loading ? (
        <LoadingSkeleton variant="card" count={2} />
      ) : plan?.status === "no_plan" || !plan?.plan ? (
        <EmptyPlanState testId={`${testId}-empty`} />
      ) : (
        <div className="plan-card__body">
          <div className="plan-card__status-row">
            <PlanStatusBadge
              status={plan.status}
              degraded={plan.plan.degraded}
              degradedReason={plan.plan.degraded_reason}
            />
            <span className="muted-copy">
              Published {formatCairoTime(plan.plan.created_at)} EET
            </span>
          </div>

          <dl className="detail-grid">
            <PlanDetail label="Plan ID" value={plan.plan.id.slice(0, 8)} />
            <PlanDetail label="Version" value={`v${plan.plan.version}`} />
            <PlanDetail label="Trigger" value={plan.plan.trigger.replaceAll("_", " ")} />
            <PlanDetail label="Solver" value={plan.plan.solver_name} />
            <PlanDetail label="Solve Time" value={`${plan.plan.solver_time_ms} ms`} />
            <PlanDetail label="Assignments" value={String(plan.plan.assignments.length)} />
            <PlanDetail label="Unassigned" value={String(plan.plan.unassigned_orders.length)} />
            <PlanDetail label="Watermark" value={`#${plan.plan.input_event_watermark}`} />
          </dl>

          {objective && (
            <div className="objective-block">
              <h4 className="eyebrow">Objective breakdown</h4>
              <div className="objective-grid">
                <ObjectiveDetail label="Lateness" value={formatSeconds(objective.lateness_s)} />
                <ObjectiveDetail
                  label="Travel Time"
                  value={formatSeconds(objective.travel_time_s)}
                />
                <ObjectiveDetail
                  label="Workload Imbalance"
                  value={formatSeconds(objective.workload_imbalance_s)}
                />
                <ObjectiveDetail label="Total Cost" value={String(objective.total_cost)} />
              </div>
            </div>
          )}

          {assignmentPreview.length > 0 && (
            <div className="assignment-preview">
              <div className="assignment-preview__head">
                <span className="eyebrow">Route assignments</span>
                <a href="/riders" className="text-link">
                  Riders <Icon name="chevronRight" size={12} />
                </a>
              </div>
              <ul className="route-list">
                {assignmentPreview.map((assignment) => (
                  <li key={`${assignment.order_id}-${assignment.rider_id}`} className="route-item">
                    <span className="route-seq">{assignment.sequence}</span>
                    <span className="mono">R-{shortId(assignment.rider_id, 3)}</span>
                    <Icon name="chevronRight" size={12} />
                    <span className="mono">O-{shortId(assignment.order_id, 3)}</span>
                    <span className="route-eta">
                      {formatCairoTime(assignment.planned_delivery_at)}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </section>
  );
}

function PlanStatusBadge({
  status,
  degraded,
  degradedReason,
}: {
  status: string;
  degraded: boolean;
  degradedReason: string | null;
}) {
  const toneByStatus: Record<string, string> = {
    succeeded: "success",
    degraded: "warning",
    running: "info",
    queued: "neutral",
    failed: "danger",
    no_plan: "neutral",
  };

  return (
    <div className="badge-row">
      <span
        className={`badge badge--${toneByStatus[status] ?? "neutral"}`}
        data-testid="plan-status-badge"
      >
        {status}
      </span>
      {degraded && (
        <span className="badge badge--warning">Degraded: {degradedReason}</span>
      )}
    </div>
  );
}

function PlanDetail({ label, value }: { label: string; value: string }) {
  return (
    <div className="detail-item">
      <dt>{label}</dt>
      <dd>{value}</dd>
    </div>
  );
}

function ObjectiveDetail({ label, value }: { label: string; value: string }) {
  return (
    <div className="objective-item">
      <dt>{label}</dt>
      <dd>{value}</dd>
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
              {activeJob.result_plan_id
                ? ` · result ${shortId(activeJob.result_plan_id)}`
                : ""}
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
  testId: string;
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
