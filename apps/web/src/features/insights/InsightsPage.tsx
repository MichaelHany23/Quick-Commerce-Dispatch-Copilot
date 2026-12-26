import { useId } from "react";
import { EmptyState, ErrorState, Icon, LoadingSkeleton } from "../../components";
import { useLocalizedText } from "../overview/useLocalizedText";
import { useInsights, type UseInsightsResult } from "./useInsights";

export interface InsightsPageProps {
  override?: Partial<UseInsightsResult>;
}

export function InsightsPage({ override }: InsightsPageProps = {}) {
  const t = useLocalizedText();
  const driversSummaryId = useId();
  const sensitivitySummaryId = useId();
  const { data, isLoading, error } = useInsights(override);

  return (
    <div className="page insights-page" data-testid="insights-page">
      <header className="page-header">
        <div>
          <p className="eyebrow">
            <Icon name="activity" size={14} /> {t("insights.eyebrow")}
          </p>
          <h1 className="page-title">{t("insights.title")}</h1>
          <p className="page-subtitle">{t("insights.subtitle")}</p>
        </div>
        <span className="prototype-pill">{t("insights.pill.artifact")}</span>
      </header>

      <div className="callout callout--warning" data-testid="insights-limitation-banner">
        <Icon name="alert" size={16} />
        <div>
          <strong>{t("insights.limitation.title")}</strong>
          <p>{t("insights.limitation.body")}</p>
        </div>
      </div>

      {error ? (
        <ErrorState error={error} testId="insights-error" />
      ) : isLoading ? (
        <div className="panel panel-body" data-testid="insights-loading">
          <LoadingSkeleton variant="card" count={3} />
        </div>
      ) : !data ? (
        <div className="panel">
          <EmptyState
            title={t("insights.emptyTitle")}
            description={t("insights.emptyDescription")}
            testId="insights-empty"
          />
        </div>
      ) : (
        <>
          <div className="stat-strip" aria-label="Insight summary">
            <div className="stat-tile">
              <span className="stat-tile__label">{t("insights.meta.runs")}</span>
              <strong className="stat-tile__value">{data.scenarioRuns}</strong>
              <span className="stat-tile__sub">5 days × 3 seeds</span>
            </div>
            <div className="stat-tile">
              <span className="stat-tile__label">{t("insights.meta.orders")}</span>
              <strong className="stat-tile__value">{data.orderRecords}</strong>
              <span className="stat-tile__sub">Synthetic Cairo fixture</span>
            </div>
            <div className="stat-tile">
              <span className="stat-tile__label">{t("insights.meta.lateRate")}</span>
              <strong className="stat-tile__value">
                {(data.greedyLateRate * 100).toFixed(1)}%
              </strong>
              <span className="stat-tile__sub">Assigned orders</span>
            </div>
            <div className="stat-tile">
              <span className="stat-tile__label">{t("insights.meta.brier")}</span>
              <strong className="stat-tile__value stat-tile__value--small">
                {data.brierScore.toFixed(4)} / {data.ece.toFixed(4)}
              </strong>
              <span className="stat-tile__sub">Test calibration</span>
            </div>
          </div>

          <div className="two-column-grid">
            <section className="panel">
              <div className="panel-header">
                <div>
                  <p className="eyebrow">{t("insights.drivers.eyebrow")}</p>
                  <h2>{t("insights.drivers.title")}</h2>
                </div>
              </div>
              <div className="panel-body">
                <p
                  id={driversSummaryId}
                  className="muted-copy"
                  data-testid="insights-drivers-summary"
                >
                  {t("insights.drivers.summary")}
                </p>
                <svg
                  viewBox="0 0 560 220"
                  className="forecast-chart"
                  style={{ direction: "ltr" }}
                  role="img"
                  aria-label="Late-risk feature attribution bar chart"
                  aria-describedby={driversSummaryId}
                  data-testid="insights-drivers-chart"
                >
                  {data.topDrivers.map((row, index) => {
                    const y = 14 + index * 32;
                    const width = Math.max(4, (row.gainShare / 0.5) * 300);
                    return (
                      <g key={row.feature}>
                        <text x={8} y={y + 16} className="chart-axis-label">
                          {row.feature}
                        </text>
                        <rect
                          x={175}
                          y={y + 3}
                          width={304}
                          height={18}
                          rx={4}
                          fill="var(--surface-2)"
                        />
                        <rect
                          x={175}
                          y={y + 3}
                          width={width}
                          height={18}
                          rx={4}
                          className="chart-bar chart-bar--a"
                        />
                        <text x={183 + width} y={y + 16} className="chart-value-label">
                          {(row.gainShare * 100).toFixed(1)}%
                        </text>
                      </g>
                    );
                  })}
                </svg>
              </div>
            </section>

            <section className="panel">
              <div className="panel-header">
                <div>
                  <p className="eyebrow">{t("insights.sensitivity.eyebrow")}</p>
                  <h2>{t("insights.sensitivity.title")}</h2>
                </div>
              </div>
              <div className="panel-body">
                <p
                  id={sensitivitySummaryId}
                  className="muted-copy"
                  data-testid="insights-sensitivity-summary"
                >
                  {t("insights.sensitivity.summary")}
                </p>
                <div
                  className="table-wrap"
                  tabIndex={0}
                  role="region"
                  aria-label={t("insights.sensitivity.title")}
                >
                  <table className="data-table" data-testid="insights-sensitivity-table">
                    <thead>
                      <tr>
                        <th>Demand</th>
                        <th>Greedy late rate</th>
                        <th>OR-Tools late rate</th>
                        <th>Greedy unassigned</th>
                        <th>OR-Tools unassigned</th>
                      </tr>
                    </thead>
                    <tbody>
                      {data.sensitivity.map((row) => (
                        <tr key={row.multiplier}>
                          <td className="mono">{row.multiplier}</td>
                          <td>{(row.greedyLateRate * 100).toFixed(2)}%</td>
                          <td>{(row.ortoolsLateRate * 100).toFixed(2)}%</td>
                          <td>{row.greedyUnassigned.toFixed(2)}</td>
                          <td>{row.ortoolsUnassigned.toFixed(2)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </section>
          </div>

          <p className="panel-footnote page-footnote">
            <Icon name="shield" size={13} /> {t("insights.reproduce")} · SHA-256{" "}
            <span className="mono">{data.analysisHash.slice(0, 12)}</span>
          </p>
        </>
      )}
    </div>
  );
}
