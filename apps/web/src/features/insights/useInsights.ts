export interface FeatureAttributionRow {
  feature: string;
  gainShare: number;
  meanAbsShap: number;
  pearsonR: number;
}

export interface DemandSensitivityRow {
  multiplier: string;
  greedyLateRate: number;
  ortoolsLateRate: number;
  greedyUnassigned: number;
  ortoolsUnassigned: number;
}

export interface InsightReportData {
  taskId: string;
  analysisHash: string;
  scenarioRuns: number;
  orderRecords: number;
  greedyLateRate: number;
  brierScore: number;
  ece: number;
  topDrivers: FeatureAttributionRow[];
  sensitivity: DemandSensitivityRow[];
}

/**
 * Traceable snapshot generated from `docs/insight-report.md` (M06).
 *
 * No live insight endpoint is exposed by the backend yet; this module surfaces
 * only the checked-in M06 synthetic-fixture numbers with explicit non-causal
 * and synthetic-data disclosures.
 */
export const M06_INSIGHT_REPORT: InsightReportData = {
  taskId: "M06",
  analysisHash: "cd0a6a524f29d34fc6e5ab8ab887cc72e94ed6c98b8916c612f88cc79e346849",
  scenarioRuns: 15,
  orderRecords: 900,
  greedyLateRate: 0.2649,
  brierScore: 0.1101,
  ece: 0.0556,
  topDrivers: [
    { feature: "cairo_hour", gainShare: 0.4674, meanAbsShap: 1.4676, pearsonR: -0.5179 },
    { feature: "promised_slack_s", gainShare: 0.2302, meanAbsShap: 1.2723, pearsonR: -0.1613 },
    { feature: "base_travel_time_s", gainShare: 0.0985, meanAbsShap: 0.1793, pearsonR: -0.1737 },
    { feature: "dest_zone_code", gainShare: 0.0543, meanAbsShap: 0.1474, pearsonR: 0.0322 },
    { feature: "order_weight_g", gainShare: 0.0510, meanAbsShap: 0.2367, pearsonR: -0.0022 },
    { feature: "origin_zone_code", gainShare: 0.0449, meanAbsShap: 0.1997, pearsonR: -0.0384 },
  ],
  sensitivity: [
    {
      multiplier: "0.80x",
      greedyLateRate: 0.2207,
      ortoolsLateRate: 0.0117,
      greedyUnassigned: 2.0,
      ortoolsUnassigned: 3.73,
    },
    {
      multiplier: "1.00x",
      greedyLateRate: 0.2454,
      ortoolsLateRate: 0.0061,
      greedyUnassigned: 2.4,
      ortoolsUnassigned: 4.87,
    },
    {
      multiplier: "1.20x",
      greedyLateRate: 0.2524,
      ortoolsLateRate: 0.0098,
      greedyUnassigned: 2.13,
      ortoolsUnassigned: 4.13,
    },
  ],
};

export interface UseInsightsResult {
  data: InsightReportData | null;
  isLoading: boolean;
  error: Error | null;
}

export function useInsights(
  override?: Partial<UseInsightsResult>
): UseInsightsResult {
  return {
    data: override?.data !== undefined ? override.data : M06_INSIGHT_REPORT,
    isLoading: override?.isLoading ?? false,
    error: override?.error ?? null,
  };
}
