import type { CopilotProposalPreview } from "../../app/prototype-types";
import { Icon } from "../../components/Icon";

const METRIC_ROWS: {
  key: keyof CopilotProposalPreview["before"];
  label: string;
  lowerIsBetter: boolean;
}[] = [
  { key: "on_time_rate", label: "On-time rate", lowerIsBetter: false },
  { key: "late_orders", label: "Late orders", lowerIsBetter: true },
  { key: "unassigned_orders", label: "Unassigned", lowerIsBetter: true },
  { key: "total_cost", label: "Total cost", lowerIsBetter: true },
];

function numericValue(value: string): number | null {
  const parsed = Number.parseFloat(value.replace(/[%,]/g, ""));
  return Number.isFinite(parsed) ? parsed : null;
}

function directionClass(
  before: string,
  after: string,
  lowerIsBetter: boolean
): string {
  const beforeValue = numericValue(before);
  const afterValue = numericValue(after);
  if (beforeValue === null || afterValue === null || beforeValue === afterValue) {
    return "metric-delta metric-delta--neutral";
  }
  const improved = lowerIsBetter ? afterValue < beforeValue : afterValue > beforeValue;
  return improved ? "metric-delta metric-delta--good" : "metric-delta metric-delta--bad";
}

export function PlanDiff({ preview }: { preview: CopilotProposalPreview }) {
  return (
    <div className="plan-diff" data-testid="copilot-plan-diff">
      <div className="plan-diff__table" role="table" aria-label="Dry-run KPI comparison">
        <div className="plan-diff__row plan-diff__row--head" role="row">
          <span role="columnheader">Metric</span>
          <span role="columnheader">Before</span>
          <span role="columnheader">Dry-run after</span>
        </div>
        {METRIC_ROWS.map((metric) => {
          const before = preview.before[metric.key];
          const after = preview.after[metric.key];
          return (
            <div className="plan-diff__row" role="row" key={metric.key}>
              <span role="cell">{metric.label}</span>
              <span role="cell" className="plan-diff__before">
                {before}
              </span>
              <span
                role="cell"
                className={directionClass(before, after, metric.lowerIsBetter)}
              >
                {after}
              </span>
            </div>
          );
        })}
      </div>
      <div className="plan-diff__list">
        <p className="eyebrow">Projected plan impact</p>
        <ul>
          {preview.plan_diff.map((line) => (
            <li key={line}>
              <Icon name="chevronRight" size={13} />
              <span>{line}</span>
            </li>
          ))}
        </ul>
      </div>
      <p className="panel-footnote">
        <Icon name="clock" size={13} />
        Dry-run on an isolated snapshot · preview window expires shortly
      </p>
      <p className="panel-footnote">
        <Icon name="shield" size={13} />
        No live write side effects until dispatcher confirmation
      </p>
    </div>
  );
}
