import type { ReactNode } from "react";
import type { PlanCurrentResponse } from "../../api/types";
import {
  EmptyPlanState,
  ErrorState,
  Icon,
  LoadingSkeleton,
  type IconName,
} from "../../components";
import {
  formatCairoTime,
  formatSeconds,
  formatSolverName,
  shortId,
} from "../../lib/format";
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
  const t = useLocalizedText();
  const assignmentPreview = plan?.plan?.assignments.slice(0, 4) ?? [];
  const objective = plan?.plan?.objective;

  return (
    <section className="panel plan-card" data-testid={testId}>
      <div className="panel-header">
        <div>
          <p className="eyebrow">{t("overview.plan.eyebrow")}</p>
          <h2>{t("overview.plan.title")}</h2>
        </div>
        {plan?.plan && (
          <span className="chip mono">
            v{Math.max(plan.plan.version, simulatedVersion)} ·{" "}
            {formatSolverName(plan.plan.solver_name)}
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
              {t("overview.plan.publishedAt", {
                time: formatCairoTime(plan.plan.created_at),
              })}
            </span>
          </div>

          <dl className="detail-grid">
            <PlanDetail
              label={t("overview.plan.planId")}
              value={<span className="mono">{plan.plan.id.slice(0, 8)}</span>}
            />
            <PlanDetail
              label={t("overview.plan.version")}
              value={<span dir="ltr">{`v${plan.plan.version}`}</span>}
            />
            <PlanDetail
              label={t("overview.plan.trigger")}
              value={plan.plan.trigger.replaceAll("_", " ")}
            />
            <PlanDetail
              label={t("overview.plan.solver")}
              value={formatSolverName(plan.plan.solver_name)}
            />
            <PlanDetail
              label={t("overview.plan.solveTime")}
              value={
                <span dir="ltr">
                  {`${plan.plan.solver_time_ms.toLocaleString()} ms`}
                </span>
              }
            />
            <PlanDetail
              label={t("overview.plan.assignments")}
              value={plan.plan.assignments.length.toLocaleString()}
            />
            <PlanDetail
              label={t("overview.plan.unassigned")}
              value={plan.plan.unassigned_orders.length.toLocaleString()}
            />
            <PlanDetail
              label={t("overview.plan.watermark")}
              value={<span dir="ltr">{`#${plan.plan.input_event_watermark}`}</span>}
            />
          </dl>

          {objective && (
            <div className="objective-block">
              <h4 className="eyebrow">{t("overview.plan.objectiveEyebrow")}</h4>
              <dl className="objective-grid">
                <ObjectiveDetail
                  label={t("overview.plan.lateness")}
                  value={formatSeconds(objective.lateness_s)}
                />
                <ObjectiveDetail
                  label={t("overview.plan.travelTime")}
                  value={formatSeconds(objective.travel_time_s)}
                />
                <ObjectiveDetail
                  label={t("overview.plan.workloadImbalance")}
                  value={formatSeconds(objective.workload_imbalance_s)}
                />
                <ObjectiveDetail
                  label={t("overview.plan.totalCost")}
                  value={objective.total_cost.toLocaleString()}
                />
              </dl>
            </div>
          )}

          {assignmentPreview.length > 0 && (
            <div className="assignment-preview">
              <div className="assignment-preview__head">
                <span className="eyebrow">{t("overview.plan.routesEyebrow")}</span>
                <a href="/riders" className="text-link">
                  {t("nav.riders")} <Icon name="chevronRight" size={12} />
                </a>
              </div>
              <ul className="route-list">
                {assignmentPreview.map((assignment) => (
                  <li key={`${assignment.order_id}-${assignment.rider_id}`} className="route-item">
                    <span className="route-seq">{assignment.sequence}</span>
                    <span className="mono" dir="ltr">
                      R-{shortId(assignment.rider_id, 3)}
                    </span>
                    <Icon name="chevronRight" size={12} />
                    <span className="mono" dir="ltr">
                      O-{shortId(assignment.order_id, 3)}
                    </span>
                    <span className="route-eta" dir="ltr">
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

function PlanDetail({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="detail-item">
      <dt>{label}</dt>
      <dd>{value}</dd>
    </div>
  );
}

function ObjectiveDetail({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="objective-item">
      <dt>{label}</dt>
      <dd dir="ltr">{value}</dd>
    </div>
  );
}
