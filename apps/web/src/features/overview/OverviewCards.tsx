import type { PlanCurrentResponse } from "../../api/types";
import {
  EmptyPlanState,
  ErrorState,
  Icon,
  LoadingSkeleton,
  type IconName,
} from "../../components";
import { formatCairoTime, formatSeconds, shortId } from "../../lib/format";
import { degradedReasonKey, planStatusKey } from "./overviewModel";
import { useLocalizedText } from "./useLocalizedText";

export interface KPICardProps {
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

export function KPICard({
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

export interface PlanCardProps {
  plan: PlanCurrentResponse | undefined;
  loading: boolean;
  error: Error | null;
  onRetry: () => void;
  testId: string;
  simulatedVersion: number;
}

export function PlanCard({
  plan,
  loading,
  error,
  onRetry,
  testId,
  simulatedVersion,
}: PlanCardProps) {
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
              Published {formatCairoTime(plan.plan.created_at)} Cairo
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
  const t = useLocalizedText();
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
        data-status={status}
      >
        {t(planStatusKey(status))}
      </span>
      {degraded && (
        <span
          className="badge badge--warning"
          data-testid="plan-degraded-badge"
          data-degraded-reason={degradedReason ?? "unknown"}
        >
          {t("plan.degraded.badge", { reason: t(degradedReasonKey(degradedReason)) })}
        </span>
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
