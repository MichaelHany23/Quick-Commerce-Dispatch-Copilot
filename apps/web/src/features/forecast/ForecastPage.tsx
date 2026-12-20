import { useMemo, useState } from "react";
import { PrototypeBoundary } from "../../app/PrototypeProvider";
import {
  EmptyForecastState,
  ErrorState,
  Icon,
  LoadingSkeleton,
} from "../../components";
import { formatCairoDateTime, formatCairoTime, shortId } from "../../lib/format";
import { ForecastChart } from "./ForecastChart";
import { useForecastData } from "./useForecast";

export function ForecastPage() {
  return (
    <PrototypeBoundary>
      <ForecastPageContent />
    </PrototypeBoundary>
  );
}

function ForecastPageContent() {
  const { data: forecast, isLoading, error, refetch, isFetching } = useForecastData();
  const [zoneFilter, setZoneFilter] = useState("all");

  const zones = useMemo(() => {
    if (!forecast) return [];
    return Array.from(new Set(forecast.buckets.map((bucket) => bucket.zone_id)));
  }, [forecast]);

  const buckets = useMemo(() => {
    if (!forecast) return [];
    return zoneFilter === "all"
      ? forecast.buckets
      : forecast.buckets.filter((bucket) => bucket.zone_id === zoneFilter);
  }, [forecast, zoneFilter]);

  const totalDemand = buckets.reduce((total, bucket) => total + bucket.yhat, 0);
  const peakBucket = buckets.reduce<(typeof buckets)[number] | null>(
    (current, bucket) => (!current || bucket.yhat > current.yhat ? bucket : current),
    null
  );

  return (
    <div className="page forecast-page" data-testid="forecast-page">
      <header className="page-header">
        <div>
          <p className="eyebrow">
            <Icon name="forecast" size={14} /> Demand intelligence
          </p>
          <h1 className="page-title">Demand Forecast</h1>
          <p className="page-subtitle">
            15-minute H3 demand buckets with prediction intervals and freshness metadata.
          </p>
        </div>
        <div className="page-actions">
          <span className="prototype-pill">Prototype · static model output</span>
          <button
            type="button"
            className="button button--secondary"
            onClick={() => void refetch()}
            disabled={isFetching}
            data-testid="forecast-refresh"
          >
            <Icon name="refresh" size={15} />
            Refresh
          </button>
        </div>
      </header>

      {error ? (
        <ErrorState
          error={error instanceof Error ? error : "Forecast request failed"}
          onRetry={() => void refetch()}
          testId="forecast-error"
        />
      ) : (
        <>
          <div className="stat-strip" aria-label="Forecast summary">
            <div className="stat-tile">
              <span className="stat-tile__label">Predicted demand</span>
              <strong className="stat-tile__value">
                {isLoading ? "–" : totalDemand.toFixed(1)}
              </strong>
              <span className="stat-tile__sub">Across visible buckets</span>
            </div>
            <div className="stat-tile">
              <span className="stat-tile__label">Peak bucket</span>
              <strong className="stat-tile__value">
                {isLoading || !peakBucket ? "–" : peakBucket.yhat.toFixed(1)}
              </strong>
              <span className="stat-tile__sub">
                {peakBucket
                  ? `${formatCairoTime(peakBucket.bucket_start)} EET · ...${peakBucket.zone_id.slice(-6)}`
                  : "No buckets"}
              </span>
            </div>
            <div className="stat-tile">
              <span className="stat-tile__label">Zones</span>
              <strong className="stat-tile__value">{isLoading ? "–" : zones.length}</strong>
              <span className="stat-tile__sub">H3 resolution 8</span>
            </div>
            <div className="stat-tile">
              <span className="stat-tile__label">Model</span>
              <strong className="stat-tile__value stat-tile__value--small">
                {isLoading ? "–" : (forecast?.model_version ?? "unavailable")}
              </strong>
              <span className="stat-tile__sub">Forecast artifact version</span>
            </div>
            <div className="stat-tile">
              <span className="stat-tile__label">Freshness</span>
              <strong className="stat-tile__value stat-tile__value--small">
                {isLoading ? "–" : (forecast?.freshness_status ?? "missing")}
              </strong>
              <span className="stat-tile__sub">
                {forecast?.generated_at
                  ? `Generated ${formatCairoDateTime(forecast.generated_at)}`
                  : "No generation time"}
              </span>
            </div>
          </div>

          {isLoading ? (
            <div className="panel panel-body">
              <LoadingSkeleton variant="card" count={3} />
            </div>
          ) : !forecast || forecast.buckets.length === 0 ? (
            <div className="panel">
              <EmptyForecastState testId="forecast-empty" />
            </div>
          ) : (
            <>
              <div className="two-column-grid forecast-layout">
                <section className="panel forecast-span-8">
                  <div className="panel-header">
                    <div>
                      <p className="eyebrow">Chart</p>
                      <h2>Predicted demand by bucket</h2>
                      <p className="panel-subtitle">
                        Bars show point forecast; whiskers show lower–upper prediction interval.
                      </p>
                    </div>
                    <label className="select-field">
                      <span className="sr-only">Filter forecast by zone</span>
                      <Icon name="filter" size={15} />
                      <select
                        className="select"
                        value={zoneFilter}
                        onChange={(event) => setZoneFilter(event.target.value)}
                        data-testid="forecast-zone-filter"
                      >
                        <option value="all">All zones</option>
                        {zones.map((zone) => (
                          <option key={zone} value={zone}>
                            ...{shortId(zone, 6)}
                          </option>
                        ))}
                      </select>
                    </label>
                  </div>
                  <ForecastChart buckets={buckets} />
                </section>

                <aside className="panel forecast-span-4">
                  <div className="panel-header">
                    <div>
                      <p className="eyebrow">Metadata</p>
                      <h2>Model freshness</h2>
                    </div>
                  </div>
                  <div className="panel-body">
                    <dl className="detail-grid detail-grid--one">
                      <div className="detail-item">
                        <dt>Model version</dt>
                        <dd>{forecast.model_version ?? "unavailable"}</dd>
                      </div>
                      <div className="detail-item">
                        <dt>Generated at</dt>
                        <dd>
                          {forecast.generated_at
                            ? `${formatCairoDateTime(forecast.generated_at)} EET`
                            : "–"}
                        </dd>
                      </div>
                      <div className="detail-item">
                        <dt>Freshness status</dt>
                        <dd>
                          <span
                            className={`freshness-pill freshness-pill--${forecast.freshness_status}`}
                          >
                            {forecast.freshness_status}
                          </span>
                        </dd>
                      </div>
                      <div className="detail-item">
                        <dt>Visible buckets</dt>
                        <dd>{buckets.length}</dd>
                      </div>
                    </dl>
                    {forecast.freshness_status !== "fresh" && (
                      <div className="callout callout--warning">
                        <Icon name="alert" size={16} />
                        <div>
                          <strong>
                            {forecast.freshness_status === "baseline_fallback"
                              ? "Baseline fallback in use"
                              : "Forecast may be stale"}
                          </strong>
                          <p>
                            In production this banner would surface missing model updates; the
                            prototype still displays the last simulated snapshot.
                          </p>
                        </div>
                      </div>
                    )}
                  </div>
                </aside>
              </div>

              <section className="panel">
                <div className="panel-header">
                  <div>
                    <p className="eyebrow">Accessible table</p>
                    <h2>Forecast bucket detail</h2>
                  </div>
                </div>
                <div className="table-wrap">
                  <table className="data-table" data-testid="forecast-detail-table">
                    <thead>
                      <tr>
                        <th>Zone</th>
                        <th>Resolution</th>
                        <th>Bucket start (EET)</th>
                        <th>Horizon</th>
                        <th>Predicted</th>
                        <th>Lower</th>
                        <th>Upper</th>
                      </tr>
                    </thead>
                    <tbody>
                      {buckets.map((bucket) => (
                        <tr key={`${bucket.zone_id}-${bucket.bucket_start}`}>
                          <td className="mono">...{shortId(bucket.zone_id, 6)}</td>
                          <td>{bucket.h3_resolution}</td>
                          <td>{formatCairoTime(bucket.bucket_start)}</td>
                          <td>{bucket.horizon_minutes} min</td>
                          <td>
                            <strong>{bucket.yhat.toFixed(1)}</strong>
                          </td>
                          <td>{bucket.yhat_lower?.toFixed(1) ?? "–"}</td>
                          <td>{bucket.yhat_upper?.toFixed(1) ?? "–"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            </>
          )}
        </>
      )}

      <p className="panel-footnote page-footnote">
        <Icon name="shield" size={13} /> Forecast values are fixed prototype fixtures, not model
        inference or measured accuracy.
      </p>
    </div>
  );
}
