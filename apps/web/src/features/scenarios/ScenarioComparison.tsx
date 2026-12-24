import { useId } from "react";
import type { ScenarioDetailResponse } from "../../api/types";
import { Icon } from "../../components";
import { formatCairoDateTime } from "../../lib/format";
import { useLocalizedText } from "../overview/useLocalizedText";

export interface ScenarioComparisonProps {
  scenario: ScenarioDetailResponse | null;
}

export function ScenarioComparison({ scenario }: ScenarioComparisonProps) {
  const t = useLocalizedText();
  const summaryId = useId();

  if (!scenario) {
    return (
      <section className="panel panel-body" data-testid="scenario-comparison-empty">
        <p className="muted-copy">{t("scenarios.comparison.selectPrompt")}</p>
      </section>
    );
  }

  const { comparison } = scenario;
  const maxBar = Math.max(
    comparison.base_assigned_orders,
    comparison.scenario_assigned_orders,
    comparison.base_unassigned_orders,
    comparison.scenario_unassigned_orders,
    1
  );

  const summaryText = t("scenarios.comparison.chartSummary", {
    name: scenario.name,
    version: comparison.base_plan_version,
    baseAssigned: comparison.base_assigned_orders,
    scenarioAssigned: comparison.scenario_assigned_orders,
    baseUnassigned: comparison.base_unassigned_orders,
    scenarioUnassigned: comparison.scenario_unassigned_orders,
    lateDelta:
      comparison.projected_late_orders_delta >= 0
        ? `+${comparison.projected_late_orders_delta}`
        : String(comparison.projected_late_orders_delta),
  });

  const bars = [
    {
      label: t("scenarios.comparison.baseAssigned"),
      value: comparison.base_assigned_orders,
      tone: "a",
    },
    {
      label: t("scenarios.comparison.scenarioAssigned"),
      value: comparison.scenario_assigned_orders,
      tone: "b",
    },
    {
      label: t("scenarios.comparison.baseUnassigned"),
      value: comparison.base_unassigned_orders,
      tone: "a",
    },
    {
      label: t("scenarios.comparison.scenarioUnassigned"),
      value: comparison.scenario_unassigned_orders,
      tone: "b",
    },
  ];

  return (
    <section className="panel" data-testid="scenario-comparison">
      <div className="panel-header">
        <div>
          <p className="eyebrow">{t("scenarios.comparison.eyebrow")}</p>
          <h2>
            {t("scenarios.comparison.title")}: {scenario.name}
          </h2>
          <p className="panel-subtitle">
            {scenario.solver_mode} · {scenario.demand_multiplier.toFixed(2)}x ·{" "}
            {formatCairoDateTime(scenario.created_at)}
          </p>
        </div>
        {comparison.isolated_from_live_state && (
          <span className="badge badge--neutral" data-testid="scenario-isolated-badge">
            <Icon name="shield" size={13} /> {t("scenarios.comparison.isolatedBadge")}
          </span>
        )}
      </div>

      <div className="panel-body">
        <p id={summaryId} className="muted-copy" data-testid="scenario-comparison-summary">
          {summaryText}
        </p>

        <dl className="detail-grid detail-grid--three">
          <div className="detail-item">
            <dt>{t("scenarios.comparison.baseAssigned")}</dt>
            <dd>{comparison.base_assigned_orders}</dd>
          </div>
          <div className="detail-item">
            <dt>{t("scenarios.comparison.scenarioAssigned")}</dt>
            <dd>{comparison.scenario_assigned_orders}</dd>
          </div>
          <div className="detail-item">
            <dt>{t("scenarios.comparison.lateDelta")}</dt>
            <dd>
              {comparison.projected_late_orders_delta >= 0
                ? `+${comparison.projected_late_orders_delta}`
                : comparison.projected_late_orders_delta}
            </dd>
          </div>
        </dl>

        <svg
          viewBox="0 0 560 180"
          className="forecast-chart"
          role="img"
          aria-label={`Scenario comparison chart for ${scenario.name}`}
          aria-describedby={summaryId}
          data-testid="scenario-comparison-chart"
        >
          {bars.map((bar, index) => {
            const y = 16 + index * 38;
            const width = Math.max(4, (bar.value / maxBar) * 320);
            return (
              <g key={bar.label}>
                <text x={8} y={y + 18} className="chart-axis-label">
                  {bar.label}
                </text>
                <rect
                  x={190}
                  y={y + 4}
                  width={width}
                  height={20}
                  rx={4}
                  className={`chart-bar chart-bar--${bar.tone}`}
                />
                <text x={198 + width} y={y + 18} className="chart-value-label">
                  {bar.value}
                </text>
              </g>
            );
          })}
        </svg>
      </div>
    </section>
  );
}
