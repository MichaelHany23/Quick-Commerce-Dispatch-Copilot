import { useState } from "react";
import { useOverview, useKPIs, useCurrentPlan, useForecast } from "./useOverview";
import {
  LoadingSkeleton,
  ErrorState,
  EmptyPlanState,
  EmptyForecastState,
} from "../../components";
import { getMockScenario, setMockScenario } from "../../api/mock-adapter";
import type { PlanCurrentResponse, ForecastResponse, MockScenario } from "../../api/types";

const SCENARIOS: { value: MockScenario; label: string }[] = [
  { value: "populated", label: "Populated" },
  { value: "empty", label: "Empty" },
  { value: "error", label: "Error" },
  { value: "loading", label: "Loading" },
  { value: "no_plan", label: "No Plan" },
  { value: "degraded", label: "Degraded Plan" },
  { value: "stale", label: "Stale Data" },
];

export function OverviewPage() {
  const [scenario, setScenario] = useState<MockScenario>(getMockScenario);
  const delay = scenario === "loading" ? 2000 : 0;

  const { isLoading, isError, error: overviewError, refetch } = useOverview(scenario);
  const { data: kpis, isLoading: kpisLoading, error: kpisError } = useKPIs(scenario);
  const { data: plan, isLoading: planLoading, error: planError } = useCurrentPlan(scenario);
  const { data: forecast, isLoading: forecastLoading, error: forecastError } = useForecast(scenario);

  const handleScenarioChange = (newScenario: MockScenario) => {
    setMockScenario(newScenario, {
      delayMs: newScenario === "loading" ? 2000 : 0,
    });
    setScenario(newScenario);
  };

  const handleRetry = () => {
    refetch();
  };

  return (
    <div className="min-h-screen bg-background p-6" data-testid="overview-page">
      <div className="max-w-7xl mx-auto space-y-6">
        <header className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
          <div>
            <h1 className="text-3xl font-bold text-foreground">Dispatch Overview</h1>
            <p className="text-muted-foreground mt-1">
              Quick-Commerce Dispatch Copilot — Mock Demo
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <label className="text-sm font-medium text-foreground">Scenario:</label>
            <select
              value={scenario}
              onChange={(e) => handleScenarioChange(e.target.value as MockScenario)}
              className="px-3 py-2 text-sm border border-input bg-background rounded-lg focus:outline-none focus:ring-2 focus:ring-ring"
              data-testid="scenario-selector"
            >
              {SCENARIOS.map((s) => (
                <option key={s.value} value={s.value}>
                  {s.label}
                </option>
              ))}
            </select>
            {delay > 0 && (
              <span className="text-sm text-muted-foreground" data-testid="loading-indicator">
                Simulating {delay}ms delay...
              </span>
            )}
            <button
              onClick={handleRetry}
              disabled={isLoading}
              className="px-3 py-2 text-sm font-medium text-primary-foreground bg-primary border border-transparent rounded-lg hover:bg-primary/90 focus:outline-none focus:ring-2 focus:ring-primary focus:ring-offset-2 disabled:opacity-50 disabled:cursor-not-allowed"
              data-testid="refresh-button"
            >
              Refresh
            </button>
          </div>
        </header>

        {isError && overviewError && (
          <ErrorState
            error={overviewError}
            onRetry={handleRetry}
            testId="overview-error"
          />
        )}

        <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-4" data-testid="kpi-cards">
          <KPICard
            title="Total Orders"
            value={kpis?.total_orders ?? 0}
            loading={kpisLoading}
            error={kpisError ?? null}
            onRetry={handleRetry}
            testId="kpi-total-orders"
          />
          <KPICard
            title="Delivered"
            value={kpis?.delivered_orders ?? 0}
            loading={kpisLoading}
            error={kpisError ?? null}
            onRetry={handleRetry}
            testId="kpi-delivered"
          />
          <KPICard
            title="Late Orders"
            value={kpis?.late_orders ?? 0}
            loading={kpisLoading}
            error={kpisError ?? null}
            onRetry={handleRetry}
            testId="kpi-late"
          />
          <KPICard
            title="On-Time Rate"
            value={kpis?.on_time_rate != null ? `${(kpis.on_time_rate * 100).toFixed(1)}%` : "—"}
            loading={kpisLoading}
            error={kpisError ?? null}
            onRetry={handleRetry}
            testId="kpi-on-time"
          />
        </div>

        <div className="grid gap-4 lg:grid-cols-2">
          <PlanCard
            plan={plan}
            loading={planLoading}
            error={planError ?? null}
            onRetry={handleRetry}
            testId="plan-card"
          />
          <ForecastCard
            forecast={forecast}
            loading={forecastLoading}
            error={forecastError ?? null}
            onRetry={handleRetry}
            testId="forecast-card"
          />
        </div>

        <div className="p-4 bg-card border border-border rounded-lg" data-testid="scenario-info">
          <h3 className="text-sm font-medium text-foreground mb-2">Current Scenario Details</h3>
          <dl className="grid grid-cols-2 gap-2 text-sm">
            <dt className="text-muted-foreground">Scenario</dt>
            <dd className="font-mono">{scenario}</dd>
            <dt className="text-muted-foreground">Delay</dt>
            <dd className="font-mono">{delay}ms</dd>
            <dt className="text-muted-foreground">KPIs Status</dt>
            <dd className="font-mono">{kpis?.freshness_status ?? "unknown"}</dd>
            <dt className="text-muted-foreground">Plan Status</dt>
            <dd className="font-mono">{plan?.status ?? "unknown"}</dd>
            <dt className="text-muted-foreground">Forecast Status</dt>
            <dd className="font-mono">{forecast?.freshness_status ?? "unknown"}</dd>
          </dl>
        </div>
      </div>
    </div>
  );
}

interface KPICardProps {
  title: string;
  value: string | number;
  loading: boolean;
  error: Error | null;
  onRetry: () => void;
  testId: string;
}

function KPICard({ title, value, loading, error, onRetry, testId }: KPICardProps) {
  return (
    <div className="p-4 bg-card border border-border rounded-lg" data-testid={testId}>
      {error ? (
        <ErrorState error={error} onRetry={onRetry} retryLabel="Retry" testId={`${testId}-error`} />
      ) : loading ? (
        <LoadingSkeleton variant="kpi" count={1} />
      ) : (
        <>
          <dt className="text-sm text-muted-foreground">{title}</dt>
          <dd className="text-3xl font-bold text-foreground mt-1">{value}</dd>
        </>
      )}
    </div>
  );
}

interface PlanCardProps {
  plan: PlanCurrentResponse | undefined;
  loading: boolean;
  error: Error | null;
  onRetry: () => void;
  testId: string;
}

function PlanCard({ plan, loading, error, onRetry, testId }: PlanCardProps) {
  return (
    <div className="p-4 bg-card border border-border rounded-lg" data-testid={testId}>
      <h3 className="text-lg font-semibold text-foreground mb-4">Current Dispatch Plan</h3>
      {error ? (
        <ErrorState error={error} onRetry={onRetry} retryLabel="Retry" testId={`${testId}-error`} />
      ) : loading ? (
        <LoadingSkeleton variant="card" count={2} />
      ) : plan?.status === "no_plan" || !plan?.plan ? (
        <EmptyPlanState testId={`${testId}-empty`} />
      ) : (
        <dl className="space-y-3 text-sm">
          <PlanStatusBadge status={plan.status} degraded={plan.plan?.degraded ?? false} degradedReason={plan.plan?.degraded_reason} />
          <div className="grid grid-cols-2 gap-2">
            <PlanDetail label="Plan ID" value={plan.plan?.id?.slice(0, 8) ?? "—"} />
            <PlanDetail label="Version" value={plan.plan?.version?.toString() ?? "—"} />
            <PlanDetail label="Trigger" value={plan.plan?.trigger ?? "—"} />
            <PlanDetail label="Solver" value={plan.plan?.solver_name ?? "—"} />
            <PlanDetail label="Solve Time" value={`${plan.plan?.solver_time_ms ?? 0}ms`} />
            <PlanDetail label="Assignments" value={plan.plan?.assignments?.length?.toString() ?? "0"} />
            <PlanDetail label="Unassigned" value={plan.plan?.unassigned_orders?.length?.toString() ?? "0"} />
            <PlanDetail label="Server Time" value={new Date(plan.server_time).toLocaleTimeString()} />
          </div>
          {plan.plan?.objective && (
            <div className="pt-3 border-t border-border">
              <h4 className="text-xs font-medium text-muted-foreground uppercase tracking-wider mb-2">Objective Breakdown</h4>
              <div className="grid grid-cols-2 gap-1 text-xs">
                <ObjectiveDetail label="Lateness" value={`${plan.plan.objective.lateness_s}s`} />
                <ObjectiveDetail label="Travel Time" value={`${plan.plan.objective.travel_time_s}s`} />
                <ObjectiveDetail label="Workload Imbalance" value={`${plan.plan.objective.workload_imbalance_s}s`} />
                <ObjectiveDetail label="Total Cost" value={plan.plan.objective.total_cost.toString()} />
              </div>
            </div>
          )}
        </dl>
      )}
    </div>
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
  const statusColors: Record<string, string> = {
    succeeded: "bg-green-100 text-green-800 dark:bg-green-900/30 dark:text-green-400",
    degraded: "bg-amber-100 text-amber-800 dark:bg-amber-900/30 dark:text-amber-400",
    running: "bg-blue-100 text-blue-800 dark:bg-blue-900/30 dark:text-blue-400",
    queued: "bg-gray-100 text-gray-800 dark:bg-gray-700 dark:text-gray-300",
    failed: "bg-red-100 text-red-800 dark:bg-red-900/30 dark:text-red-400",
    no_plan: "bg-gray-100 text-gray-800 dark:bg-gray-700 dark:text-gray-300",
  };

  return (
    <div className="flex items-center gap-2 flex-wrap">
      <span
        className={`px-2 py-1 text-xs font-medium rounded-full ${statusColors[status] ?? statusColors.no_plan}`}
        data-testid="plan-status-badge"
      >
        {status}
      </span>
      {degraded && (
        <span className="px-2 py-1 text-xs font-medium rounded-full bg-amber-100 text-amber-800 dark:bg-amber-900/30 dark:text-amber-400">
          Degraded: {degradedReason}
        </span>
      )}
    </div>
  );
}

function PlanDetail({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="font-mono text-sm">{value}</dd>
    </div>
  );
}

function ObjectiveDetail({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="font-mono">{value}</dd>
    </div>
  );
}

interface ForecastCardProps {
  forecast: ForecastResponse | undefined;
  loading: boolean;
  error: Error | null;
  onRetry: () => void;
  testId: string;
}

function ForecastCard({ forecast, loading, error, onRetry, testId }: ForecastCardProps) {
  return (
    <div className="p-4 bg-card border border-border rounded-lg" data-testid={testId}>
      <h3 className="text-lg font-semibold text-foreground mb-4">Demand Forecast (Next 60 min)</h3>
      {error ? (
        <ErrorState error={error} onRetry={onRetry} retryLabel="Retry" testId={`${testId}-error`} />
      ) : loading ? (
        <LoadingSkeleton variant="table-row" count={3} />
      ) : !forecast?.buckets?.length ? (
        <EmptyForecastState testId={`${testId}-empty`} />
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm" data-testid="forecast-table">
            <thead>
              <tr className="text-left text-xs text-muted-foreground uppercase tracking-wider border-b border-border">
                <th className="pb-2">Zone</th>
                <th className="pb-2">Bucket</th>
                <th className="pb-2">Horizon</th>
                <th className="pb-2">Predicted</th>
                <th className="pb-2">Range</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {forecast.buckets.slice(0, 5).map((bucket, i) => (
                <tr key={i} className="hover:bg-muted/50">
                  <td className="py-2 font-mono text-xs">{bucket.zone_id.slice(-6)}</td>
                  <td className="py-2">{new Date(bucket.bucket_start).toLocaleTimeString()}</td>
                  <td className="py-2">{bucket.horizon_minutes}min</td>
                  <td className="py-2 font-medium">{bucket.yhat.toFixed(1)}</td>
                  <td className="py-2 text-muted-foreground">
                    {bucket.yhat_lower?.toFixed(1) ?? "—"} – {bucket.yhat_upper?.toFixed(1) ?? "—"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="text-xs text-muted-foreground mt-2">
            Model: {forecast.model_version ?? "unknown"} • {forecast.freshness_status}
          </p>
        </div>
      )}
    </div>
  );
}

export { EmptyKPIState } from "../../components/EmptyState";