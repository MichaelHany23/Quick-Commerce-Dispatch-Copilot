import { useId } from "react";
import type { ForecastBucketDTO } from "../../api/types";
import { formatCairoTime } from "../../lib/format";
import { useLocalizedText } from "../overview/useLocalizedText";

const WIDTH = 760;
const HEIGHT = 320;
const MARGIN = { top: 28, right: 18, bottom: 56, left: 48 };

interface ForecastChartProps {
  buckets: ForecastBucketDTO[];
}

export function ForecastChart({ buckets }: ForecastChartProps) {
  const t = useLocalizedText();
  const summaryId = useId();
  const innerWidth = WIDTH - MARGIN.left - MARGIN.right;
  const innerHeight = HEIGHT - MARGIN.top - MARGIN.bottom;
  const maxValue = Math.max(
    ...buckets.map((bucket) => bucket.yhat_upper ?? bucket.yhat),
    1
  );
  const roundedMax = Math.ceil(maxValue / 10) * 10;
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((ratio) => Math.round(roundedMax * ratio));
  const slotWidth = innerWidth / Math.max(buckets.length, 1);
  const barWidth = Math.min(46, Math.max(20, slotWidth * 0.42));

  const yFor = (value: number) => MARGIN.top + innerHeight - (value / roundedMax) * innerHeight;

  const totalDemand = buckets.reduce((sum, bucket) => sum + bucket.yhat, 0);
  const peakBucket = buckets.reduce<ForecastBucketDTO | null>(
    (current, bucket) => (!current || bucket.yhat > current.yhat ? bucket : current),
    null
  );

  const summaryText = peakBucket
    ? t("forecast.chart.summary", {
        total: totalDemand.toFixed(1),
        count: buckets.length,
        peak: peakBucket.yhat.toFixed(1),
        peakTime: formatCairoTime(peakBucket.bucket_start),
        lower: (peakBucket.yhat_lower ?? peakBucket.yhat).toFixed(1),
        upper: (peakBucket.yhat_upper ?? peakBucket.yhat).toFixed(1),
      })
    : "";

  return (
    <div className="forecast-chart-wrap">
      {summaryText && (
        <p id={summaryId} className="muted-copy" data-testid="forecast-chart-summary">
          {summaryText}
        </p>
      )}
      <svg
        viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
        className="forecast-chart"
        role="img"
        aria-label={`Forecast chart showing ${buckets.length} demand buckets with prediction intervals`}
        aria-describedby={summaryText ? summaryId : undefined}
        data-testid="forecast-chart"
      >
        {ticks.map((tick) => {
          const y = yFor(tick);
          return (
            <g key={tick}>
              <line
                x1={MARGIN.left}
                x2={WIDTH - MARGIN.right}
                y1={y}
                y2={y}
                className="chart-grid-line"
              />
              <text x={MARGIN.left - 10} y={y + 4} textAnchor="end" className="chart-axis-label">
                {tick}
              </text>
            </g>
          );
        })}

        {buckets.map((bucket, index) => {
          const centerX = MARGIN.left + slotWidth * index + slotWidth / 2;
          const barX = centerX - barWidth / 2;
          const barY = yFor(bucket.yhat);
          const barHeight = MARGIN.top + innerHeight - barY;
          const lowerY = yFor(bucket.yhat_lower ?? bucket.yhat);
          const upperY = yFor(bucket.yhat_upper ?? bucket.yhat);
          const zoneTone = index % 2 === 0 ? "a" : "b";

          return (
            <g key={`${bucket.zone_id}-${bucket.bucket_start}`} className="chart-bar-group">
              <title>
                {`Zone ...${bucket.zone_id.slice(-6)} · ${formatCairoTime(bucket.bucket_start)} EET · ${bucket.yhat.toFixed(1)} predicted (${bucket.yhat_lower?.toFixed(1) ?? "-"}–${bucket.yhat_upper?.toFixed(1) ?? "-"})`}
              </title>
              <rect
                x={barX}
                y={barY}
                width={barWidth}
                height={Math.max(2, barHeight)}
                rx={5}
                className={`chart-bar chart-bar--${zoneTone}`}
              />
              <line
                x1={centerX}
                x2={centerX}
                y1={upperY}
                y2={lowerY}
                className="chart-whisker"
              />
              <line
                x1={centerX - 8}
                x2={centerX + 8}
                y1={upperY}
                y2={upperY}
                className="chart-whisker"
              />
              <line
                x1={centerX - 8}
                x2={centerX + 8}
                y1={lowerY}
                y2={lowerY}
                className="chart-whisker"
              />
              <circle cx={centerX} cy={barY} r={3.5} className="chart-point" />
              <text x={centerX} y={barY - 12} textAnchor="middle" className="chart-value-label">
                {bucket.yhat.toFixed(1)}
              </text>
              <text
                x={centerX}
                y={HEIGHT - MARGIN.bottom + 22}
                textAnchor="middle"
                className="chart-axis-label"
              >
                ...{bucket.zone_id.slice(-6)}
              </text>
              <text
                x={centerX}
                y={HEIGHT - MARGIN.bottom + 38}
                textAnchor="middle"
                className="chart-axis-label chart-axis-label--muted"
              >
                {formatCairoTime(bucket.bucket_start)}
              </text>
            </g>
          );
        })}
      </svg>
      <div className="chart-legend" aria-hidden="true">
        <span>
          <i className="legend-swatch legend-swatch--a" /> Point forecast (yhat)
        </span>
        <span>
          <i className="legend-swatch legend-swatch--whisker" /> Prediction interval (lower–upper)
        </span>
      </div>
    </div>
  );
}
